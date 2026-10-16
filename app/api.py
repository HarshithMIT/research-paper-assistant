import asyncio
import base64
import binascii
import hashlib
import uuid
from datetime import UTC, timedelta
from pathlib import PurePosixPath
from typing import Literal

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    Header,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import delete, func, select, update

from .auth import current_user
from .db import get_session
from .errors import Problem
from .export import answer_markdown
from .gemini_provider import (
    EMBEDDING_DIMENSIONS,
    EMBEDDING_MODEL,
    GENERATOR_MODEL,
    ProviderError,
    ProviderLimitError,
)
from .grounding import Evidence, GroundingError, resolve_answer
from .models import (
    AccessToken,
    AnswerFeedback,
    AnswerRecord,
    Chunk,
    Deletion,
    EmbeddingIndex,
    EmbeddingVector,
    Generation,
    IdempotencyRecord,
    Job,
    Library,
    Mail,
    Page,
    Paper,
    User,
    now,
)
from .pdf import validate_pdf
from .privacy import PROVIDER_NOTICE_VERSION
from .retrieval import rank_chunks, rank_hybrid, terms
from .security import csrf_token
from .vector_index import unpack_vector

router = APIRouter(prefix="/api/v1")


class LibraryInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=120)


class Confirmation(BaseModel):
    confirm: bool


class AccountDeletion(Confirmation):
    password: str = Field(min_length=1, max_length=128)


class Acknowledgment(BaseModel):
    warning_version: str = Field(min_length=1, max_length=64)


class RetryInput(BaseModel):
    failed_job_id: uuid.UUID


class NoticeAcceptance(BaseModel):
    version: str


class QuestionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    question: str = Field(min_length=3, max_length=500)


class FeedbackInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    verdict: Literal["helpful", "not_helpful"]
    issue: Literal["unsupported", "wrong_citation", "incomplete", "other"] | None = None
    comment: str | None = Field(default=None, max_length=1000)


class MetadataInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str | None = Field(default=None, min_length=1, max_length=500)
    authors: list[str] | None = Field(default=None, max_length=100)
    year: int | None = Field(default=None, ge=1000, le=9999)
    doi: str | None = Field(default=None, max_length=255)

    @field_validator("authors")
    @classmethod
    def valid_authors(cls, value):
        if value is not None and any(not x.strip() or len(x) > 200 for x in value):
            raise ValueError("Authors must be 1 to 200 characters")
        return [x.strip() for x in value] if value is not None else value


def library_json(row):
    return {"library_id": str(row.id), "name": row.name, "created_at": row.created_at.isoformat()}


def paper_json(row):
    return {"paper_id": str(row.id), "library_id": str(row.library_id), "filename": row.filename,
            "title": row.title, "authors": row.authors, "year": row.year, "doi": row.doi,
            "size_bytes": row.size_bytes, "page_count": row.page_count, "status": row.state,
            "created_at": row.created_at.isoformat(), "warnings": row.extraction_warnings,
            "warning_version": row.warning_version,
            "active_generation_id": str(row.active_generation_id) if row.active_generation_id else None}


def cursor_id(cursor):
    try:
        return uuid.UUID(base64.urlsafe_b64decode(cursor).decode())
    except (binascii.Error, ValueError, UnicodeError) as exc:
        raise Problem(422, "CURSOR_INVALID", "Invalid page cursor.") from exc


def page_response(rows, limit, serializer):
    more = len(rows) > limit
    items = rows[:limit]
    cursor = base64.urlsafe_b64encode(str(items[-1].id).encode()).decode() if more else None
    return {"items": [serializer(x) for x in items], "next_cursor": cursor}


async def lock_account(session, user):
    # An actual UPDATE serializes quota mutations on both PostgreSQL and SQLite.
    # Lock before reads; every library/upload/deletion mutation follows this order.
    result = await session.execute(update(User).where(User.id == user.id, User.is_active.is_(True))
                                   .values(quota_version=User.quota_version + 1))
    if result.rowcount != 1:
        raise Problem(401, "SESSION_EXPIRED", "Sign in to continue.")


async def owned_library(session, user, library_id):
    row = await session.scalar(select(Library).where(Library.id == library_id,
        Library.owner_id == user.id, Library.deleted_at.is_(None)))
    if not row:
        raise Problem(404, "NOT_FOUND", "Resource not found.")
    return row


async def owned_paper(session, user, paper_id):
    row = await session.scalar(select(Paper).join(Library, Paper.library_id == Library.id).where(
        Paper.id == paper_id, Paper.owner_id == user.id, Library.owner_id == user.id,
        Paper.deleted_at.is_(None), Library.deleted_at.is_(None)))
    if not row:
        raise Problem(404, "NOT_FOUND", "Resource not found.")
    return row


