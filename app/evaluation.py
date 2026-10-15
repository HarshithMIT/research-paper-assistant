"""Deterministic retrieval scoring against manually labeled page spans."""

import hashlib
import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select

from .models import Chunk, Page, Paper
from .retrieval import rank_chunks


class GoldSpan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paper_id: uuid.UUID
    physical_page: int = Field(ge=1)
    start_offset: int = Field(ge=0)
    end_offset: int = Field(gt=0)
    quote: str = Field(min_length=1)

    @model_validator(mode="after")
    def valid_range(self):
        if self.end_offset <= self.start_offset:
            raise ValueError("Gold span end must follow start")
        return self


class RetrievalCase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_id: str = Field(min_length=1, max_length=100)
    split: Literal["development", "test"]
    kind: Literal["factual", "synthesis", "comparison", "unanswerable"]
    question: str = Field(min_length=3, max_length=500)
    allowed_paper_ids: list[uuid.UUID] = Field(min_length=1)
    answerable: bool
    gold_spans: list[GoldSpan]
    human_reviewed: bool

    @model_validator(mode="after")
    def valid_gold(self):
        if len(set(self.allowed_paper_ids)) != len(self.allowed_paper_ids):
            raise ValueError("Duplicate allowed paper")
        if self.answerable != bool(self.gold_spans):
            raise ValueError("Answerable cases require gold spans; unanswerable cases have none")
        if any(span.paper_id not in self.allowed_paper_ids for span in self.gold_spans):
            raise ValueError("Gold span is outside the allowed papers")
        return self


def covered_fraction(gold_spans: list[GoldSpan], chunks: list[Chunk]) -> tuple[int, int, float]:
    covered = sum(any(chunk.physical_page == span.physical_page
                      and chunk.start_offset <= span.start_offset
                      and chunk.end_offset >= span.end_offset
                      for chunk in chunks) for span in gold_spans)
    return covered, len(gold_spans), covered / len(gold_spans) if gold_spans else 0.0


async def evaluate_retrieval_case(session, case: RetrievalCase, k: int = 5) -> dict:
    if not case.answerable:
        return {"case_id": case.case_id, "status": "not_scored_unanswerable",
                "recall_at_k": None, "covered": 0, "gold_count": 0}
    if len(case.allowed_paper_ids) != 1:
        return {"case_id": case.case_id, "status": "unsupported_multi_paper",
                "recall_at_k": None, "covered": 0, "gold_count": len(case.gold_spans)}
    paper_id = case.allowed_paper_ids[0]
    paper = await session.get(Paper, paper_id)
    if not paper or paper.deleted_at is not None or paper.state != "ready" or not paper.active_generation_id:
        raise ValueError(f"Case {case.case_id}: allowed paper is unavailable")
    pages = {page.physical_page: page for page in await session.scalars(select(Page).where(
        Page.generation_id == paper.active_generation_id))}
    for span in case.gold_spans:
        page = pages.get(span.physical_page)
        if (page is None or page.text[span.start_offset:span.end_offset] != span.quote
                or hashlib.sha256(page.text.encode()).hexdigest() != page.text_hash):
            raise ValueError(f"Case {case.case_id}: gold span does not match active page snapshot")
    chunks = list(await session.scalars(select(Chunk).where(
        Chunk.generation_id == paper.active_generation_id)))
    top = rank_chunks(chunks, case.question, limit=k)
    covered, total, recall = covered_fraction(case.gold_spans, top)
    return {"case_id": case.case_id, "status": "scored", "recall_at_k": recall,
            "covered": covered, "gold_count": total,
            "generation_id": str(paper.active_generation_id),
            "retrieved_chunk_ids": [str(chunk.id) for chunk in top]}
