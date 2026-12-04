"""Document ingestion, update and deletion.

Steps: authorize -> validate (name, size, signature) -> deduplicate -> extract -> chunk ->
scan chunks for injected instructions -> embed -> save rows -> index vectors.

If indexing fails after the rows are saved, the rows are removed again, so the database
and the vector store do not drift apart.

Documents with instruction-like text are not rejected: they are flagged (score and attack
families stored on the document) and contained at query time, where the matching spans are
redacted before any model sees them. Rejecting them would make it impossible to store, for
example, a security training document that quotes attacks.
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime

from app.core.config import Settings
from app.core.exceptions import AuthorizationError, ConflictError, NotFoundError
from app.core.logging import get_logger
from app.llmops.latency import timed
from app.llmops.tracing import span
from app.rag.chunking.chunker import chunk_document
from app.rag.embeddings.base import EmbeddingProvider
from app.rag.ingestion.extractors import extract
from app.rag.ingestion.validators import validate_upload
from app.rag.models import ChunkRecord, DocumentRecord, Visibility
from app.rag.retrieval.keyword import BM25KeywordIndex
from app.rag.retrieval.vector_store import VectorStore
from app.security.audit import AuditLogger
from app.security.authorization import Permission, can_delete_document, has_permission, require_permission
from app.security.input_validation import sanitize_filename, validate_tags
from app.security.principal import Principal
from app.security.prompt_injection import PromptInjectionDetector
from app.storage.models import ChunkRow, DocumentRow
from app.storage.repositories import DocumentRepository

log = get_logger("aegis.ingestion")


class IngestionService:
    def __init__(
        self,
        settings: Settings,
        repo: DocumentRepository,
        store: VectorStore,
        keyword_index: BM25KeywordIndex,
        embeddings: EmbeddingProvider,
        audit: AuditLogger,
    ):
        self.settings = settings
        self.repo = repo
        self.store = store
        self.keyword_index = keyword_index
        self.embeddings = embeddings
        self.audit = audit
        self.detector = PromptInjectionDetector()

    def ingest(
        self,
        principal: Principal,
        filename: str | None,
        data: bytes,
        *,
        visibility: Visibility = "tenant",
        allowed_users: list[str] | None = None,
        allowed_groups: list[str] | None = None,
        tags: list[str] | None = None,
        source: str = "upload",
        replace: bool = False,
    ) -> DocumentRecord:
        require_permission(principal, Permission.DOCUMENTS_WRITE)
        name = sanitize_filename(filename)
        sec = self.settings.security
        ext, content_type = validate_upload(
            name, data, allowed=sec.allowed_extensions, max_bytes=sec.max_upload_mb * 1024 * 1024
        )
        tags = validate_tags(tags)
        sha = hashlib.sha256(data).hexdigest()

        if (dup := self.repo.find_by_hash(principal.tenant_id, sha)) is not None:
            raise ConflictError("This file was already uploaded", details={"document_id": dup.id})
        existing = self.repo.find_by_name(principal.tenant_id, name) if replace else None
        if existing is not None and not can_delete_document(principal, existing):
            raise AuthorizationError("You cannot replace this document")

        doc_id = existing.id if existing else uuid.uuid4().hex
        with span("ingest.document", tenant=principal.tenant_id, content_type=content_type, size=len(data)):
            timings: dict[str, float] = {}
            with timed("ingest.extract", timings):
                extracted = extract(ext, data)
            with timed("ingest.chunk", timings):
                pieces = chunk_document(
                    doc_id, extracted, self.settings.chunking.chunk_size, self.settings.chunking.chunk_overlap
                )
            reports = [self.detector.scan(p.text) for p in pieces]
            doc_score = max((r.score for r in reports), default=0.0)
            families = sorted({f for r in reports for f in r.families})

            now = datetime.now(UTC)
            chunk_rows = [
                ChunkRow(
                    id=p.chunk_id,
                    document_id=doc_id,
                    tenant_id=principal.tenant_id,
                    chunk_index=p.chunk_index,
                    page_number=p.page_number,
                    text=p.text,
                    word_count=p.word_count,
                    injection_score=r.score,
                    created_at=now,
                )
                for p, r in zip(pieces, reports, strict=True)
            ]
            records = [
                ChunkRecord(
                    chunk_id=p.chunk_id,
                    document_id=doc_id,
                    document_name=name,
                    tenant_id=principal.tenant_id,
                    chunk_index=p.chunk_index,
                    page_number=p.page_number,
                    text=p.text,
                    source=source,
                    visibility=visibility,
                    ingested_at=now,
                )
                for p in pieces
            ]
            with timed("ingest.embed", timings):
                vectors = self.embeddings.embed_documents([f"{name}\n{p.text}" for p in pieces])

            fields = {
                "name": name,
                "content_type": content_type,
                "sha256": sha,
                "size_bytes": len(data),
                "page_count": extracted.page_count,
                "chunk_count": len(pieces),
                "title": extracted.title,
                "injection_score": doc_score,
                "injection_families": families,
                "embedding_model": self.embeddings.name,
                "tags": tags,
            }
            if existing is not None:
                self.store.delete_document(principal.tenant_id, doc_id)
                self.repo.replace_chunks(
                    doc_id, principal.tenant_id, chunk_rows, version=existing.version + 1, **fields
                )
                record = self.repo.get_for_tenant(principal.tenant_id, doc_id)
                assert record is not None
            else:
                row = DocumentRow(
                    id=doc_id,
                    tenant_id=principal.tenant_id,
                    owner_id=principal.user_id,
                    source=source,
                    visibility=visibility,
                    allowed_users=allowed_users or [],
                    allowed_groups=allowed_groups or [],
                    created_at=now,
                    updated_at=now,
                    **fields,
                )
                record = self.repo.add(row, chunk_rows)
            try:
                with timed("ingest.index", timings):
                    self.store.upsert(principal.tenant_id, records, vectors)
            except Exception:
                self.repo.delete(principal.tenant_id, doc_id)
                self.keyword_index.invalidate(principal.tenant_id)
                raise
            self.keyword_index.invalidate(principal.tenant_id)

        self.audit.record(
            "document.replaced" if existing else "document.uploaded",
            principal=principal,
            resource_type="document",
            resource_id=doc_id,
            chunks=len(pieces),
            size_bytes=len(data),
            timings_ms=timings,
        )
        if doc_score >= sec.injection_redact_threshold:
            self.audit.record(
                "document.injection_flagged",
                principal=principal,
                resource_type="document",
                resource_id=doc_id,
                score=doc_score,
                families=families,
            )
        log.info("document_ingested", document_id=doc_id, chunks=len(pieces), injection_score=doc_score)
        return record

    def delete(self, principal: Principal, doc_id: str) -> None:
        # Contributors may delete their own documents (checked below); admins any in the tenant.
        if not (
            has_permission(principal, Permission.DOCUMENTS_DELETE)
            or has_permission(principal, Permission.DOCUMENTS_WRITE)
        ):
            raise AuthorizationError("Missing permission: documents:write")
        doc = self.repo.get_for_tenant(principal.tenant_id, doc_id)
        if doc is None:
            raise NotFoundError("Document not found")
        if not can_delete_document(principal, doc):
            self.audit.record(
                "document.delete_denied",
                principal=principal,
                outcome="denied",
                resource_type="document",
                resource_id=doc_id,
            )
            raise AuthorizationError("You cannot delete this document")
        self.store.delete_document(principal.tenant_id, doc_id)
        self.repo.delete(principal.tenant_id, doc_id)
        self.keyword_index.invalidate(principal.tenant_id)
        self.audit.record(
            "document.deleted", principal=principal, resource_type="document", resource_id=doc_id
        )
