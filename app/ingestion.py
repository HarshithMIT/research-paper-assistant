import asyncio
import hashlib
import json
import re
import subprocess
import sys
from datetime import timedelta

from sqlalchemy import and_, delete, func, or_, select, update

from .gemini_provider import ProviderError, ProviderLimitError
from .models import Chunk, EmbeddingIndex, EmbeddingVector, Generation, Job, Page, Paper, User, now
from .privacy import PROVIDER_NOTICE_VERSION
from .vector_index import pack_vector

PARSER_VERSION = "pypdf-extract-v1"
CHUNKER_VERSION = "page-words-v1"
TOKENIZER_VERSION = "whitespace-v1"
EMBEDDING_MODEL_ID = "none-keyword-only"


def sha(value: bytes | str) -> str:
    return hashlib.sha256(value.encode("utf-8") if isinstance(value, str) else value).hexdigest()


def extract(content: bytes, timeout: int) -> dict:
    try:
        result = subprocess.run([sys.executable, "-m", "app.pdf_extract"], input=content,
                                capture_output=True, timeout=timeout, check=True,
                                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0)
        return json.loads(result.stdout)
    except subprocess.TimeoutExpired:
        return {"error": "PDF_TIMEOUT"}
    except (subprocess.CalledProcessError, ValueError):
        return {"error": "PDF_INVALID"}


def page_chunks(text: str, max_words: int = 500, overlap: int = 80):
    words = list(re.finditer(r"\S+", text, flags=re.UNICODE))
    if not words:
        return
    start_word = 0
    while start_word < len(words):
        end_word = min(len(words), start_word + max_words)
        start_offset = words[start_word].start()
        end_offset = words[end_word - 1].end()
        yield start_offset, end_offset, end_word - start_word, text[start_offset:end_offset]
        if end_word == len(words):
            break
        start_word = end_word - min(overlap, end_word - start_word - 1)


def quality(pages: list[dict]):
    low = [i + 1 for i, page in enumerate(pages) if len("".join(page["text"].split())) < 30]
    if all(not page["text"].strip() for page in pages):
        return "OCR_REQUIRED", low, None
    version = sha("low:" + ",".join(map(str, low)))[:16] if low else None
    return None, low, version


async def claim_job(app):
    async with app.state.sessions() as session:
        expired = and_(Job.state == "processing", Job.lease_expires_at < now())
        ids = list((await session.execute(select(Job.id, Job.kind).where(
            or_(Job.state == "queued", expired)).order_by(Job.updated_at).limit(10))).all())
        for job_id, kind in ids:
            result = await session.execute(update(Job).where(Job.id == job_id,
                or_(Job.state == "queued", expired)).values(state="processing",
                stage="embedding" if kind == "embed" else "parsing",
                attempt=Job.attempt + 1, lease_expires_at=now() + timedelta(minutes=3),
                updated_at=now()))
            if result.rowcount == 1:
                await session.commit()
                return job_id
            await session.rollback()
    return None


async def fail_job(app, job_id, code):
    async with app.state.sessions() as session:
        job = await session.get(Job, job_id)
        if not job:
            return
        paper = await session.get(Paper, job.paper_id)
        if paper and paper.deleted_at is None:
            if job.kind == "ingest":
                paper.state = "failed"
            elif job.kind == "embed":
                index = await session.scalar(select(EmbeddingIndex).where(
                    EmbeddingIndex.job_id == job_id))
                if index:
                    index.state = "failed"
            job.state = "failed"
            job.error_code = code
            job.lease_expires_at = None
            job.updated_at = now()
            await session.commit()