@router.get("/auth/csrf")
async def csrf(request: Request):
    return {"csrf_token": csrf_token(request.app.state.settings.auth_secret.get_secret_value(),
                                     request.cookies.get("rpa_session", ""))}


@router.get("/me")
async def me(request: Request, user=Depends(current_user), session=Depends(get_session)):
    active = Paper.owner_id == user.id, Paper.deleted_at.is_(None)
    count, size = (await session.execute(select(func.count(Paper.id), func.coalesce(func.sum(Paper.size_bytes), 0)).where(*active))).one()
    libraries = await session.scalar(select(func.count(Library.id)).where(Library.owner_id == user.id, Library.deleted_at.is_(None)))
    s = request.app.state.settings
    return {"id": str(user.id), "email": user.email, "quotas": {
        "libraries": libraries, "max_libraries": s.max_libraries, "papers": count,
        "max_papers": s.max_papers, "storage_bytes": size, "max_storage_bytes": s.max_storage_bytes}}


@router.get("/processing-notice")
async def notice(request: Request, user=Depends(current_user)):
    enabled = request.app.state.answer_provider is not None
    return {"version": PROVIDER_NOTICE_VERSION, "external_inference_enabled": enabled,
        "accepted": user.notice_version == PROVIDER_NOTICE_VERSION,
        "provider": "Google Gemini", "generator_model": GENERATOR_MODEL,
        "embedding_model": EMBEDDING_MODEL,
        "text": "When you explicitly build a semantic index, extracted passages from that paper are sent to Google's Gemini API for embeddings. Once an index is ready, your question is also sent for an embedding when you ask that paper, then your question and up to eight selected PDF excerpts are sent for an answer. The original PDF and your account identifier are not sent. Under Google's unpaid Gemini API terms, submitted content and responses may be used to improve products and may be reviewed by humans. Under paid API terms, Google says prompts and responses are not used to improve its products. Check your API project's tier before submitting sensitive papers. Generation requests disable project logging with store=false."}


@router.post("/processing-notice/accept")
async def accept_notice(data: NoticeAcceptance, user=Depends(current_user),
                        session=Depends(get_session)):
    if data.version != PROVIDER_NOTICE_VERSION:
        raise Problem(409, "NOTICE_CHANGED", "Review the current processing notice.")
    await lock_account(session, user)
    user.notice_version = PROVIDER_NOTICE_VERSION
    user.notice_accepted_at = now()
    await session.commit()
    return {"accepted": True, "version": PROVIDER_NOTICE_VERSION}


@router.post("/libraries", status_code=201)
async def create_library(data: LibraryInput, request: Request, user=Depends(current_user), session=Depends(get_session)):
    await lock_account(session, user)
    count = await session.scalar(select(func.count(Library.id)).where(Library.owner_id == user.id, Library.deleted_at.is_(None)))
    if count >= request.app.state.settings.max_libraries:
        raise Problem(429, "QUOTA_EXCEEDED", "The library limit has been reached.")
    row = Library(owner_id=user.id, name=data.name)
    session.add(row)
    await session.commit()
    return library_json(row)


@router.get("/libraries")
async def libraries(cursor: str | None = None, limit: int = Query(20, ge=1, le=100), user=Depends(current_user), session=Depends(get_session)):
    query = select(Library).where(Library.owner_id == user.id, Library.deleted_at.is_(None))
    if cursor:
        query = query.where(Library.id > cursor_id(cursor))
    rows = list(await session.scalars(query.order_by(Library.id).limit(limit + 1)))
    return page_response(rows, limit, library_json)


@router.patch("/libraries/{library_id}")
async def rename_library(library_id: uuid.UUID, data: LibraryInput, user=Depends(current_user), session=Depends(get_session)):
    await lock_account(session, user)
    row = await owned_library(session, user, library_id)
    row.name = data.name
    await session.commit()
    return library_json(row)


