"""Request and response bodies for the REST API."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.rag.models import DocumentRecord
from app.rag.retrieval.pipeline import RetrievalOptions
from app.security.principal import Role

CONVERSATION_ID = r"^[A-Za-z0-9\-]{8,64}$"


class ErrorBody(BaseModel):
    code: str
    message: str
    request_id: str | None = None
    details: dict[str, Any] | None = None


class ErrorResponse(BaseModel):
    error: ErrorBody


class DocumentOut(BaseModel):
    id: str
    name: str
    title: str | None
    content_type: str
    size_bytes: int
    page_count: int | None
    chunk_count: int
    visibility: str
    tags: list[str]
    owner_id: str
    version: int
    injection_flagged: bool
    injection_families: list[str]
    embedding_model: str
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_record(cls, d: DocumentRecord, flag_threshold: float) -> DocumentOut:
        return cls(
            id=d.id,
            name=d.name,
            title=d.title,
            content_type=d.content_type,
            size_bytes=d.size_bytes,
            page_count=d.page_count,
            chunk_count=d.chunk_count,
            visibility=d.visibility,
            tags=d.tags,
            owner_id=d.owner_id,
            version=d.version,
            injection_flagged=d.injection_score >= flag_threshold,
            injection_families=d.injection_families,
            embedding_model=d.embedding_model,
            created_at=d.created_at,
            updated_at=d.updated_at,
        )


class ChunkPreview(BaseModel):
    chunk_id: str
    chunk_index: int
    page_number: int | None
    text: str


class DocumentDetail(DocumentOut):
    chunks: list[ChunkPreview] = Field(default_factory=list)


class DocumentList(BaseModel):
    items: list[DocumentOut]
    count: int


class RAGQueryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=20000)
    options: RetrievalOptions | None = None
    filters: dict[str, Any] | None = Field(default=None, description='e.g. {"document_name": "policy.pdf"}')
    conversation_id: str | None = Field(default=None, pattern=CONVERSATION_ID)


class AgentRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task: str = Field(min_length=1, max_length=20000)
    conversation_id: str | None = Field(default=None, pattern=CONVERSATION_ID)


class HealthResponse(BaseModel):
    status: str


class ReadyResponse(BaseModel):
    status: str
    checks: dict[str, str]
    config: dict[str, Any]


class DevTokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = Field(pattern=r"^[A-Za-z0-9._@\-]{1,64}$")
    tenant_id: str = Field(pattern=r"^[A-Za-z0-9._\-]{1,64}$")
    roles: list[Role] = Field(default_factory=lambda: [Role.VIEWER], max_length=3)
    groups: list[str] = Field(default_factory=list, max_length=20)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105 - OAuth token type, not a secret
    expires_in: int


class MeResponse(BaseModel):
    user_id: str
    tenant_id: str
    roles: list[str]
    groups: list[str]
    permissions: list[str]
    auth_method: str


class EvaluationRun(BaseModel):
    file: str
    created_at: str | None = None
    label: str | None = None
    summary: dict[str, Any] = Field(default_factory=dict)


class EvaluationResults(BaseModel):
    runs: list[EvaluationRun]
    latest: dict[str, Any] | None = None
