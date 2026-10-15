import asyncio
import threading

from sqlalchemy import select

from app import ingestion
from app.models import Chunk, Generation, Page, Paper
from tests.conftest import library, mutate, register, upload


async def test_deletion_during_parsing_cannot_publish_generation(client, text_pdf, monkeypatch):
    http, app = client
    await register(http, "racing@example.org")
    lib = await library(http)
    sent = await upload(http, lib, text_pdf)
    assert sent.status_code == 202
    started = threading.Event()
    finish = threading.Event()
    original = ingestion.extract

    def stalled_extract(content, timeout):
        started.set()
        assert finish.wait(5)
        return original(content, timeout)

    monkeypatch.setattr(ingestion, "extract", stalled_extract)
    running = asyncio.create_task(ingestion.run_once(app))
    assert await asyncio.to_thread(started.wait, 5)
    deleted = await mutate(http, "DELETE", f"/papers/{sent.json()['paper_id']}")
    assert deleted.status_code == 202
    finish.set()
    await running
    assert (await http.get(f"/api/v1/papers/{sent.json()['paper_id']}")).status_code == 404
    async with app.state.sessions() as session:
        assert not list(await session.scalars(select(Paper)))
        assert not list(await session.scalars(select(Generation)))
        assert not list(await session.scalars(select(Page)))
        assert not list(await session.scalars(select(Chunk)))