@router.post("/libraries/{library_id}/papers")
async def upload(library_id: uuid.UUID, request: Request, file: UploadFile,
                 idempotency_key: str = Header(min_length=1, max_length=128),
                 user=Depends(current_user), session=Depends(get_session)):
    await owned_library(session, user, library_id)
    settings = request.app.state.settings
    try:
        content = await file.read(settings.max_file_bytes + 1)
    finally:
        await file.close()
    if len(content) > settings.max_file_bytes:
        raise Problem(413, "FILE_TOO_LARGE", "Each PDF must be at most 25 MB.")
    filename = PurePosixPath((file.filename or "paper.pdf").replace("\\", "/")).name
    filename = "".join(c for c in filename if c.isprintable())[:255] or "paper.pdf"
    content_hash = hashlib.sha256(content).hexdigest()
    request_hash = hashlib.sha256((content_hash + "\0" + filename + "\0" + (file.content_type or "")).encode()).hexdigest()
    # Validation is bounded and happens before storing or calling any provider.
    pages = await validate_pdf(content, filename, file.content_type, settings)
    await lock_account(session, user)
    await owned_library(session, user, library_id)  # May have been deleted during parsing.
    route = f"libraries/{library_id}/papers"
    identity = {"owner_id": user.id, "route": route, "key": idempotency_key}
    existing = await session.get(IdempotencyRecord, identity)
    if existing and existing.created_at.replace(tzinfo=UTC) < now() - timedelta(hours=24):
        await session.delete(existing)
        await session.flush()
        existing = None
    if existing:
        if existing.request_hash != request_hash:
            raise Problem(409, "IDEMPOTENCY_CONFLICT", "This retry key was used for different input.")
        await owned_paper(session, user, uuid.UUID(existing.response["paper_id"]))
        return JSONResponse(existing.response, status_code=existing.status_code)
    duplicate = await session.scalar(select(Paper).where(Paper.library_id == library_id,
        Paper.content_hash == content_hash, Paper.deleted_at.is_(None)))
    if duplicate:
        job = await session.scalar(select(Job).where(Job.paper_id == duplicate.id, Job.kind == "ingest"))
        result = {"paper_id": str(duplicate.id), "job_id": str(job.id), "status": duplicate.state, "duplicate": True}
        session.add(IdempotencyRecord(**identity, request_hash=request_hash, response=result, status_code=200))
        await session.commit()
        return JSONResponse(result)
    count, used = (await session.execute(select(func.count(Paper.id), func.coalesce(func.sum(Paper.size_bytes), 0)).where(Paper.owner_id == user.id, Paper.deleted_at.is_(None)))).one()
    if count >= settings.max_papers or used + len(content) > settings.max_storage_bytes:
        raise Problem(429, "QUOTA_EXCEEDED", "Your paper or storage quota has been reached.")
    paper_id, job_id = uuid.uuid4(), uuid.uuid4()
    key = paper_id.hex
    storage = request.app.state.storage
    await asyncio.to_thread(storage.put, key, content)
    try:
        session.add(Paper(id=paper_id, library_id=library_id, owner_id=user.id, filename=filename,
            content_hash=content_hash, object_key=key, size_bytes=len(content), page_count=pages,
            title=filename.removesuffix(".pdf"), state="uploaded"))
        await session.flush()
        session.add(Job(id=job_id, owner_id=user.id, paper_id=paper_id))
        result = {"paper_id": str(paper_id), "job_id": str(job_id), "status": "uploaded", "duplicate": False}
        session.add(IdempotencyRecord(**identity, request_hash=request_hash, response=result, status_code=202))
        await session.commit()
    except Exception:
        await session.rollback()
        await asyncio.to_thread(storage.delete, key)
        raise
    return JSONResponse(result, status_code=202)


@router.get("/libraries/{library_id}/papers")
async def papers(library_id: uuid.UUID, cursor: str | None = None,
                 limit: int = Query(20, ge=1, le=100), query: str = Query("", max_length=200),
                 status: str | None = None, user=Depends(current_user), session=Depends(get_session)):
    await owned_library(session, user, library_id)
    statement = select(Paper).where(Paper.library_id == library_id, Paper.owner_id == user.id, Paper.deleted_at.is_(None))
    if cursor:
        statement = statement.where(Paper.id > cursor_id(cursor))
    if query:
        statement = statement.where(Paper.title.icontains(query, autoescape=True))
    if status:
        statement = statement.where(Paper.state == status)
    rows = list(await session.scalars(statement.order_by(Paper.id).limit(limit + 1)))
    return page_response(rows, limit, paper_json)


@router.get("/papers/{paper_id}")
async def paper_detail(paper_id: uuid.UUID, user=Depends(current_user), session=Depends(get_session)):
    paper = await owned_paper(session, user, paper_id)
    job = await session.scalar(select(Job).where(Job.paper_id == paper.id)
                               .order_by(Job.updated_at.desc()).limit(1))
    return {**paper_json(paper), "latest_job_id": str(job.id) if job else None,
            "job_error": job.error_code if job else None}


@router.patch("/papers/{paper_id}")
async def metadata(paper_id: uuid.UUID, data: MetadataInput, user=Depends(current_user), session=Depends(get_session)):
    await lock_account(session, user)
    row = await owned_paper(session, user, paper_id)
    for key, value in data.model_dump(exclude_unset=True).items():
        if value is None and key in {"title", "authors"}:
            raise Problem(422, "VALIDATION_ERROR", f"{key} cannot be null.")
        setattr(row, key, value)
    await session.commit()
    return paper_json(row)


