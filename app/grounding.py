"""Server-owned citation provenance for generated answers.

The model sees opaque evidence IDs. It never supplies trusted page numbers, file
links, offsets, or hashes; those come from the active database generation.
"""

import hashlib
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class GroundingError(ValueError):
    pass


class Claim(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    text: str = Field(min_length=1, max_length=1000)
    evidence_id: str = Field(min_length=1, max_length=80)
    supporting_quote: str = Field(min_length=1, max_length=500)


class ModelAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    status: Literal["answered", "abstained", "needs_clarification"]
    claims: list[Claim] = Field(max_length=5)
    message: str = Field(max_length=500)

    @model_validator(mode="after")
    def coherent_status(self):
        if self.status == "answered" and (not self.claims or self.message):
            raise ValueError("Answered responses need claims and no message")
        if self.status != "answered" and (self.claims or not self.message):
            raise ValueError("Non-answers need a message and no claims")
        return self


@dataclass(frozen=True)
class Evidence:
    evidence_id: str
    paper_id: str
    generation_id: str
    physical_page: int
    printed_page_label: str | None
    start_offset: int
    end_offset: int
    excerpt: str
    source_hash: str
    page_text: str
    page_hash: str


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def validate_evidence(item: Evidence, paper_id: str, generation_id: str) -> None:
    if item.paper_id != paper_id or item.generation_id != generation_id:
        raise GroundingError("Evidence is outside the active paper generation")
    if item.physical_page < 1 or not (0 <= item.start_offset < item.end_offset <= len(item.page_text)):
        raise GroundingError("Evidence has invalid page offsets")
    if (item.page_text[item.start_offset:item.end_offset] != item.excerpt
            or _sha(item.page_text) != item.page_hash
            or _sha(item.excerpt) != item.source_hash):
        raise GroundingError("Evidence no longer matches the page snapshot")


def resolve_answer(answer: ModelAnswer, evidence: list[Evidence], paper_id: str,
                   generation_id: str) -> dict:
    by_id = {item.evidence_id: item for item in evidence}
    if len(by_id) != len(evidence):
        raise GroundingError("Duplicate evidence ID")
    for item in evidence:
        validate_evidence(item, paper_id, generation_id)
    if answer.status != "answered":
        return {"status": answer.status, "message": answer.message, "claims": []}
    claims = []
    for claim in answer.claims:
        item = by_id.get(claim.evidence_id)
        if item is None or claim.supporting_quote not in item.excerpt:
            raise GroundingError("Claim citation or supporting quote is invalid")
        claims.append({"text": claim.text, "supporting_quote": claim.supporting_quote,
            "citation": {"paper_id": item.paper_id, "generation_id": item.generation_id,
                "physical_page": item.physical_page,
                "printed_page_label": item.printed_page_label,
                "start_offset": item.start_offset, "end_offset": item.end_offset,
                "excerpt": item.excerpt, "source_hash": item.source_hash}})
    return {"status": "answered", "message": "", "claims": claims}
