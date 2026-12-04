"""Data access. Every read takes a Principal (or explicit tenant/user ids) and filters on them.

There is no "get by id" without a tenant: a caller that knows another tenant's document id
still gets ``None`` / NotFound, the same answer as for an id that does not exist.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from sqlalchemy import delete, func, select

from app.rag.models import ChunkRecord, DocumentRecord
from app.security.authorization import can_read_document
from app.security.principal import Principal
from app.storage.db import Database
from app.storage.models import (
    AgentRunRow,
    AuditRow,
    ChunkRow,
    ConversationTurnRow,
    DocumentRow,
    MemoryRow,
)


def _chunk_record(row: ChunkRow, doc: DocumentRow) -> ChunkRecord:
    return ChunkRecord(
        chunk_id=row.id,
        document_id=row.document_id,
        document_name=doc.name,
        tenant_id=row.tenant_id,
        chunk_index=row.chunk_index,
        page_number=row.page_number,
        text=row.text,
        source=doc.source,
        visibility=doc.visibility,
        ingested_at=row.created_at,
        injection_score=row.injection_score,
    )


class DocumentRepository:
    def __init__(self, db: Database):
        self.db = db

    # --- writes -----------------------------------------------------------------------
    def add(self, doc: DocumentRow, chunks: Sequence[ChunkRow]) -> DocumentRecord:
        with self.db.session() as s:
            s.add(doc)
            s.flush()
            s.add_all(chunks)
            s.flush()
            return DocumentRecord.model_validate(doc)

    def replace_chunks(self, doc_id: str, tenant_id: str, chunks: Sequence[ChunkRow], **fields: Any) -> None:
        with self.db.session() as s:
            s.execute(delete(ChunkRow).where(ChunkRow.document_id == doc_id, ChunkRow.tenant_id == tenant_id))
            row = s.get(DocumentRow, doc_id)
            if row is None or row.tenant_id != tenant_id:
                raise KeyError(doc_id)
            for key, value in fields.items():
                setattr(row, key, value)
            s.add_all(chunks)

    def delete(self, tenant_id: str, doc_id: str) -> bool:
        with self.db.session() as s:
            row = s.get(DocumentRow, doc_id)
            if row is None or row.tenant_id != tenant_id:
                return False
            s.delete(row)
            return True

    # --- reads ------------------------------------------------------------------------
    def find_by_hash(self, tenant_id: str, sha256: str) -> DocumentRecord | None:
        with self.db.session() as s:
            row = s.scalar(
                select(DocumentRow).where(DocumentRow.tenant_id == tenant_id, DocumentRow.sha256 == sha256)
            )
            return DocumentRecord.model_validate(row) if row else None

    def find_by_name(self, tenant_id: str, name: str) -> DocumentRecord | None:
        with self.db.session() as s:
            row = s.scalar(
                select(DocumentRow)
                .where(DocumentRow.tenant_id == tenant_id, DocumentRow.name == name)
                .order_by(DocumentRow.updated_at.desc())
            )
            return DocumentRecord.model_validate(row) if row else None

    def get(self, principal: Principal, doc_id: str) -> DocumentRecord | None:
        """Return the document only if the principal may read it."""
        with self.db.session() as s:
            row = s.get(DocumentRow, doc_id)
            if row is None or not can_read_document(principal, row):
                return None
            return DocumentRecord.model_validate(row)

    def get_for_tenant(self, tenant_id: str, doc_id: str) -> DocumentRecord | None:
        with self.db.session() as s:
            row = s.get(DocumentRow, doc_id)
            if row is None or row.tenant_id != tenant_id:
                return None
            return DocumentRecord.model_validate(row)

    def list_readable(
        self, principal: Principal, *, limit: int = 100, offset: int = 0
    ) -> list[DocumentRecord]:
        with self.db.session() as s:
            rows = s.scalars(
                select(DocumentRow)
                .where(DocumentRow.tenant_id == principal.tenant_id)
                .order_by(DocumentRow.created_at.desc())
            ).all()
            readable = [r for r in rows if can_read_document(principal, r)]
            return [DocumentRecord.model_validate(r) for r in readable[offset : offset + limit]]

    def readable_ids(self, principal: Principal) -> list[str]:
        """Document ids this principal may read. Passed into every retrieval query."""
        with self.db.session() as s:
            rows = s.scalars(select(DocumentRow).where(DocumentRow.tenant_id == principal.tenant_id)).all()
            return [r.id for r in rows if can_read_document(principal, r)]

    def count_for_tenant(self, tenant_id: str) -> int:
        with self.db.session() as s:
            return int(
                s.scalar(
                    select(func.count()).select_from(DocumentRow).where(DocumentRow.tenant_id == tenant_id)
                )
                or 0
            )

    # --- chunks -----------------------------------------------------------------------
    def chunks_for_tenant(self, tenant_id: str) -> list[ChunkRecord]:
        with self.db.session() as s:
            pairs = s.execute(
                select(ChunkRow, DocumentRow)
                .join(DocumentRow, DocumentRow.id == ChunkRow.document_id)
                .where(ChunkRow.tenant_id == tenant_id)
                .order_by(ChunkRow.document_id, ChunkRow.chunk_index)
            ).all()
            return [_chunk_record(c, d) for c, d in pairs]

    def chunks_by_ids(self, tenant_id: str, chunk_ids: Iterable[str]) -> list[ChunkRecord]:
        ids = list(chunk_ids)
        if not ids:
            return []
        with self.db.session() as s:
            pairs = s.execute(
                select(ChunkRow, DocumentRow)
                .join(DocumentRow, DocumentRow.id == ChunkRow.document_id)
                .where(ChunkRow.tenant_id == tenant_id, ChunkRow.id.in_(ids))
            ).all()
            by_id = {c.id: _chunk_record(c, d) for c, d in pairs}
            return [by_id[i] for i in ids if i in by_id]

    def document_chunks(
        self, tenant_id: str, doc_id: str, *, start: int | None = None, end: int | None = None
    ) -> list[ChunkRecord]:
        with self.db.session() as s:
            q = (
                select(ChunkRow, DocumentRow)
                .join(DocumentRow, DocumentRow.id == ChunkRow.document_id)
                .where(ChunkRow.tenant_id == tenant_id, ChunkRow.document_id == doc_id)
            )
            if start is not None:
                q = q.where(ChunkRow.chunk_index >= start)
            if end is not None:
                q = q.where(ChunkRow.chunk_index <= end)
            pairs = s.execute(q.order_by(ChunkRow.chunk_index)).all()
            return [_chunk_record(c, d) for c, d in pairs]


class RunRepository:
    def __init__(self, db: Database):
        self.db = db

    def create(self, row: AgentRunRow) -> None:
        with self.db.session() as s:
            s.add(row)

    def update(self, run_id: str, tenant_id: str, **fields: Any) -> None:
        with self.db.session() as s:
            row = s.get(AgentRunRow, run_id)
            if row is None or row.tenant_id != tenant_id:
                raise KeyError(run_id)
            for key, value in fields.items():
                setattr(row, key, value)

    def get(self, principal: Principal, run_id: str) -> AgentRunRow | None:
        """A run is visible to the user who started it and to admins of the same tenant."""
        with self.db.session() as s:
            row = s.get(AgentRunRow, run_id)
            if row is None or row.tenant_id != principal.tenant_id:
                return None
            if row.user_id != principal.user_id and not principal.is_admin:
                return None
            s.expunge(row)
            return row

    def list_for_user(self, principal: Principal, limit: int = 50) -> list[AgentRunRow]:
        with self.db.session() as s:
            q = select(AgentRunRow).where(AgentRunRow.tenant_id == principal.tenant_id)
            if not principal.is_admin:
                q = q.where(AgentRunRow.user_id == principal.user_id)
            rows = list(s.scalars(q.order_by(AgentRunRow.created_at.desc()).limit(limit)).all())
            for r in rows:
                s.expunge(r)
            return rows


class ConversationRepository:
    def __init__(self, db: Database):
        self.db = db

    def append(self, tenant_id: str, user_id: str, conversation_id: str, role: str, content: str) -> None:
        with self.db.session() as s:
            s.add(
                ConversationTurnRow(
                    tenant_id=tenant_id,
                    user_id=user_id,
                    conversation_id=conversation_id,
                    role=role,
                    content=content,
                )
            )

    def recent(
        self, tenant_id: str, user_id: str, conversation_id: str, limit: int = 10
    ) -> list[tuple[str, str]]:
        with self.db.session() as s:
            rows = s.scalars(
                select(ConversationTurnRow)
                .where(
                    ConversationTurnRow.tenant_id == tenant_id,
                    ConversationTurnRow.user_id == user_id,
                    ConversationTurnRow.conversation_id == conversation_id,
                )
                .order_by(ConversationTurnRow.id.desc())
                .limit(limit)
            ).all()
            return [(r.role, r.content) for r in reversed(rows)]


class MemoryRepository:
    def __init__(self, db: Database):
        self.db = db

    def add(
        self, tenant_id: str, user_id: str, kind: str, content: str, source_run_id: str | None = None
    ) -> None:
        with self.db.session() as s:
            s.add(
                MemoryRow(
                    tenant_id=tenant_id,
                    user_id=user_id,
                    kind=kind,
                    content=content,
                    source_run_id=source_run_id,
                )
            )

    def list(self, tenant_id: str, user_id: str, limit: int = 200) -> list[MemoryRow]:
        with self.db.session() as s:
            rows = list(
                s.scalars(
                    select(MemoryRow)
                    .where(MemoryRow.tenant_id == tenant_id, MemoryRow.user_id == user_id)
                    .order_by(MemoryRow.id.desc())
                    .limit(limit)
                ).all()
            )
            for r in rows:
                s.expunge(r)
            return rows

    def clear(self, tenant_id: str, user_id: str) -> int:
        with self.db.session() as s:
            result = s.execute(
                delete(MemoryRow).where(MemoryRow.tenant_id == tenant_id, MemoryRow.user_id == user_id)
            )
            return int(result.rowcount or 0)  # type: ignore[attr-defined]


class AuditRepository:
    def __init__(self, db: Database):
        self.db = db

    def write(self, row: AuditRow) -> None:
        with self.db.session() as s:
            s.add(row)

    def recent(self, tenant_id: str, limit: int = 100) -> list[AuditRow]:
        with self.db.session() as s:
            rows = list(
                s.scalars(
                    select(AuditRow)
                    .where(AuditRow.tenant_id == tenant_id)
                    .order_by(AuditRow.id.desc())
                    .limit(limit)
                ).all()
            )
            for r in rows:
                s.expunge(r)
            return rows
