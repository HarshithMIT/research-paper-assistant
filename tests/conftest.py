import io

import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.config import Settings
from app.main import create_app


@pytest.fixture
def pdf_bytes():
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


@pytest.fixture
def text_pdf():
    writer = PdfWriter()
    for text in [
        "The study evaluates retrieval over a corpus of research papers and reports a clear improvement in evidence recall.",
        "The authors note that small samples limit broad conclusions and recommend further evaluation across different fields.",
    ]:
        page = writer.add_blank_page(width=612, height=792)
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica")})
        reference = writer._add_object(font)
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"):
            DictionaryObject({NameObject("/F1"): reference})})
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode("ascii"))
        page[NameObject("/Contents")] = writer._add_object(stream)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


@pytest.fixture
def test_app(tmp_path, monkeypatch):
    db_file = tmp_path / "test.db"
    db_url = f"sqlite+aiosqlite:///{db_file.as_posix()}"
    secret = "s" * 48
    monkeypatch.setenv("RPA_DATABASE_URL", db_url)
    monkeypatch.setenv("RPA_AUTH_SECRET", secret)
    command.upgrade(Config("alembic.ini"), "head")
    settings = Settings(database_url=db_url, data_dir=tmp_path / "private", auth_secret=secret,
                        max_papers=2, gemini_api_key="")
    return create_app(settings)


@pytest.fixture
async def client(test_app):
    app = test_app
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as http:
            yield http, app


async def mutate(http, method, path, **kwargs):
    token = (await http.get("/api/v1/auth/csrf")).json()["csrf_token"]
    headers = {"X-CSRF-Token": token, **kwargs.pop("headers", {})}
    return await http.request(method, "/api/v1" + path, headers=headers, **kwargs)


async def register(http, email):
    password = "a long test password 123"
    result = await mutate(http, "POST", "/auth/register", json={"email": email, "password": password})
    assert result.status_code == 201, result.text
    result = await mutate(http, "POST", "/auth/session/login", data={"username": email, "password": password})
    assert result.status_code == 204, result.text
    return password


async def library(http, name="Notes"):
    result = await mutate(http, "POST", "/libraries", json={"name": name})
    assert result.status_code == 201, result.text
    return result.json()["library_id"]


async def upload(http, library_id, content, key="key1", filename="paper.pdf"):
    return await mutate(http, "POST", f"/libraries/{library_id}/papers",
        files={"file": (filename, content, "application/pdf")}, headers={"Idempotency-Key": key})
