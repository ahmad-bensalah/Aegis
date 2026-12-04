"""Document upload, listing, detail and deletion."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status
from starlette.concurrency import run_in_threadpool

from app.api.dependencies import get_container, require
from app.api.schemas import ChunkPreview, DocumentDetail, DocumentList, DocumentOut, ErrorResponse
from app.core.container import Container
from app.core.exceptions import NotFoundError, PayloadTooLarge
from app.security.authorization import Permission
from app.security.principal import Principal

router = APIRouter(prefix="/api/v1/documents", tags=["documents"])
ERRORS: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorResponse},
    403: {"model": ErrorResponse},
    404: {"model": ErrorResponse},
    409: {"model": ErrorResponse},
    413: {"model": ErrorResponse},
    415: {"model": ErrorResponse},
    422: {"model": ErrorResponse},
}


def _csv(value: str | None) -> list[str]:
    return [v.strip() for v in (value or "").split(",") if v.strip()][:50]


@router.post("/upload", response_model=DocumentOut, status_code=status.HTTP_201_CREATED, responses=ERRORS)
async def upload_document(
    file: UploadFile = File(..., description="PDF, TXT, Markdown or DOCX"),
    visibility: Literal["tenant", "restricted"] = Form("tenant"),
    allowed_users: str | None = Form(None, description="Comma-separated user ids (restricted documents)"),
    allowed_groups: str | None = Form(None, description="Comma-separated group ids (restricted documents)"),
    tags: str | None = Form(None, description="Comma-separated tags"),
    replace: bool = Form(False, description="Replace an existing document with the same name"),
    principal: Principal = Depends(require(Permission.DOCUMENTS_WRITE)),
    container: Container = Depends(get_container),
) -> DocumentOut:
    limit = container.settings.security.max_upload_mb * 1024 * 1024
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise PayloadTooLarge(f"File is larger than {container.settings.security.max_upload_mb} MB")
    record = await run_in_threadpool(
        container.ingestion.ingest,
        principal,
        file.filename,
        data,
        visibility=visibility,
        allowed_users=_csv(allowed_users),
        allowed_groups=_csv(allowed_groups),
        tags=_csv(tags),
        replace=replace,
    )
    return DocumentOut.from_record(record, container.settings.security.injection_redact_threshold)


@router.get("", response_model=DocumentList, responses=ERRORS)
def list_documents(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    principal: Principal = Depends(require(Permission.DOCUMENTS_READ)),
    container: Container = Depends(get_container),
) -> DocumentList:
    docs = container.documents.list_readable(principal, limit=limit, offset=offset)
    threshold = container.settings.security.injection_redact_threshold
    return DocumentList(items=[DocumentOut.from_record(d, threshold) for d in docs], count=len(docs))


@router.get("/{document_id}", response_model=DocumentDetail, responses=ERRORS)
def get_document(
    document_id: str,
    include_chunks: bool = Query(False),
    principal: Principal = Depends(require(Permission.DOCUMENTS_READ)),
    container: Container = Depends(get_container),
) -> DocumentDetail:
    doc = container.documents.get(principal, document_id)
    if doc is None:
        raise NotFoundError("Document not found")
    base = DocumentOut.from_record(doc, container.settings.security.injection_redact_threshold)
    chunks: list[ChunkPreview] = []
    if include_chunks:
        chunks = [
            ChunkPreview(
                chunk_id=c.chunk_id, chunk_index=c.chunk_index, page_number=c.page_number, text=c.text
            )
            for c in container.documents.document_chunks(principal.tenant_id, doc.id)[:200]
        ]
    return DocumentDetail(**base.model_dump(), chunks=chunks)


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT, responses=ERRORS)
def delete_document(
    document_id: str,
    principal: Principal = Depends(require(Permission.DOCUMENTS_WRITE)),
    container: Container = Depends(get_container),
) -> None:
    # Readability check first: a document the caller cannot see is "not found", not "forbidden".
    if container.documents.get(principal, document_id) is None:
        raise NotFoundError("Document not found")
    container.ingestion.delete(principal, document_id)
