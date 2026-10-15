"""Run a resumable, local-only BM25 retrieval evaluation.

Example: python scripts/evaluate_retrieval.py --config evaluation/config.example.json
The output contains IDs and aggregate metrics, never source or question text.
"""

import argparse
import asyncio
import hashlib
import json
import subprocess
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path

from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import Settings  # noqa: E402
from app.db import make_database  # noqa: E402
from app.evaluation import RetrievalCase, evaluate_retrieval_case  # noqa: E402


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def code_state() -> dict:
    try:
        revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT,
                                           text=True, stderr=subprocess.DEVNULL).strip()
        dirty = bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT,
                                             text=True, stderr=subprocess.DEVNULL).strip())
        return {"revision": revision, "worktree_dirty": dirty}
    except (OSError, subprocess.CalledProcessError):
        return {"revision": None, "worktree_dirty": True}


def load_cases(path: Path, split: str) -> list[RetrievalCase]:
    cases = []
    ids = set()
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            case = RetrievalCase.model_validate_json(line)
        except ValidationError as exc:
            raise ValueError(f"Invalid benchmark case at line {number}") from exc
        if case.case_id in ids:
            raise ValueError(f"Duplicate benchmark case ID at line {number}")
        ids.add(case.case_id)
        if case.split == split:
            cases.append(case)
    if not cases:
        raise ValueError(f"No cases in split {split}")
    return cases


def write_report(path: Path, report: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(path)


def summarize(report: dict, cases: list[RetrievalCase]) -> None:
    values = list(report["cases"].values())
    scored = [row["recall_at_k"] for row in values if row["status"] == "scored"]
    report["summary"] = {"selected_cases": len(cases),
        "human_reviewed_cases": sum(case.human_reviewed for case in cases),
        "scored_answerable_cases": len(scored),
        "unsupported_multi_paper": sum(row["status"] == "unsupported_multi_paper" for row in values),
        "unanswerable_not_scored": sum(row["status"] == "not_scored_unanswerable" for row in values),
        "operational_failures": sum(row["status"] == "error" for row in values),
        "mean_recall_at_k_on_scored_cases": sum(scored) / len(scored) if scored else None,
        "release_gate_eligible": False,
        "note": "Exploratory single-paper BM25 baseline only; this is not the full SRS release evaluation."}


async def run(config_path: Path, run_id: uuid.UUID) -> Path:
    raw_config = config_path.read_bytes()
    config = json.loads(raw_config)
    if set(config) != {"benchmark", "split", "k"} or config["split"] not in {"development", "test"}:
        raise ValueError("Config requires benchmark, split, and k")
    if config["k"] != 5:
        raise ValueError("This baseline currently reports Recall@5 only")
    benchmark_path = (config_path.parent / config["benchmark"]).resolve()
    raw_benchmark = benchmark_path.read_bytes()
    cases = load_cases(benchmark_path, config["split"])
    pins = {"config_sha256": digest(raw_config), "benchmark_sha256": digest(raw_benchmark),
            "code": code_state()}
    if pins["code"]["worktree_dirty"] or pins["code"]["revision"] is None:
        raise ValueError("Commit the code before evaluation so the run pins a reproducible revision")
    output = ROOT / "evaluation" / "runs" / f"{run_id}.json"
    if output.exists():
        report = json.loads(output.read_text(encoding="utf-8"))
        if any(report.get(key) != value for key, value in pins.items()):
            raise ValueError("Run pins changed; start a new run ID")
    else:
        report = {"schema_version": 1, "run_id": str(run_id), "created_at": datetime.now(UTC).isoformat(),
                  "retrieval_mode": "keyword_bm25", "k": 5, **pins, "cases": {}}
    engine, sessions = make_database(Settings().database_url)
    try:
        async with sessions() as session:
            for case in cases:
                if case.case_id in report["cases"]:
                    continue
                try:
                    result = await evaluate_retrieval_case(session, case, k=5)
                except ValueError as exc:
                    result = {"case_id": case.case_id, "status": "error", "error": str(exc),
                              "recall_at_k": None}
                report["cases"][case.case_id] = result
                summarize(report, cases)
                write_report(output, report)
    finally:
        await engine.dispose()
    summarize(report, cases)
    write_report(output, report)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--run-id", type=uuid.UUID, default=uuid.uuid4())
    args = parser.parse_args()
    output = asyncio.run(run(args.config.resolve(), args.run_id))
    print(f"Saved local retrieval report: {output}")


if __name__ == "__main__":
    main()