@router.get("/papers/{paper_id}/file")
async def paper_file(paper_id: uuid.UUID, request: Request, user=Depends(current_user), session=Depends(get_session)):
    row = await owned_paper(session, user, paper_id)
    path = request.app.state.storage.path(row.object_key)
    if not path.exists():
        raise Problem(503, "STORAGE_UNAVAILABLE", "This file is temporarily unavailable.", True)
    return FileResponse(path, media_type="application/pdf", filename=row.filename,
                        content_disposition_type="inline", headers={"Cache-Control": "private, no-store"})


@router.get("/papers/{paper_id}/pages/{physical_page}")
async def page_text(paper_id: uuid.UUID, physical_page: int, user=Depends(current_user), session=Depends(get_session)):
    paper = await owned_paper(session, user, paper_id)
    if paper.state != "ready" or not paper.active_generation_id:
        raise Problem(409, "PAPER_NOT_READY", "This paper is not searchable yet.")
    page = await session.scalar(select(Page).where(Page.generation_id == paper.active_generation_id,
        Page.physical_page == physical_page))
    if not page:
        raise Problem(404, "NOT_FOUND", "Page not found.")
    return {"paper_id": str(paper.id), "generation_id": str(page.generation_id),
        "physical_page": page.physical_page, "printed_page_label": page.printed_label,
        "text": page.text, "text_hash": page.text_hash, "low_quality": page.low_quality}


@router.get("/papers/{paper_id}/passages")
async def search_passages(paper_id: uuid.UUID, query: str = Query(min_length=1, max_length=200),
                          user=Depends(current_user), session=Depends(get_session)):
    paper = await owned_paper(session, user, paper_id)
    if paper.state != "ready" or not paper.active_generation_id:
        raise Problem(409, "PAPER_NOT_READY", "This paper is not searchable yet.")
    if not terms(query):
        raise Problem(422, "QUERY_INVALID", "Enter a search term.")
    chunks = list(await session.scalars(select(Chunk).where(
        Chunk.generation_id == paper.active_generation_id)))
    ranked = rank_chunks(chunks, query)
    return {"paper_id": str(paper.id), "generation_id": str(paper.active_generation_id),
        "mode": "keyword_only", "items": [{"chunk_id": str(c.id), "physical_page": c.physical_page,
            "start_offset": c.start_offset, "end_offset": c.end_offset,
            "excerpt": c.text, "source_hash": c.content_hash} for c in ranked]}


@router.get("/libraries/{library_id}/passages")
async def search_library_passages(library_id: uuid.UUID,
                                  query: str = Query(min_length=1, max_length=200),
                                  limit: int = Query(20, ge=1, le=20),
                                  user=Depends(current_user), session=Depends(get_session)):
    await owned_library(session, user, library_id)
    if not terms(query):
        raise Problem(422, "QUERY_INVALID", "Enter a search term.")
    rows = (await session.execute(select(Chunk, Paper).join(
        Paper, Chunk.generation_id == Paper.active_generation_id).join(
        Library, Paper.library_id == Library.id).where(
        Paper.library_id == library_id, Paper.owner_id == user.id,
        Paper.deleted_at.is_(None), Paper.state == "ready",
        Library.owner_id == user.id, Library.deleted_at.is_(None)).order_by(
        Paper.id, Chunk.physical_page, Chunk.start_offset, Chunk.id))).all()
    papers_by_chunk = {chunk.id: paper for chunk, paper in rows}
    ranked = rank_chunks([chunk for chunk, _ in rows], query, limit=limit)
    return {"library_id": str(library_id), "mode": "keyword_only", "items": [
        {"paper_id": str(papers_by_chunk[c.id].id),
         "paper_title": papers_by_chunk[c.id].title,
         "generation_id": str(c.generation_id), "chunk_id": str(c.id),
         "physical_page": c.physical_page, "start_offset": c.start_offset,
         "end_offset": c.end_offset, "excerpt": c.text,
         "source_hash": c.content_hash} for c in ranked]}


