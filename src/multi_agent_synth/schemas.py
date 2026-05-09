"""Pydantic v2 domain models for multi-agent-synth."""

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


class Chunk(BaseModel):
    """A single extractable unit of content from a source document."""

    chunk_id: str
    file_id: str
    source_format: Literal["pdf", "web", "json"]
    text: str
    span: dict[str, Any] = Field(default_factory=dict)
    meta: dict[str, Any] = Field(default_factory=dict)


class ChunkRef(BaseModel):
    """Lightweight reference to a Chunk, used inside Claims and Verdicts."""

    chunk_id: str
    file_id: str
    source_format: Literal["pdf", "web", "json"]


class Claim(BaseModel):
    """A single factual claim extracted from a Chunk by the Researcher."""

    claim_id: str
    text: str
    source_chunk_id: str
    meta: dict[str, Any] = Field(default_factory=dict)

    @field_validator("source_chunk_id")
    @classmethod
    def source_chunk_id_must_be_nonempty(cls, v: str) -> str:
        """Enforce that every Claim is traceable to its origin Chunk."""
        if not v.strip():
            raise ValueError("source_chunk_id cannot be empty")
        return v


class ClusteredClaim(BaseModel):
    """A cluster of semantically related Claims merged by the Reconciler."""

    cluster_id: str
    canonical_text: str
    supporting_chunks: list[ChunkRef] = Field(default_factory=list)
    member_claim_ids: list[str] = Field(default_factory=list)
    meta: dict[str, Any] = Field(default_factory=dict)


class Verdict(BaseModel):
    """Critic judgment for a ClusteredClaim."""

    cluster_id: str
    label: Literal["SUPPORTED", "CONTRADICTED", "NEI"]
    rationale: str
    evidence_chunk_ids: list[str] = Field(default_factory=list)
    contradicting_chunk_ids: list[str] = Field(default_factory=list)


class SectionRender(BaseModel):
    """A rendered section of the final report, with footnote markers."""

    section_id: str
    heading: str
    body_md: str
    cited_chunk_ids: list[str] = Field(default_factory=list)
