import hashlib
import json

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.gemini_provider import GeminiAnswerProvider
from app.grounding import Evidence, GroundingError, ModelAnswer, resolve_answer
from app.ingestion import run_once
from app.models import AnswerFeedback, AnswerRecord, User
from tests.conftest import library, mutate, register, upload


def evidence():
    page = "Methods show higher recall, but the small sample limits generalization."
    excerpt = page[0:26]
    return Evidence("chunk-1", "paper-1", "gen-1", 2, "ii", 0, 26, excerpt,
        hashlib.sha256(excerpt.encode()).hexdigest(), page,
        hashlib.sha256(page.encode()).hexdigest())


def answer(**changes):
    body = {"status": "answered", "message": "", "claims": [{"text": "Recall improved.",
        "evidence_id": "chunk-1", "supporting_quote": "higher recall"}]}
    body.update(changes)
    return ModelAnswer.model_validate(body)


def test_server_owned_citation_and_invalid_model_fields():
    item = evidence()
    result = resolve_answer(answer(), [item], "paper-1", "gen-1")
    assert result["claims"][0]["citation"]["physical_page"] == 2
    assert result["claims"][0]["citation"]["printed_page_label"] == "ii"
    with pytest.raises(ValidationError):
        answer(claims=[{"text": "Recall improved.", "evidence_id": "chunk-1",
                        "supporting_quote": "higher recall", "page": 999}])
    with pytest.raises(GroundingError):
        resolve_answer(answer(claims=[{"text": "Invented", "evidence_id": "chunk-1",
            "supporting_quote": "not in page"}]), [item], "paper-1", "gen-1")
    with pytest.raises(GroundingError):
        resolve_answer(answer(), [item], "paper-1", "gen-2")
    with pytest.raises(GroundingError):
        resolve_answer(answer(), [item], "other-paper", "gen-1")
    with pytest.raises(GroundingError):
        resolve_answer(answer(), [Evidence(**{**item.__dict__, "page_hash": "0" * 64})],
                       "paper-1", "gen-1")


def test_abstention_cannot_carry_claims():
    result = resolve_answer(ModelAnswer(status="abstained", claims=[], message="Not enough evidence"),
                            [evidence()], "paper-1", "gen-1")
    assert result == {"status": "abstained", "message": "Not enough evidence", "claims": []}
    with pytest.raises(ValidationError):
        answer(status="abstained", message="Not enough evidence")


async def test_provider_request_is_stateless_and_minimal():
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(200, json={"candidates": [{"finishReason": "STOP",
            "content": {"parts": [{"text": json.dumps({"status": "abstained",
                "claims": [], "message": "Evidence is insufficient."})}]}}]})

    provider = GeminiAnswerProvider("synthetic-test-key", transport=httpx.MockTransport(respond))
    result = await provider.answer("What was found?", [evidence()])
    assert result.status == "abstained"
    assert len(requests) == 1
    body = json.loads(requests[0].content)
    assert body["store"] is False
    assert requests[0].url.path.endswith("/gemini-3.5-flash-lite:generateContent")
    assert body["generationConfig"]["responseMimeType"] == "application/json"
    assert body["generationConfig"]["responseJsonSchema"]["additionalProperties"] is False
    prompt = body["contents"][0]["parts"][0]["text"]
    assert "paper-1" not in prompt and "gen-1" not in prompt
    assert "Methods show" in prompt


async def test_answer_requires_notice_and_rechecks_source(client, text_pdf):
    http, app = client
    await register(http, "answer@example.org")
    lib = await library(http)
    created = await upload(http, lib, text_pdf)
    paper_id = created.json()["paper_id"]
    await run_once(app)
    question = {"question": "What limits broad conclusions?"}
    no_key = await mutate(http, "POST", f"/papers/{paper_id}/answers", json=question)
    assert no_key.status_code == 503 and no_key.json()["error"]["code"] == "INFERENCE_NOT_CONFIGURED"

    class FakeProvider:
        model = "fake-model"
        calls = 0

        async def answer(self, question, items):
            self.calls += 1
            assert question == "What limits broad conclusions?"
            assert items[0].physical_page == 2
            return answer(claims=[{"text": "Small samples limit generalization.",
                "evidence_id": items[0].evidence_id, "supporting_quote": "small samples"}])

    fake = FakeProvider()
    app.state.answer_provider = fake
    async with app.state.sessions() as session:
        account = await session.scalar(select(User).where(User.email == "answer@example.org"))
        account.notice_version = "openai-text-embeddings-2026-10-16"
        await session.commit()
    required = await mutate(http, "POST", f"/papers/{paper_id}/answers", json=question)
    assert required.status_code == 409 and required.json()["error"]["code"] == "NOTICE_REQUIRED"
    notice = (await http.get("/api/v1/processing-notice")).json()
    assert notice["accepted"] is False and notice["external_inference_enabled"] is True
    stale = await mutate(http, "POST", "/processing-notice/accept", json={"version": "old"})
    assert stale.status_code == 409
    accepted = await mutate(http, "POST", "/processing-notice/accept",
                            json={"version": notice["version"]})
    assert accepted.status_code == 200
    response = await mutate(http, "POST", f"/papers/{paper_id}/answers", json=question)
    assert response.status_code == 200, response.text
    assert response.json()["claims"][0]["citation"]["physical_page"] == 2
    assert response.json()["retrieval_mode"] == "keyword_only"
    answer_id = response.json()["answer_id"]
    history = (await http.get(f"/api/v1/papers/{paper_id}/answers")).json()
    assert history["items"][0]["answer_id"] == answer_id
    export = await http.get(f"/api/v1/answers/{answer_id}/export")
    assert export.status_code == 200
    assert "physical PDF page 2" in export.text and "small samples" in export.text
    assert "attachment" in export.headers["content-disposition"]
    bad_feedback = await mutate(http, "POST", f"/answers/{answer_id}/feedback",
        json={"verdict": "helpful", "issue": "wrong_citation"})
    assert bad_feedback.status_code == 422
    feedback = await mutate(http, "POST", f"/answers/{answer_id}/feedback",
        json={"verdict": "not_helpful", "issue": "incomplete", "comment": "Missed a caveat"})
    assert feedback.status_code == 200
    assert feedback.json()["issue"] == "incomplete"
    assert fake.calls == 1
    await mutate(http, "POST", "/auth/session/logout")
    await register(http, "different@example.org")
    assert (await http.get(f"/api/v1/papers/{paper_id}/answers")).status_code == 404
    assert (await http.get(f"/api/v1/answers/{answer_id}/export")).status_code == 404
    assert (await mutate(http, "POST", f"/answers/{answer_id}/feedback",
            json={"verdict": "helpful"})).status_code == 404
    await mutate(http, "POST", "/auth/session/logout")
    await mutate(http, "POST", "/auth/session/login",
                 data={"username": "answer@example.org", "password": "a long test password 123"})
    await mutate(http, "DELETE", f"/papers/{paper_id}")
    missing = await mutate(http, "POST", f"/papers/{paper_id}/answers", json=question)
    assert missing.status_code == 404 and fake.calls == 1
    async with app.state.sessions() as session:
        assert not list(await session.scalars(select(AnswerRecord)))
        assert not list(await session.scalars(select(AnswerFeedback)))