@router.get("/papers/{paper_id}/semantic-index")
async def semantic_index_status(paper_id: uuid.UUID, request: Request,
                                user=Depends(current_user), session=Depends(get_session)):
    paper = await owned_paper(session, user, paper_id)
    provider = request.app.state.embedding_provider
    index = await session.scalar(select(EmbeddingIndex).where(
        EmbeddingIndex.generation_id == paper.active_generation_id,
        EmbeddingIndex.model_id == (provider.model if provider else EMBEDDING_MODEL),
        EmbeddingIndex.dimensions == (provider.dimensions if provider else EMBEDDING_DIMENSIONS))) if paper.active_generation_id else None
    job = await session.get(Job, index.job_id) if index else None
    return {"state": index.state if index else "not_built",
            "job_id": str(index.job_id) if index else None,
            "error": job.error_code if job else None,
            "model": index.model_id if index else (provider.model if provider else EMBEDDING_MODEL),
            "dimensions": index.dimensions if index else (provider.dimensions if provider else EMBEDDING_DIMENSIONS)}


@router.post("/papers/{paper_id}/semantic-index", status_code=202)
async def build_semantic_index(paper_id: uuid.UUID, request: Request,
                               user=Depends(current_user), session=Depends(get_session)):
    provider = request.app.state.embedding_provider
    if provider is None:
        raise Problem(503, "INFERENCE_NOT_CONFIGURED", "Semantic indexing needs an API key.")
    if user.notice_version != PROVIDER_NOTICE_VERSION:
        raise Problem(409, "NOTICE_REQUIRED", "Review and accept the external processing notice.")
    await lock_account(session, user)
    paper = await owned_paper(session, user, paper_id)
    if paper.state != "ready" or not paper.active_generation_id:
        raise Problem(409, "PAPER_NOT_READY", "This paper is not searchable yet.")
    index = await session.scalar(select(EmbeddingIndex).where(
        EmbeddingIndex.generation_id == paper.active_generation_id,
        EmbeddingIndex.model_id == provider.model,
        EmbeddingIndex.dimensions == provider.dimensions))
    if index is None:
        job = Job(owner_id=user.id, paper_id=paper.id, kind="embed", state="queued",
                  stage="embedding")
        session.add(job)
        await session.flush()
        index = EmbeddingIndex(paper_id=paper.id, generation_id=paper.active_generation_id,
            job_id=job.id, model_id=provider.model, dimensions=provider.dimensions,
            state="building")
        session.add(index)
    elif index.state == "failed":
        job = await session.get(Job, index.job_id)
        await session.execute(delete(EmbeddingVector).where(EmbeddingVector.index_id == index.id))
        job.state = "queued"
        job.stage = "embedding"
        job.progress = 0
        job.error_code = None
        job.lease_expires_at = None
        job.updated_at = now()
        index.state = "building"
    await session.commit()
    return {"state": index.state, "job_id": str(index.job_id), "error": None,
            "model": index.model_id,
            "dimensions": index.dimensions}


