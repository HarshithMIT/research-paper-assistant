import asyncio
import json
import math
import uuid

import httpx
import pytest
from sqlalchemy import select

from app.gemini_provider import GeminiEmbeddingProvider, ProviderError, ProviderLimitError
from app.grounding import ModelAnswer
from app.ingestion import run_once
from app.models import EmbeddingIndex, EmbeddingVector, Job, Paper
from app.retrieval import rank_hybrid
from app.vector_index import unpack_vector
from tests.conftest import library, mutate, register, upload


async def test_embedding_request_is_minimal_and_validated():
    requests = []

    def respond(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={"embeddings": [
            {"values": [4.0, 0.0]}, {"values": [0.0, 3.0]}]})

    provider = GeminiEmbeddingProvider("synthetic-key", dimensions=2,
                                      transport=httpx.MockTransport(respond))
    result = await provider.embed(["first excerpt", "second excerpt"])
    assert result == [[1.0, 0.0], [0.0, 1.0]]
    assert requests[0]["requests"] == [
        {"model": "models/gemini-embedding-001", "content": {"parts": [{"text": text}]},
         "taskType": "RETRIEVAL_DOCUMENT", "outputDimensionality": 2}
        for text in ["first excerpt", "second excerpt"]]
    with pytest.raises(ProviderError):
        await provider.embed(["x" * 6001])

    quota = GeminiEmbeddingProvider("synthetic-key", dimensions=2,
        transport=httpx.MockTransport(lambda _: httpx.Response(429,
            json={"error": {"status": "RESOURCE_EXHAUSTED", "code": 429}})))
    with pytest.raises(ProviderLimitError):
        await quota.embed(["synthetic excerpt"])


async def test_index_requires_consent_then_enables_hybrid_answers(client, text_pdf):
    http, app = client
    await register(http, "semantic@example.org")
    lib = await library(http)
    paper_id = (await upload(http, lib, text_pdf)).json()["paper_id"]
    await run_once(app)

    class FakeEmbeddingProvider:
        model = "test-embedding"
        dimensions = 2
        calls = []
        fail_next = True

        async def embed(self, texts, task_type="RETRIEVAL_DOCUMENT"):
            self.calls.append((texts, task_type))
            if self.fail_next:
                self.fail_next = False
                raise ProviderLimitError("Synthetic quota outage")
            return [[1.0, 0.0] if "samples" in item.lower() or
                    "limits" in item.lower() else [0.0, 1.0] for item in texts]

    class FakeAnswerProvider:
        model = "test-answer"

        async def answer(self, question, evidence):
            assert evidence[0].physical_page == 2
            return ModelAnswer(status="abstained", claims=[], message="Test abstention")

    fake_embedding = FakeEmbeddingProvider()
    app.state.embedding_provider = fake_embedding
    app.state.answer_provider = FakeAnswerProvider()
    status = (await http.get(f"/api/v1/papers/{paper_id}/semantic-index")).json()
    assert status["state"] == "not_built"
    denied = await mutate(http, "POST", f"/papers/{paper_id}/semantic-index")
    assert denied.status_code == 409
    assert fake_embedding.calls == []

    notice = (await http.get("/api/v1/processing-notice")).json()
    await mutate(http, "POST", "/processing-notice/accept",
                 json={"version": notice["version"]})
    requested = await mutate(http, "POST", f"/papers/{paper_id}/semantic-index")
    assert requested.status_code == 202, requested.text
    assert requested.json()["state"] == "building"
    again = await mutate(http, "POST", f"/papers/{paper_id}/semantic-index")
    assert again.json()["job_id"] == requested.json()["job_id"]
    assert await run_once(app)
    failed = (await http.get(f"/api/v1/papers/{paper_id}/semantic-index")).json()
    assert failed["state"] == "failed"
    assert failed["error"] == "PROVIDER_LIMIT_REACHED"
    assert (await http.get(f"/api/v1/papers/{paper_id}/passages?query=samples")).status_code == 200
    retry = await mutate(http, "POST", f"/papers/{paper_id}/semantic-index")
    assert retry.status_code == 202 and retry.json()["job_id"] == requested.json()["job_id"]
    assert await run_once(app)
    status = (await http.get(f"/api/v1/papers/{paper_id}/semantic-index")).json()
    assert status["state"] == "ready"
    async with app.state.sessions() as session:
        index = await session.scalar(select(EmbeddingIndex))
        vectors = list(await session.scalars(select(EmbeddingVector)))
        assert index.state == "ready" and len(vectors) == 2
        assert all(math.isclose(sum(x*x for x in unpack_vector(row.vector, 2)), 1.0)
                   for row in vectors)

    response = await mutate(http, "POST", f"/papers/{paper_id}/answers",
                            json={"question": "What limits broad conclusions?"})
    assert response.status_code == 200, response.text
    assert response.json()["retrieval_mode"] == "hybrid"
    assert len(fake_embedding.calls) == 3
    assert fake_embedding.calls[-1] == (["What limits broad conclusions?"], "RETRIEVAL_QUERY")
    await mutate(http, "DELETE", f"/papers/{paper_id}")
    async with app.state.sessions() as session:
        assert not list(await session.scalars(select(EmbeddingVector)))
        assert not list(await session.scalars(select(EmbeddingIndex)))


