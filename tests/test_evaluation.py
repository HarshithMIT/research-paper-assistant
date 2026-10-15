import uuid

import pytest

from app.evaluation import GoldSpan, RetrievalCase, evaluate_retrieval_case
from app.ingestion import run_once
from tests.conftest import library, register, upload


async def test_gold_spans_score_against_active_snapshot(client, text_pdf):
    http, app = client
    await register(http, "benchmark@example.org")
    lib = await library(http)
    paper_id = uuid.UUID((await upload(http, lib, text_pdf)).json()["paper_id"])
    await run_once(app)
    page = (await http.get(f"/api/v1/papers/{paper_id}/pages/2")).json()["text"]
    start = page.index("small samples")
    case = RetrievalCase(case_id="dev-001", split="development", kind="factual",
        question="What limits the conclusions?", allowed_paper_ids=[paper_id],
        answerable=True, gold_spans=[GoldSpan(paper_id=paper_id, physical_page=2,
            start_offset=start, end_offset=start + len("small samples"), quote="small samples")],
        human_reviewed=False)
    async with app.state.sessions() as session:
        result = await evaluate_retrieval_case(session, case)
        assert result["status"] == "scored" and result["recall_at_k"] == 1.0
        bad = case.model_copy(update={"gold_spans": [case.gold_spans[0].model_copy(
            update={"quote": "invented quote"})]})
        with pytest.raises(ValueError, match="gold span"):
            await evaluate_retrieval_case(session, bad)


def test_evaluation_case_requires_consistent_gold():
    with pytest.raises(ValueError):
        RetrievalCase(case_id="bad", split="test", kind="unanswerable",
            question="What is absent?", allowed_paper_ids=[uuid.uuid4()],
            answerable=False, gold_spans=[GoldSpan(paper_id=uuid.uuid4(),
                physical_page=1, start_offset=0, end_offset=1, quote="x")],
            human_reviewed=True)
