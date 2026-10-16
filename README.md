# Research Paper Assistant

A private local workspace for research PDFs. The current development build supports accounts, libraries, PDF upload, page text extraction, keyword passage search, review of weak extractions, deletion, and consent-gated grounded answers with saved history, feedback, and Markdown export. A per-paper semantic index enables hybrid retrieval for answers. Hosted answers and indexing require an OpenAI API key. It does not yet compare papers.

## Run on Windows

From this directory in PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]" -c requirements.lock
npm ci --prefix web
npm run build --prefix web
.\.venv\Scripts\python.exe scripts/setup.py
.\.venv\Scripts\python.exe -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000
```

In a second terminal, from this directory, run the durable ingestion worker:

```powershell
.\.venv\Scripts\python.exe -m app.worker
```

Open `http://127.0.0.1:8000`. The setup command creates a local secret in `.env`, applies migrations, and stores SQLite data and PDFs under `.data`. Both paths are ignored by Git. The app binds to loopback and refuses public deployment in this development build.

To enable hosted answers, create a project API key in your own OpenAI Platform account and add `RPA_OPENAI_API_KEY=...` to the ignored local `.env` file. Restart both the API and worker processes. Do not commit or paste the key into chat. Each app account must accept the current processing notice before its questions, selected PDF excerpts, or explicitly indexed passages can be sent. Build each paper's semantic index from its detail view; indexing is optional and keyword answers work while it builds or after a failed job. The original PDF and account identifier are not sent. Without a key, upload and keyword passage search remain available, while the answer endpoint returns `INFERENCE_NOT_CONFIGURED`.

After requesting password recovery, inspect the local-only mailbox in the terminal:

```powershell
.\.venv\Scripts\python.exe scripts/local_mail.py your-email@example.com
```

The local mailbox is a development substitute for email delivery. Recovery tokens expire after 30 minutes and a successful password reset invalidates active sessions.

## Optional Docker Compose

Docker was not available on the development machine, so this path has not yet been smoke-tested. Run the Python setup command above first to generate `.env`, then run `docker compose up --build`. Compose exposes the API only on `127.0.0.1:8000`, uses PostgreSQL, and starts the worker separately. The Compose database password is for local development only.

## Verification

```powershell
.\.venv\Scripts\python.exe -m ruff check app tests scripts migrations
.\.venv\Scripts\python.exe -m alembic check
.\.venv\Scripts\python.exe -m pytest -q
npm run build --prefix web
```

The tests cover authentication, CSRF and origin checks, account isolation, quota races, PDF validation and deduplication, deletion, OCR-required errors, partial extraction review, passage offsets, consent gating, provider request shape, semantic index retry and cleanup, hybrid ranking, server-owned citation checks, answer-history isolation, feedback, and cleanup. Provider tests use fake HTTP responses. On 2026-10-16, a synthetic live answer request succeeded with the locally configured key. Synthetic embedding requests reached OpenAI but returned `credit_balance_exhausted`; the app now reports that condition explicitly, and live hybrid retrieval remains unverified until the API project has credits. The parser runs in a child process with a 60-second timeout; on Linux it also has CPU and memory limits. Windows local execution does not yet provide a network-isolated parser sandbox.

## Development status

