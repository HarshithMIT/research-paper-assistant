import uuid

from pypdf import PdfReader, PdfWriter
from sqlalchemy import select

from app.ingestion import page_chunks, run_once
from app.models import Chunk, Generation, Job, Page, Paper
from tests.conftest import library, mutate, register, upload


def test_chunk_offsets_never_cross_page():
    text = " ".join(f"word{i}" for i in range(1020))
    chunks = list(page_chunks(text))
    assert len(chunks) == 3
    assert all(text[start:end] == body and count <= 500 for start, end, count, body in chunks)
    assert chunks[0][1] > chunks[1][0]
    assert chunks[-1][1] == len(text)


async def test_worker_provenance_search_and_cleanup(client, text_pdf):
    http, app = client
    await register(http, "author@example.org")
    lib = await library(http)
    sent = await upload(http, lib, text_pdf)
    assert sent.status_code == 202, sent.text
    paper_id = sent.json()["paper_id"]
    assert await run_once(app)
    paper = (await http.get(f"/api/v1/papers/{paper_id}")).json()
    assert paper["status"] == "ready", paper
    assert paper["page_count"] == 2
    result = (await http.get(f"/api/v1/papers/{paper_id}/passages", params={"query": "samples limit"})).json()
    assert result["mode"] == "keyword_only" and result["items"]
    item = result["items"][0]
    assert item["physical_page"] == 2
    snapshot = (await http.get(f"/api/v1/papers/{paper_id}/pages/2")).json()
    assert snapshot["text"][item["start_offset"]:item["end_offset"]] == item["excerpt"]
    assert (await http.get(f"/api/v1/papers/{paper_id}/pages/0")).status_code == 404
    async with app.state.sessions() as session:
        saved = await session.get(Paper, uuid.UUID(paper_id))
        assert len(list(await session.scalars(select(Page).where(Page.generation_id == saved.active_generation_id)))) == 2
    await mutate(http, "DELETE", f"/papers/{paper_id}")
    async with app.state.sessions() as session:
        assert not list(await session.scalars(select(Generation)))
        assert not list(await session.scalars(select(Page)))
        assert not list(await session.scalars(select(Chunk)))


async def test_ocr_failure_and_partial_review(client, text_pdf):
    http, app = client
    await register(http, "review@example.org")
    lib = await library(http)
    blank = PdfWriter()
    blank.add_blank_page(width=612, height=792)
    import io
    output = io.BytesIO()
    blank.write(output)
    first = await upload(http, lib, output.getvalue(), key="blank")
    assert first.status_code == 202
    await run_once(app)
    paper_id = first.json()["paper_id"]
    job = (await http.get(f"/api/v1/jobs/{first.json()['job_id']}")).json()
    assert job["state"] == "failed" and job["error"] == "OCR_REQUIRED"
    assert (await http.get(f"/api/v1/papers/{paper_id}/passages", params={"query": "test"})).status_code == 409
    retry = await mutate(http, "POST", f"/papers/{paper_id}/retry", json={"failed_job_id": first.json()["job_id"]})
    assert retry.status_code == 202
    writer = PdfWriter()
    writer.append(PdfReader(io.BytesIO(text_pdf)))
    writer.add_blank_page(width=612, height=792)
    partial = io.BytesIO()
    writer.write(partial)
    await mutate(http, "DELETE", f"/papers/{paper_id}")
    second = await upload(http, lib, partial.getvalue(), key="partial")
    assert second.status_code == 202
    await run_once(app)
    # A retried, deleted job must not block a later accepted upload.
    if (await http.get(f"/api/v1/papers/{second.json()['paper_id']}")).json()["status"] != "needs_review":
        await run_once(app)
    review = (await http.get(f"/api/v1/papers/{second.json()['paper_id']}")).json()
    assert review["status"] == "needs_review", review
    assert review["warning_version"] and len(review["warnings"]) == 1
    refused = await mutate(http, "POST", f"/papers/{second.json()['paper_id']}/acknowledge", json={"warning_version": "stale"})
    assert refused.status_code == 409
    ack = await mutate(http, "POST", f"/papers/{second.json()['paper_id']}/acknowledge", json={"warning_version": review["warning_version"]})
    assert ack.status_code == 202
    await run_once(app)
    ready = (await http.get(f"/api/v1/papers/{second.json()['paper_id']}")).json()
    assert ready["status"] == "ready" and ready["active_generation_id"]
    async with app.state.sessions() as session:
        jobs = list(await session.scalars(select(Job).where(Job.paper_id == uuid.UUID(second.json()["paper_id"]))))
        assert jobs[-1].state == "completed"