@router.post("/papers/{paper_id}/answers")
async def answer_question(paper_id: uuid.UUID, data: QuestionInput, request: Request,
                          user=Depends(current_user), session=Depends(get_session)):
    provider = request.app.state.answer_provider
    if provider is None:
        raise Problem(503, "INFERENCE_NOT_CONFIGURED", "Question answering needs an API key.")
    if user.notice_version != PROVIDER_NOTICE_VERSION:
        raise Problem(409, "NOTICE_REQUIRED", "Review and accept the external processing notice.")
    paper = await owned_paper(session, user, paper_id)
    if paper.state != "ready" or not paper.active_generation_id:
        raise Problem(409, "PAPER_NOT_READY", "This paper is not searchable yet.")
    generation_id = paper.active_generation_id
    if not terms(data.question):
        raise Problem(422, "QUERY_INVALID", "Ask a question with specific search terms.")
    rows = (await session.execute(select(Chunk, Page).join(Page, Chunk.page_id == Page.id).where(
        Chunk.generation_id == generation_id))).all()
    chunks = [chunk for chunk, _ in rows]
    retrieval_mode = "keyword_only"
    embedding_provider = request.app.state.embedding_provider
    index = await session.scalar(select(EmbeddingIndex).where(
        EmbeddingIndex.generation_id == generation_id,
        EmbeddingIndex.model_id == embedding_provider.model,
        EmbeddingIndex.dimensions == embedding_provider.dimensions,
        EmbeddingIndex.state == "ready")) if embedding_provider is not None else None
    if index:
        try:
            query_vector = (await embedding_provider.embed(
                [data.question], task_type="RETRIEVAL_QUERY"))[0]
            vector_rows = (await session.execute(select(EmbeddingVector).where(
                EmbeddingVector.index_id == index.id))).scalars().all()
            vectors = {row.chunk_id: unpack_vector(row.vector, index.dimensions)
                       for row in vector_rows}
            ranked = rank_hybrid(chunks, data.question, vectors, query_vector, limit=40)
            retrieval_mode = "hybrid"
        except ProviderLimitError as exc:
            raise Problem(503, "PROVIDER_LIMIT_REACHED", str(exc)) from exc
        except ProviderError as exc:
            raise Problem(503, "PROVIDER_UNAVAILABLE", str(exc), True) from exc
    else:
        ranked = rank_chunks(chunks, data.question, limit=40)
    pages_by_chunk = {chunk.id: page for chunk, page in rows}
    evidence = []
    total_chars = 0
    for chunk in ranked:
        if len(evidence) == 8:
            break
        if len(chunk.text) > 4000 or total_chars + len(chunk.text) > 24000:
            continue
        total_chars += len(chunk.text)
        page = pages_by_chunk[chunk.id]
        evidence.append(Evidence(str(chunk.id), str(paper.id), str(generation_id),
            page.physical_page, page.printed_label, chunk.start_offset, chunk.end_offset,
            chunk.text, chunk.content_hash, page.text, page.text_hash))
    if not evidence:
        return {"status": "abstained", "message": "No matching text was found in this paper.",
                "claims": [], "retrieval_mode": retrieval_mode, "model": None}
    try:
        generated = await provider.answer(data.question, evidence)
    except ProviderLimitError as exc:
        raise Problem(503, "PROVIDER_LIMIT_REACHED", str(exc)) from exc
    except ProviderError as exc:
        raise Problem(503, "PROVIDER_UNAVAILABLE", str(exc), True) from exc
    try:
        result = resolve_answer(generated, evidence, str(paper.id), str(generation_id))
    except GroundingError as exc:
        raise Problem(502, "CITATION_VALIDATION_FAILED", "The model returned an invalid citation.", True) from exc
    # Serialize with deletion after the external call. The record and generation
    # recheck commit together, so a deleted or reindexed source cannot be cited.
    async with request.app.state.sessions() as fresh:
        await lock_account(fresh, user)
        current = await owned_paper(fresh, user, paper_id)
        if current.state != "ready" or current.active_generation_id != generation_id:
            raise Problem(409, "SOURCE_CHANGED", "The paper changed while answering. Try again.")
        record = AnswerRecord(owner_id=user.id, paper_id=paper_id,
            generation_id=generation_id, question=data.question, result=result,
            retrieval_mode=retrieval_mode, model_id=provider.model)
        fresh.add(record)
        await fresh.commit()
    return {"answer_id": str(record.id), **result, "retrieval_mode": retrieval_mode,
            "model": provider.model}


def answer_json(row: AnswerRecord, active_generation_id: uuid.UUID):
    return {"answer_id": str(row.id), "paper_id": str(row.paper_id),
            "question": row.question, "created_at": row.created_at.isoformat(),
            "stale": row.generation_id != active_generation_id,
            "retrieval_mode": row.retrieval_mode, "model": row.model_id,
            **row.result}


@router.get("/papers/{paper_id}/answers")
async def answer_history(paper_id: uuid.UUID, offset: int = Query(0, ge=0),
                         limit: int = Query(20, ge=1, le=100),
                         user=Depends(current_user), session=Depends(get_session)):
    paper = await owned_paper(session, user, paper_id)
    rows = list(await session.scalars(select(AnswerRecord).where(
        AnswerRecord.paper_id == paper_id, AnswerRecord.owner_id == user.id)
        .order_by(AnswerRecord.created_at.desc(), AnswerRecord.id.desc())
        .offset(offset).limit(limit + 1)))
    return {"items": [answer_json(row, paper.active_generation_id) for row in rows[:limit]],
            "next_offset": offset + limit if len(rows) > limit else None}


@router.post("/answers/{answer_id}/feedback")
async def submit_feedback(answer_id: uuid.UUID, data: FeedbackInput,
                          user=Depends(current_user), session=Depends(get_session)):
    if data.verdict == "helpful" and data.issue is not None:
        raise Problem(422, "FEEDBACK_INVALID", "A helpful answer cannot have an issue category.")
    await lock_account(session, user)
    record = await session.scalar(select(AnswerRecord).where(
        AnswerRecord.id == answer_id, AnswerRecord.owner_id == user.id))
    if not record:
        raise Problem(404, "NOT_FOUND", "Resource not found.")
    await owned_paper(session, user, record.paper_id)
    existing = await session.scalar(select(AnswerFeedback).where(
        AnswerFeedback.answer_id == answer_id, AnswerFeedback.owner_id == user.id))
    if existing is None:
        existing = AnswerFeedback(answer_id=answer_id, owner_id=user.id)
        session.add(existing)
    existing.verdict, existing.issue, existing.comment = data.verdict, data.issue, data.comment
    existing.created_at = now()
    await session.commit()
    return {"answer_id": str(answer_id), "verdict": existing.verdict,
            "issue": existing.issue, "comment": existing.comment}