async def process_job(app, job_id):
    async with app.state.sessions() as session:
        job = await session.get(Job, job_id)
        if not job or job.state != "processing":
            return
        paper = await session.get(Paper, job.paper_id)
        if not paper or paper.deleted_at is not None:
            return
        generation = await session.scalar(select(Generation).where(Generation.job_id == job_id))
        if generation and generation.state == "needs_review":
            if paper.acknowledged_warning_version != paper.warning_version:
                job.state = "paused"
                job.stage = "needs_review"
                await session.commit()
                return
            pages = list(await session.scalars(select(Page).where(Page.generation_id == generation.id)
                                               .order_by(Page.physical_page)))
        elif generation:
            # Redelivery is safe; a committed generation may be resumed at indexing.
            pages = list(await session.scalars(select(Page).where(Page.generation_id == generation.id)
                                               .order_by(Page.physical_page)))
        else:
            paper.state = "parsing"
            await session.commit()
            content = await asyncio.to_thread(app.state.storage.path(paper.object_key).read_bytes)
            parsed = await asyncio.to_thread(extract, content, app.state.settings.parser_timeout)
            if parsed.get("error"):
                await fail_job(app, job_id, parsed["error"])
                return
            if len(parsed["pages"]) != paper.page_count:
                await fail_job(app, job_id, "PDF_CHANGED")
                return
            problem, low_pages, version = quality(parsed["pages"])
            if problem:
                await fail_job(app, job_id, problem)
                return
            generation = Generation(paper_id=paper.id, job_id=job_id, state="parsing",
                parser_version=PARSER_VERSION, chunker_version=CHUNKER_VERSION,
                tokenizer_version=TOKENIZER_VERSION, embedding_model_id=EMBEDDING_MODEL_ID,
                manifest_hash=sha(json.dumps({"content_hash": paper.content_hash,
                    "parser": PARSER_VERSION, "chunker": CHUNKER_VERSION,
                    "tokenizer": TOKENIZER_VERSION, "embedding": EMBEDDING_MODEL_ID}, sort_keys=True)))
            session.add(generation)
            await session.flush()
            pages = []
            for index, source in enumerate(parsed["pages"], 1):
                page = Page(generation_id=generation.id, physical_page=index,
                            printed_label=source["printed_label"], text=source["text"],
                            text_hash=sha(source["text"]), low_quality=index in low_pages)
                pages.append(page)
                session.add(page)
            paper.extraction_warnings = [{"code": "LOW_TEXT_PAGE", "physical_page": x} for x in low_pages]
            paper.warning_version = version
            if len(low_pages) / len(pages) > .20 and paper.acknowledged_warning_version != version:
                generation.state = "needs_review"
                paper.state = "needs_review"
                job.state = "paused"
                job.stage = "needs_review"
                job.lease_expires_at = None
                job.updated_at = now()
                await session.commit()
                return
            await session.commit()
        # Chunk insertion, index readiness and generation switch are one transaction.
        # Reprocessing an incomplete job clears only this generation's chunks.
        job = await session.get(Job, job_id)
        paper = await session.get(Paper, job.paper_id)
        if paper.deleted_at is not None or job.state != "processing":
            return
        paper.state = "indexing"
        job.stage = "indexing"
        job.updated_at = now()
        await session.execute(delete(Chunk).where(Chunk.generation_id == generation.id))
        for page in pages:
            for start, end, count, body in page_chunks(page.text):
                session.add(Chunk(generation_id=generation.id, page_id=page.id,
                    physical_page=page.physical_page, text=body, start_offset=start,
                    end_offset=end, token_count=count, content_hash=sha(body),
                    embedding_model_id=EMBEDDING_MODEL_ID))
        await session.flush()
        switched = await session.execute(update(Paper).where(Paper.id == paper.id,
            Paper.deleted_at.is_(None)).values(active_generation_id=generation.id, state="ready"))
        if switched.rowcount != 1:
            await session.rollback()
            return
        generation.state = "ready"
        job.state = "completed"
        job.stage = "ready"
        job.progress = 100
        job.error_code = None
        job.lease_expires_at = None
        job.updated_at = now()
        await session.commit()


