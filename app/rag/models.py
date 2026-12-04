"""Domain models shared by ingestion, retrieval, generation, agents and the API."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Visibility = Literal["tenant", "restricted"]


class DocumentRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    tenant_id: str
    owner_id: str
    name: str
    source: str
    content_type: str
    sha256: str
    size_bytes: int
    page_count: int | None = None
    chunk_count: int = 0
    visibility: Visibility = "tenant"
    allowed_users: list[str] = Field(default_factory=list)
    allowed_groups: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    title: str | None = None
    injection_score: float = 0.0
    injection_families: list[str] = Field(default_factory=list)
    version: int = 1
    embedding_model: str = ""
    created_at: datetime
    updated_at: datetime


class ChunkRecord(BaseModel):
    """A chunk with the metadata every retrieved passage carries."""

    model_config = ConfigDict(from_attributes=True)

    chunk_id: str
    document_id: str
    document_name: str
    tenant_id: str
    chunk_index: int
    page_number: int | None = None
    text: str
    source: str = "upload"
    visibility: Visibility = "tenant"
    ingested_at: datetime | None = None
    injection_score: float = 0.0


class ScoredChunk(BaseModel):
    chunk: ChunkRecord
    score: float = Field(ge=0.0, le=1.0)
    # Raw scores per stage, kept for traces and the evaluation dashboard.
    scores: dict[str, float] = Field(default_factory=dict)
    vector: list[float] | None = Field(default=None, exclude=True, repr=False)


class Citation(BaseModel):
    marker: int = Field(ge=1, description="The [n] marker used in the answer text")
    chunk_id: str
    document_id: str
    document_name: str
    page_number: int | None = None
    quote: str = Field(description="Short verbatim quote from the chunk")


class RetrievalTrace(BaseModel):
    original_query: str
    queries: list[str]
    strategy: dict[str, Any]
    timings_ms: dict[str, float] = Field(default_factory=dict)
    candidates: int = 0
    returned: int = 0
    top_score: float = 0.0
    redacted_chunks: list[str] = Field(default_factory=list)


class RAGAnswer(BaseModel):
    answer: str
    answered: bool
    citations: list[Citation] = Field(default_factory=list)
    evidence: list[ScoredChunk] = Field(default_factory=list)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    # "llm", "extractive" (no model configured) or "tool" (formatted from tool output, e.g.
    # metadata). Never hidden from the caller.
    generation_mode: Literal["llm", "extractive", "tool"] = "llm"
    model: str | None = None
    refusal_reason: str | None = None
    security_findings: list[str] = Field(default_factory=list)
    retrieval: RetrievalTrace | None = None
    usage: dict[str, Any] = Field(default_factory=dict)