| SRS area | Current state |
| --- | --- |
| FR01–06 | Implemented locally: accounts, ownership, libraries, upload limits, independent files, and deduplication. |
| FR07 | Immediate logical deletion and retryable active-file cleanup implemented. Backup expiry and restore testing are pending. |
| FR08 | OpenAI processing notice and per-account acceptance are implemented. External calls remain disabled without a local API key. |
| FR09–14 | Durable database jobs, page text snapshots, offsets, page-bounded chunks, partial extraction review, retry, OCR detection, and optional generation-bound embedding indexes are implemented. Geometry, robust multi-column/table handling, and reindexing remain. |
| FR15–20 | Private BM25 passage search and consent-gated hybrid retrieval for answers are available. Index vectors are stored locally. Reranking and hybrid evaluation remain. |
| FR21–33 | A single-paper answer baseline uses structured output, exact-quote checks, server-owned page citations, and abstention. Answers and one editable feedback record per answer are stored locally and removed with the paper; current completed answers can be exported as Markdown with provenance. An exploratory, resumable local Recall@5 runner validates labeled spans and pins run artifacts, but currently scores BM25 only. Semantic support still requires human evaluation. Multi-turn conversations, comparison, other export formats, full evaluation, and cost tracking remain. |
| NFR01–12 | Tests currently cover parts of security, privacy, and reproducibility. Benchmarks, public security controls, recovery, usability, and accessibility reviews remain. |

The application is intentionally limited to local use. Do not expose it to the internet. Search results are excerpts from extracted pages; they are not generated answers or verified scientific claims.

## Architecture decisions

- **FastAPI and SQLAlchemy** follow the SRS proposal. **FastAPI Users** supplies maintained password handling and database-backed sessions; the cookie is HttpOnly and SameSite Strict. Mutations require a CSRF token. A public release will require TLS and Secure cookies.
- **SQLite locally, PostgreSQL through Compose** keeps the initial build runnable without Docker. The schema is managed by Alembic. Ownership filters are applied in every resource lookup; uploads and deletions serialize account quota changes.
- **Private local object storage** uses server-generated keys. The original PDF stays immutable. A later storage adapter can support private S3-compatible storage.
- **The database is the durable ingestion queue.** The worker leases accepted jobs and can reclaim expired leases after a restart. Page snapshots are immutable. Keyword search uses one active generation per paper and ranks its chunks locally with BM25. Optional embedding indexes are bound to that generation and published only after all vectors are stored; incomplete or failed indexes never affect answers.
- **OpenAI is the first hosted provider.** Answers use `gpt-6-luna` with structured output and `store=false`; explicit semantic indexing uses `text-embedding-3-small` at 512 dimensions. Chunk vectors are packed as local float32 values. Hybrid retrieval uses reciprocal-rank fusion of BM25 and cosine-similarity rankings. The answer endpoint sends at most eight selected excerpts per question after notice acceptance. The semantic index is intentionally opt-in because indexing sends every extracted passage from that paper to OpenAI and incurs usage charges. Stored chunks retain the `none-keyword-only` marker because the optional vectors live in a separate generation-bound table.
- **Citations are built by the server.** A model may return only a claim, an opaque evidence ID, and an exact quote. The server verifies that the evidence belongs to the active paper generation and that offsets and hashes match the saved page snapshot. This proves citation provenance, not that a claim is scientifically entailed by its quote. The human-reviewed benchmark must measure that distinction.

OpenAI's [GPT-6 Luna model page](https://developers.openai.com/api/docs/models/gpt-6-luna) documents structured output support and published token prices; the [embedding model page](https://developers.openai.com/api/docs/models/text-embedding-3-small) documents its price. The [API data-controls guide](https://developers.openai.com/api/docs/guides/your-data) says API inputs are not used for model training by default, describes abuse-monitoring retention, and explains Responses storage behavior. Model availability, prices, and account limits must be checked again before a paid pilot.

## Next implementation milestones

1. Live-test the OpenAI answer and embedding requests after the owner configures a key; set spending budgets before any broader pilot.
2. Evaluate hybrid retrieval and citation faithfulness against the keyword baseline, then add reranking only if the benchmark supports it.
3. Add multi-turn conversation, comparison, usage budgets, and the complete generation/human evaluation runner.
4. Build the human-reviewed benchmark, run all release gates, and test Docker, deployment, backups, accessibility, and usability.

The controlling requirement document is `Research_Paper_Assistant_SRS.docx` supplied by the project owner; it is reference material, not a runtime configuration file.