@router.get("/answers/{answer_id}/export")
async def export_answer(answer_id: uuid.UUID, user=Depends(current_user),
                        session=Depends(get_session)):
    record = await session.scalar(select(AnswerRecord).where(
        AnswerRecord.id == answer_id, AnswerRecord.owner_id == user.id))
    if not record:
        raise Problem(404, "NOT_FOUND", "Resource not found.")
    paper = await owned_paper(session, user, record.paper_id)
    if paper.active_generation_id != record.generation_id:
        raise Problem(409, "SOURCE_CHANGED", "The saved answer uses an older extraction.")
    if record.result.get("status") != "answered":
        raise Problem(409, "EXPORT_NOT_AVAILABLE", "Only completed answers can be exported.")
    return Response(answer_markdown(record, paper), media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="answer-{answer_id}.md"',
                 "Cache-Control": "private, no-store"})


@router.get("/jobs/{job_id}")
async def job_detail(job_id: uuid.UUID, user=Depends(current_user), session=Depends(get_session)):
    job = await session.scalar(select(Job).where(Job.id == job_id, Job.owner_id == user.id))
    if not job:
        raise Problem(404, "NOT_FOUND", "Resource not found.")
    await owned_paper(session, user, job.paper_id)
    return {"job_id": str(job.id), "state": job.state, "stage": job.stage,
            "progress": job.progress, "error": job.error_code, "updated_at": job.updated_at.isoformat()}


async def purge_deleted(app):
    """Retryable cleanup of committed tombstones; also callable from CLI after a restart."""
    async with app.state.sessions() as session:
        owner_ids = list(await session.scalars(select(Deletion.owner_id)
            .where(Deletion.status == "pending").distinct()))
        for owner_id in owner_ids:
            user = await session.get(User, owner_id)
            if not user:
                continue
            # Use the same per-account mutex as uploads; deleted accounts are inactive.
            await session.execute(update(User).where(User.id == user.id).values(quota_version=User.quota_version + 1))
            papers = list(await session.scalars(select(Paper).where(Paper.owner_id == user.id, Paper.deleted_at.is_not(None))))
            for paper in papers:
                await asyncio.to_thread(app.state.storage.delete, paper.object_key)
                answer_ids = list(await session.scalars(select(AnswerRecord.id).where(
                    AnswerRecord.paper_id == paper.id)))
                if answer_ids:
                    await session.execute(delete(AnswerFeedback).where(
                        AnswerFeedback.answer_id.in_(answer_ids)))
                    await session.execute(delete(AnswerRecord).where(
                        AnswerRecord.id.in_(answer_ids)))
                generation_ids = list(await session.scalars(select(Generation.id).where(Generation.paper_id == paper.id)))
                if generation_ids:
                    index_ids = list(await session.scalars(select(EmbeddingIndex.id).where(
                        EmbeddingIndex.generation_id.in_(generation_ids))))
                    if index_ids:
                        await session.execute(delete(EmbeddingVector).where(
                            EmbeddingVector.index_id.in_(index_ids)))
                        await session.execute(delete(EmbeddingIndex).where(
                            EmbeddingIndex.id.in_(index_ids)))
                    await session.execute(delete(Chunk).where(Chunk.generation_id.in_(generation_ids)))
                    await session.execute(delete(Page).where(Page.generation_id.in_(generation_ids)))
                    await session.execute(delete(Generation).where(Generation.id.in_(generation_ids)))
                await session.execute(delete(Job).where(Job.paper_id == paper.id))
                await session.delete(paper)
            await session.flush()
            await session.execute(delete(Library).where(Library.owner_id == user.id, Library.deleted_at.is_not(None)))
            if not user.is_active:
                await session.execute(delete(IdempotencyRecord).where(IdempotencyRecord.owner_id == user.id))
                await session.execute(delete(Mail).where(Mail.recipient == user.email))
                user.email = f"deleted-{user.id}@invalid.local"
                user.hashed_password = "!deleted"
                user.notice_version = None
                user.notice_accepted_at = None
            await session.execute(update(Deletion).where(Deletion.owner_id == user.id, Deletion.status == "pending")
                                  .values(status="completed", completed_at=now()))
            await session.commit()
        await session.execute(delete(IdempotencyRecord).where(
            IdempotencyRecord.created_at < now() - timedelta(hours=24)))
        await session.execute(delete(Mail).where(Mail.created_at < now() - timedelta(minutes=30)))
        await session.commit()