def test_hybrid_can_recover_a_semantic_match_missing_keyword_terms():
    import uuid
    from types import SimpleNamespace

    a, b = uuid.uuid4(), uuid.uuid4()
    chunks = [SimpleNamespace(id=a, text="control group improved precision",
                              physical_page=1, start_offset=0),
              SimpleNamespace(id=b, text="small cohort restricts external validity",
                              physical_page=2, start_offset=0)]
    ranked = rank_hybrid(chunks, "generalizability", {a: [0.0, 1.0], b: [1.0, 0.0]},
                         [1.0, 0.0])
    assert ranked[0].id == b


async def test_delete_during_embedding_cannot_publish_vectors(client, text_pdf):
    http, app = client
    await register(http, "embedding-race@example.org")
    paper_id = (await upload(http, await library(http), text_pdf)).json()["paper_id"]
    await run_once(app)
    started = asyncio.Event()
    release = asyncio.Event()

    class PausedEmbeddingProvider:
        model = "race-embedding"
        dimensions = 2

        async def embed(self, texts, task_type="RETRIEVAL_DOCUMENT"):
            started.set()
            await release.wait()
            return [[1.0, 0.0] for _ in texts]

    app.state.embedding_provider = PausedEmbeddingProvider()
    notice = (await http.get("/api/v1/processing-notice")).json()
    assert (await mutate(http, "POST", "/processing-notice/accept",
                  json={"version": notice["version"]})).status_code == 200
    assert (await mutate(http, "POST", f"/papers/{paper_id}/semantic-index")).status_code == 202
    worker = asyncio.create_task(run_once(app))
    await asyncio.wait_for(started.wait(), 5)
    assert (await mutate(http, "DELETE", f"/papers/{paper_id}")).status_code == 202
    release.set()
    assert await asyncio.wait_for(worker, 5)
    async with app.state.sessions() as session:
        assert not list(await session.scalars(select(EmbeddingIndex)))
        assert not list(await session.scalars(select(EmbeddingVector)))


async def test_old_provider_job_cannot_send_passages_to_gemini(client, text_pdf):
    http, app = client
    await register(http, "provider-switch@example.org")
    paper_id = (await upload(http, await library(http), text_pdf)).json()["paper_id"]
    await run_once(app)

    class CountingEmbeddingProvider:
        model = "gemini-embedding-001"
        dimensions = 768
        calls = 0

        async def embed(self, texts, task_type="RETRIEVAL_DOCUMENT"):
            self.calls += 1
            return [[1.0] + [0.0] * 767 for _ in texts]

    provider = CountingEmbeddingProvider()
    app.state.embedding_provider = provider
    notice = (await http.get("/api/v1/processing-notice")).json()
    assert (await mutate(http, "POST", "/processing-notice/accept",
                  json={"version": notice["version"]})).status_code == 200
    async with app.state.sessions() as session:
        paper = await session.get(Paper, uuid.UUID(paper_id))
        job = Job(owner_id=paper.owner_id, paper_id=paper.id, kind="embed",
                  state="queued", stage="embedding")
        session.add(job)
        await session.flush()
        session.add(EmbeddingIndex(paper_id=paper.id,
            generation_id=paper.active_generation_id, job_id=job.id,
            model_id="text-embedding-3-small", dimensions=512, state="building"))
        await session.commit()
    assert await run_once(app)
    assert provider.calls == 0
    async with app.state.sessions() as session:
        old = await session.get(Job, job.id)
        assert old.state == "failed" and old.error_code == "INDEX_MODEL_OR_NOTICE_CHANGED"
    assert (await http.get(f"/api/v1/papers/{paper_id}/semantic-index")).json()["state"] == "not_built"