async def process_embedding_job(app, job_id):
    provider = app.state.embedding_provider
    if provider is None:
        await fail_job(app, job_id, "INFERENCE_NOT_CONFIGURED")
        return
    async with app.state.sessions() as session:
        job = await session.get(Job, job_id)
        if not job or job.kind != "embed" or job.state != "processing":
            return
        paper = await session.get(Paper, job.paper_id)
        user = await session.get(User, job.owner_id)
        index = await session.scalar(select(EmbeddingIndex).where(EmbeddingIndex.job_id == job_id))
        if (not paper or paper.deleted_at is not None or not user or not user.is_active or
                user.notice_version != PROVIDER_NOTICE_VERSION or not index or
                index.model_id != provider.model or index.dimensions != provider.dimensions or
                paper.active_generation_id != index.generation_id or paper.state != "ready"):
            await fail_job(app, job_id, "INDEX_MODEL_OR_NOTICE_CHANGED")
            return
        chunks = list(await session.scalars(select(Chunk).where(
            Chunk.generation_id == index.generation_id).order_by(
            Chunk.physical_page, Chunk.start_offset)))
        indexed = set(await session.scalars(select(EmbeddingVector.chunk_id).where(
            EmbeddingVector.index_id == index.id)))
        attempt = job.attempt
    if not chunks or any(len(chunk.text.encode("utf-8")) > 6000 for chunk in chunks):
        await fail_job(app, job_id, "EMBEDDING_INPUT_INVALID")
        return
    remaining = [chunk for chunk in chunks if chunk.id not in indexed]
    for start in range(0, len(remaining), 16):
        batch = remaining[start:start + 16]
        # Consent and source are checked immediately before each external call.
        async with app.state.sessions() as session:
            job = await session.get(Job, job_id)
            paper = await session.get(Paper, job.paper_id) if job else None
            user = await session.get(User, job.owner_id) if job else None
            if (not job or job.state != "processing" or job.attempt != attempt or
                    not paper or paper.deleted_at is not None or paper.state != "ready" or
                    index.model_id != provider.model or index.dimensions != provider.dimensions or
                    paper.active_generation_id != index.generation_id or not user or
                    not user.is_active or user.notice_version != PROVIDER_NOTICE_VERSION):
                await fail_job(app, job_id, "INDEX_MODEL_OR_NOTICE_CHANGED")
                return
            job.lease_expires_at = now() + timedelta(minutes=3)
            job.updated_at = now()
            await session.commit()
        vectors = await provider.embed([chunk.text for chunk in batch])
        async with app.state.sessions() as session:
            job = await session.get(Job, job_id)
            paper = await session.get(Paper, job.paper_id) if job else None
            user = await session.get(User, job.owner_id) if job else None
            if (not job or job.state != "processing" or job.attempt != attempt or
                    not paper or paper.deleted_at is not None or
                    paper.active_generation_id != index.generation_id or not user or
                    user.notice_version != PROVIDER_NOTICE_VERSION):
                return
            if len(vectors) != len(batch):
                raise ProviderError("The embedding provider returned incomplete results")
            for chunk, vector in zip(batch, vectors, strict=True):
                session.add(EmbeddingVector(index_id=index.id, chunk_id=chunk.id,
                                            vector=pack_vector(vector, index.dimensions)))
            job.progress = min(99, int(100 * (len(indexed) + start + len(batch)) / len(chunks)))
            job.updated_at = now()
            await session.commit()
    async with app.state.sessions() as session:
        job = await session.get(Job, job_id)
        paper = await session.get(Paper, job.paper_id) if job else None
        index = await session.get(EmbeddingIndex, index.id)
        count = await session.scalar(select(func.count(EmbeddingVector.chunk_id)).where(
            EmbeddingVector.index_id == index.id)) if index else 0
        if (not job or job.state != "processing" or job.attempt != attempt or
                not paper or paper.deleted_at is not None or
                paper.active_generation_id != index.generation_id or count != len(chunks)):
            return
        index.state = "ready"
        index.ready_at = now()
        job.state = "completed"
        job.stage = "ready"
        job.progress = 100
        job.error_code = None
        job.lease_expires_at = None
        job.updated_at = now()
        await session.commit()


async def run_once(app):
    job_id = await claim_job(app)
    if not job_id:
        return False
    kind = None
    try:
        async with app.state.sessions() as session:
            kind = await session.scalar(select(Job.kind).where(Job.id == job_id))
        if kind == "embed":
            await process_embedding_job(app, job_id)
        elif kind == "ingest":
            await process_job(app, job_id)
        else:
            await fail_job(app, job_id, "UNKNOWN_JOB_KIND")
    except Exception as exc:
        code = ("PROVIDER_LIMIT_REACHED" if isinstance(exc, ProviderLimitError)
                else "EMBEDDING_FAILED" if kind == "embed" else "INGESTION_FAILED")
        await fail_job(app, job_id, code)
    return True