async def schedule_deletion(session, user, resource_id, paper_ids):
    instant = now()
    await session.execute(update(Paper).where(Paper.id.in_(paper_ids)).values(deleted_at=instant, state="deleting"))
    await session.execute(update(Job).where(Job.paper_id.in_(paper_ids)).values(state="cancelled", updated_at=instant))
    record = Deletion(owner_id=user.id, resource_id=resource_id)
    session.add(record)
    await session.commit()
    return {"deletion_id": str(record.id), "status": "pending"}


@router.delete("/papers/{paper_id}", status_code=202)
async def remove_paper(paper_id: uuid.UUID, request: Request, tasks: BackgroundTasks,
                       user=Depends(current_user), session=Depends(get_session)):
    await lock_account(session, user)
    await owned_paper(session, user, paper_id)
    result = await schedule_deletion(session, user, paper_id, [paper_id])
    tasks.add_task(purge_deleted, request.app)
    return result


@router.post("/papers/{paper_id}/acknowledge", status_code=202)
async def acknowledge_extraction(paper_id: uuid.UUID, data: Acknowledgment,
        user=Depends(current_user), session=Depends(get_session)):
    await lock_account(session, user)
    paper = await owned_paper(session, user, paper_id)
    if paper.state != "needs_review" or paper.warning_version != data.warning_version:
        raise Problem(409, "WARNING_STATE_INVALID", "This extraction warning is no longer current.")
    job = await session.scalar(select(Job).where(Job.paper_id == paper.id, Job.state == "paused"))
    if not job:
        raise Problem(409, "WARNING_STATE_INVALID", "The paper has no paused processing job.")
    paper.acknowledged_warning_version = data.warning_version
    paper.state = "indexing"
    job.state = "queued"
    job.stage = "indexing"
    job.updated_at = now()
    await session.commit()
    return {"job_id": str(job.id), "status": "queued"}


@router.post("/papers/{paper_id}/retry", status_code=202)
async def retry_ingestion(paper_id: uuid.UUID, data: RetryInput, user=Depends(current_user), session=Depends(get_session)):
    await lock_account(session, user)
    paper = await owned_paper(session, user, paper_id)
    previous = await session.scalar(select(Job).where(Job.id == data.failed_job_id,
        Job.paper_id == paper.id, Job.state == "failed"))
    if not previous or paper.state != "failed":
        raise Problem(409, "RETRY_STATE_INVALID", "Only a failed processing job can be retried.")
    paper.state = "uploaded"
    job = Job(owner_id=user.id, paper_id=paper.id, kind="ingest", state="queued", stage="uploaded")
    session.add(job)
    await session.commit()
    return {"job_id": str(job.id), "status": "queued"}


@router.delete("/libraries/{library_id}", status_code=202)
async def remove_library(library_id: uuid.UUID, data: Confirmation, request: Request, tasks: BackgroundTasks,
                         user=Depends(current_user), session=Depends(get_session)):
    await lock_account(session, user)
    row = await owned_library(session, user, library_id)
    if not data.confirm:
        raise Problem(422, "CONFIRMATION_REQUIRED", "Confirm deletion to continue.")
    row.deleted_at = now()
    ids = list(await session.scalars(select(Paper.id).where(Paper.library_id == library_id)))
    result = await schedule_deletion(session, user, library_id, ids)
    tasks.add_task(purge_deleted, request.app)
    return result


@router.delete("/account", status_code=202)
async def remove_account(data: AccountDeletion, request: Request, tasks: BackgroundTasks,
                         response: Response, user=Depends(current_user), session=Depends(get_session)):
    from fastapi_users.password import PasswordHelper
    if not data.confirm or not PasswordHelper().verify_and_update(data.password, user.hashed_password)[0]:
        raise Problem(400, "CONFIRMATION_REQUIRED", "Confirm with your current password.")
    await lock_account(session, user)
    user.is_active = False
    await session.execute(delete(AccessToken).where(AccessToken.user_id == user.id))
    await session.execute(update(Library).where(Library.owner_id == user.id).values(deleted_at=now()))
    ids = list(await session.scalars(select(Paper.id).where(Paper.owner_id == user.id)))
    result = await schedule_deletion(session, user, user.id, ids)
    response.delete_cookie("rpa_session")
    tasks.add_task(purge_deleted, request.app)
    return result


@router.get("/deletions/{deletion_id}")
async def deletion_status(deletion_id: uuid.UUID, user=Depends(current_user), session=Depends(get_session)):
    record = await session.scalar(select(Deletion).where(Deletion.id == deletion_id, Deletion.owner_id == user.id))
    if not record:
        raise Problem(404, "NOT_FOUND", "Resource not found.")
    return {"deletion_id": str(record.id), "status": record.status}
