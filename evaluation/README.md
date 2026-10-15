# Retrieval benchmark format

This is an exploratory, local-only BM25 Recall@5 runner. It does not call an AI provider or establish the SRS release gate. A human must label and review the benchmark. Keep private or licensed papers and their case data outside Git unless sharing is permitted.

Create a UTF-8 JSON Lines file with one case per line. A single-paper answerable case looks like this; replace the illustrative UUID, page offsets, and quote with values from the active page snapshot:

```json
{"case_id":"dev-001","split":"development","kind":"factual","question":"What limits generalization?","allowed_paper_ids":["00000000-0000-0000-0000-000000000001"],"answerable":true,"gold_spans":[{"paper_id":"00000000-0000-0000-0000-000000000001","physical_page":2,"start_offset":15,"end_offset":28,"quote":"small samples"}],"human_reviewed":false}
```

`start_offset` is inclusive and `end_offset` is exclusive in the extracted page text returned by `/api/v1/papers/{paper_id}/pages/{physical_page}`. The runner rejects a case if its quote does not match that exact span in the current generation. Set `human_reviewed` to `true` only after a person checks the question and gold evidence. Unanswerable cases have `answerable: false` and an empty `gold_spans` array; this retrieval-only runner records them as unscored. Multi-paper comparison cases are recorded as unsupported rather than silently included in the score.

Copy `config.example.json` to a local config, point `benchmark` to your JSONL file, and run from the project root after committing code:

```powershell
.\.venv\Scripts\python.exe scripts/evaluate_retrieval.py --config path\to\config.json
```

The command prints the path to an ignored JSON report under `evaluation/runs/`. Pass `--run-id` with the printed run UUID to resume an interrupted run. The report pins the code revision, config checksum, benchmark checksum, and active generation IDs, and flags operational failures separately. It contains IDs and metrics but no question or paper text. The SRS release benchmark additionally needs 200 manually reviewed cases across 40 usable papers, disjoint development/test papers, comparison cases, three generation runs, human scoring of citations and correctness, latency and cost reporting, and every release gate in Section 13.
