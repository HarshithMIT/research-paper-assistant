# Research Paper Assistant

A private local workspace for research PDFs. The current development build supports accounts, libraries, PDF upload, page text extraction, keyword passage search, review of weak extractions, and deletion. It does not yet generate answers or compare papers.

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

The tests cover authentication, CSRF and origin checks, account isolation, quota races, PDF validation and deduplication, deletion, OCR-required errors, partial extraction review, and passage offsets. The parser runs in a child process with a 60-second timeout; on Linux it also has CPU and memory limits. Windows local execution does not yet provide a network-isolated parser sandbox.

## Development status

| SRS area | Current state |
| --- | --- |
| FR01–06 | Implemented locally: accounts, ownership, libraries, upload limits, independent files, and deduplication. |
| FR07 | Immediate logical deletion and retryable active-file cleanup implemented. Backup expiry and restore testing are pending. |
| FR08 | Local notice is shown; external inference is disabled. Provider notice and acceptance are pending provider choice. |
| FR09–14 | Durable database jobs, page text snapshots, offsets, page-bounded chunks, partial extraction review, retry, and OCR detection are implemented. Embedding generations, geometry, robust multi-column/table handling, and reindexing remain. |
| FR15–20 | A private keyword passage search is available for development. Vector/hybrid retrieval and reranking remain. |
| FR21–33 | Grounded Q&A, citation validation, conversations, comparison, exports, feedback, evaluations, and cost tracking remain. |
| NFR01–12 | Tests currently cover parts of security, privacy, and reproducibility. Benchmarks, public security controls, recovery, usability, and accessibility reviews remain. |

The application is intentionally limited to local use. Do not expose it to the internet. Search results are excerpts from extracted pages; they are not generated answers or verified scientific claims.

## Architecture decisions

- **FastAPI and SQLAlchemy** follow the SRS proposal. **FastAPI Users** supplies maintained password handling and database-backed sessions; the cookie is HttpOnly and SameSite Strict. Mutations require a CSRF token. A public release will require TLS and Secure cookies.
- **SQLite locally, PostgreSQL through Compose** keeps the initial build runnable without Docker. The schema is managed by Alembic. Ownership filters are applied in every resource lookup; uploads and deletions serialize account quota changes.
- **Private local object storage** uses server-generated keys. The original PDF stays immutable. A later storage adapter can support private S3-compatible storage.
- **The database is the durable ingestion queue.** The worker leases accepted jobs and can reclaim expired leases after a restart. Page snapshots are immutable. Search uses one active generation per paper.
- **No hosted provider is selected.** Chunks carry the explicit marker `none-keyword-only`; no vector index or model claim is implied. Provider selection and its data notice precede external processing.

## Next implementation milestones

1. Select exact embedding, reranking, and generation providers and review their data terms, costs, and model limits.
2. Add vector generations and hybrid retrieval, then grounded answers, citation validation, and a page-linked evidence viewer.
3. Add conversation, comparison, exports, feedback, usage budgets, and the reproducible evaluation runner.
4. Build the human-reviewed benchmark, run all release gates, and test Docker, deployment, backups, accessibility, and usability.

The controlling requirement document is `Research_Paper_Assistant_SRS.docx` supplied by the project owner; it is reference material, not a runtime configuration file.
