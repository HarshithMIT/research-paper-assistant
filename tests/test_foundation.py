import asyncio
import uuid

from sqlalchemy import select

from app.models import Mail, Paper
from tests.conftest import library, mutate, register, upload


async def test_auth_csrf_logout_and_recovery(client):
    http, app = client
    assert (await http.get("/api/v1/me")).status_code == 401
    assert (await http.post("/api/v1/libraries", json={"name": "Blocked"})).status_code == 403
    await register(http, "one@example.org")
    assert (await http.get("/api/v1/me")).status_code == 200
    hostile = await mutate(http, "POST", "/libraries", json={"name": "Blocked"},
                           headers={"Origin": "https://hostile.example"})
    assert hostile.status_code == 403
    assert (await mutate(http, "POST", "/auth/session/logout")).status_code == 204
    assert (await http.get("/api/v1/me")).status_code == 401
    response = await mutate(http, "POST", "/auth/forgot-password", json={"email": "one@example.org"})
    assert response.status_code == 202
    async with app.state.sessions() as session:
        token = (await session.scalar(select(Mail).where(Mail.recipient == "one@example.org"))).token
    reset = await mutate(http, "POST", "/auth/reset-password", json={"token": token,
                                      "password": "a different long password"})
    assert reset.status_code == 200
    replay = await mutate(http, "POST", "/auth/reset-password", json={"token": token,
                                       "password": "another long password"})
    assert replay.status_code == 400


async def test_ownership_upload_dedup_range_and_deletion(client, pdf_bytes):
    http, app = client
    await register(http, "one@example.org")
    library_id = await library(http)
    first = await upload(http, library_id, pdf_bytes)
    assert first.status_code == 202, first.text
    paper_id, job_id = first.json()["paper_id"], first.json()["job_id"]
    assert (await upload(http, library_id, pdf_bytes)).json()["paper_id"] == paper_id
    duplicate = await upload(http, library_id, pdf_bytes, key="newkey")
    assert duplicate.status_code == 200 and duplicate.json()["duplicate"] is True
    conflict = await upload(http, library_id, pdf_bytes, key="key1", filename="other.pdf")
    assert conflict.status_code == 409
    content = await http.get(f"/api/v1/papers/{paper_id}/file", headers={"Range": "bytes=0-4"})
    assert content.status_code == 206 and content.content == b"%PDF-"
    assert (await http.get(f"/api/v1/jobs/{job_id}")).json()["state"] == "queued"
    await mutate(http, "POST", "/auth/session/logout")
    await register(http, "two@example.org")
    for path in [f"/papers/{paper_id}", f"/papers/{paper_id}/file", f"/jobs/{job_id}",
                 f"/libraries/{library_id}/papers"]:
        assert (await http.get("/api/v1" + path)).status_code == 404
    assert (await upload(http, library_id, pdf_bytes, key="hostile")).status_code == 404
    await mutate(http, "POST", "/auth/session/logout")
    await mutate(http, "POST", "/auth/session/login", data={"username": "one@example.org",
                                                           "password": "a long test password 123"})
    deleted = await mutate(http, "DELETE", f"/papers/{paper_id}")
    assert deleted.status_code == 202
    assert (await http.get(f"/api/v1/papers/{paper_id}/file")).status_code == 404
    assert (await http.get(f"/api/v1/jobs/{job_id}")).status_code == 404
    assert not app.state.storage.path(paper_id.replace("-", "")).exists()
    async with app.state.sessions() as session:
        assert await session.scalar(select(Paper).where(Paper.id == uuid.UUID(paper_id))) is None


async def test_validation_quotas_and_independent_files(client, pdf_bytes):
    http, _ = client
    await register(http, "researcher@example.org")
    lib = await library(http)
    bad = await upload(http, lib, b"%PDF-not-a-pdf", key="bad")
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "PDF_INVALID"
    wrong = await upload(http, lib, b"not a PDF", key="type")
    assert wrong.status_code == 415
    good = await upload(http, lib, pdf_bytes, key="good")
    assert good.status_code == 202
    names = (await http.get(f"/api/v1/libraries/{lib}/papers")).json()["items"]
    assert len(names) == 1
    await upload(http, lib, pdf_bytes + b"\n%changed", key="second")
    third = await upload(http, lib, pdf_bytes + b"\n%yet-again", key="third")
    assert third.status_code == 429 and third.json()["error"]["code"] == "QUOTA_EXCEEDED"
    for x in range(4):
        await library(http, f"Library {x}")
    over = await mutate(http, "POST", "/libraries", json={"name": "Too many"})
    assert over.status_code == 429


async def test_concurrent_uploads_cannot_exceed_quota(client, pdf_bytes):
    http, app = client
    await register(http, "race@example.org")
    lib = await library(http)
    attempts = await asyncio.gather(*(
        upload(http, lib, pdf_bytes + f"\n%{i}".encode(), key=f"parallel-{i}") for i in range(4)))
    assert sorted(x.status_code for x in attempts) == [202, 202, 429, 429]
    async with app.state.sessions() as session:
        assert len(list(await session.scalars(select(Paper)))) == 2


async def test_account_deletion_revokes_access_and_scrubs_active_content(client, pdf_bytes):
    http, app = client
    password = await register(http, "delete-me@example.org")
    user_id = (await http.get("/api/v1/me")).json()["id"]
    lib = await library(http)
    uploaded = await upload(http, lib, pdf_bytes)
    assert uploaded.status_code == 202
    refused = await mutate(http, "DELETE", "/account", json={"confirm": True, "password": "wrong"})
    assert refused.status_code == 400
    deleted = await mutate(http, "DELETE", "/account", json={"confirm": True, "password": password})
    assert deleted.status_code == 202, deleted.text
    assert (await http.get("/api/v1/me")).status_code == 401
    async with app.state.sessions() as session:
        from app.models import User
        former = await session.get(User, uuid.UUID(user_id))
        assert former is not None and not former.is_active
        assert former.email.startswith("deleted-")
        assert not list(await session.scalars(select(Paper)))
