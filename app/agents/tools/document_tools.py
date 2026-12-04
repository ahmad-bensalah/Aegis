"""The agent's tools. All of them read through the same authorization as the REST API.

There is deliberately no shell, filesystem, HTTP or code-execution tool.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from pydantic import Field, model_validator

from app.agents.tools.base import ToolContext, ToolInput, ToolOutput, ToolResult, ToolSpec
from app.core.config import Settings
from app.core.exceptions import NotFoundError, ValidationFailed
from app.rag.generation.generator import GroundedGenerator
from app.rag.ingestion.service import IngestionService
from app.rag.models import DocumentRecord, RAGAnswer, ScoredChunk
from app.rag.retrieval.pipeline import RetrievalOptions, RetrievalPipeline
from app.security.authorization import Permission
from app.storage.repositories import DocumentRepository

DOC_ID = r"^[a-f0-9]{32}$"
CHUNK_ID = r"^[a-f0-9]{32}:[0-9]{4,6}$"


@dataclass
class ToolServices:
    settings: Settings
    repo: DocumentRepository
    pipeline: RetrievalPipeline
    generator: GroundedGenerator
    ingestion: IngestionService


# --- shared output pieces ---------------------------------------------------------------
class Passage(ToolOutput):
    chunk_id: str
    document_id: str
    document_name: str
    page_number: int | None = None
    score: float
    snippet: str


class CitationOut(ToolOutput):
    marker: int
    chunk_id: str
    document_name: str
    page_number: int | None = None
    quote: str


def _passage(h: ScoredChunk, max_chars: int = 400) -> Passage:
    c = h.chunk
    return Passage(
        chunk_id=c.chunk_id,
        document_id=c.document_id,
        document_name=c.document_name,
        page_number=c.page_number,
        score=round(h.score, 4),
        snippet=c.text[:max_chars],
    )


def _citations(answer: RAGAnswer) -> list[CitationOut]:
    return [
        CitationOut(
            marker=c.marker,
            chunk_id=c.chunk_id,
            document_name=c.document_name,
            page_number=c.page_number,
            quote=c.quote,
        )
        for c in answer.citations
    ]


def _readable_doc(ctx: ToolContext, document_id: str) -> DocumentRecord:
    doc = ctx.services.repo.get(ctx.principal, document_id)
    if doc is None:
        # Same message whether the document does not exist or belongs to someone else.
        raise NotFoundError("Document not found")
    return doc


# --- search_documents -------------------------------------------------------------------
class SearchDocumentsInput(ToolInput):
    query: str = Field(min_length=2, max_length=500, description="What to search for")
    top_k: int = Field(default=5, ge=1, le=10)
    document_ids: list[str] | None = Field(
        default=None, max_length=10, description="Restrict the search to these documents"
    )

    @model_validator(mode="after")
    def _ids(self) -> SearchDocumentsInput:

        for d in self.document_ids or []:
            if not re.fullmatch(DOC_ID, d):
                raise ValueError(f"invalid document id: {d[:40]}")
        return self


class SearchDocumentsOutput(ToolOutput):
    results: list[Passage]
    chunk_ids: list[str]
    document_ids: list[str]


def search_documents(ctx: ToolContext, args: SearchDocumentsInput) -> ToolResult:
    filters = {"document_id": args.document_ids} if args.document_ids else None
    hits, _ = ctx.services.pipeline.retrieve(
        ctx.principal, args.query, options=RetrievalOptions(top_k=args.top_k), filters=filters
    )
    out = SearchDocumentsOutput(
        results=[_passage(h) for h in hits],
        chunk_ids=[h.chunk.chunk_id for h in hits],
        document_ids=list(dict.fromkeys(h.chunk.document_id for h in hits)),
    )
    return ToolResult(output=out, evidence=hits)


# --- retrieve_document ------------------------------------------------------------------
class RetrieveDocumentInput(ToolInput):
    document_id: str = Field(pattern=DOC_ID)
    max_chunks: int = Field(default=10, ge=1, le=40)


class DocumentChunkOut(ToolOutput):
    chunk_id: str
    page_number: int | None = None
    text: str


class RetrieveDocumentOutput(ToolOutput):
    document_id: str
    document_name: str
    total_chunks: int
    chunks: list[DocumentChunkOut]
    truncated: bool


def retrieve_document(ctx: ToolContext, args: RetrieveDocumentInput) -> ToolResult:
    doc = _readable_doc(ctx, args.document_id)
    chunks = ctx.services.repo.document_chunks(ctx.principal.tenant_id, doc.id)
    shown = chunks[: args.max_chunks]
    out = RetrieveDocumentOutput(
        document_id=doc.id,
        document_name=doc.name,
        total_chunks=len(chunks),
        chunks=[DocumentChunkOut(chunk_id=c.chunk_id, page_number=c.page_number, text=c.text) for c in shown],
        truncated=len(chunks) > len(shown),
    )
    # Whole-document reads are evidence with a neutral score; the generator gate still applies.
    evidence = [ScoredChunk(chunk=c, score=0.5, scores={"retrieve_document": 0.5}) for c in shown]
    return ToolResult(output=out, evidence=evidence)


# --- summarize_sources ------------------------------------------------------------------
class SummarizeSourcesInput(ToolInput):
    chunk_ids: list[str] = Field(min_length=1, max_length=10)
    focus: str | None = Field(default=None, max_length=300)

    @model_validator(mode="after")
    def _ids(self) -> SummarizeSourcesInput:

        for c in self.chunk_ids:
            if not re.fullmatch(CHUNK_ID, c):
                raise ValueError(f"invalid chunk id: {c[:50]}")
        return self


class AnswerOutput(ToolOutput):
    answer: str
    answered: bool
    citations: list[CitationOut]
    generation_mode: str


def _readable_chunks(ctx: ToolContext, chunk_ids: list[str]) -> list[ScoredChunk]:
    allowed = set(ctx.services.repo.readable_ids(ctx.principal))
    chunks = [
        c
        for c in ctx.services.repo.chunks_by_ids(ctx.principal.tenant_id, chunk_ids)
        if c.document_id in allowed
    ]
    pipeline = ctx.services.pipeline
    hits = [ScoredChunk(chunk=c, score=1.0, scores={"selected": 1.0}) for c in chunks]
    # Same containment as retrieval: redact instruction-like spans before the model sees them.
    from app.rag.models import RetrievalTrace

    return pipeline.contain_injections(hits, RetrievalTrace(original_query="", queries=[], strategy={}))


def summarize_sources(ctx: ToolContext, args: SummarizeSourcesInput) -> ToolResult:
    hits = _readable_chunks(ctx, args.chunk_ids)
    if not hits:
        raise NotFoundError("None of the requested passages are accessible")
    question = f"Summarize what these sources say{f' about: {args.focus}' if args.focus else ''}."
    answer = ctx.services.generator.answer(question, hits, min_evidence_score=0.0)
    out = AnswerOutput(
        answer=answer.answer,
        answered=answer.answered,
        citations=_citations(answer),
        generation_mode=answer.generation_mode,
    )
    return ToolResult(output=out, evidence=hits, answer=answer)


# --- compare_documents ------------------------------------------------------------------
class CompareDocumentsInput(ToolInput):
    document_ids: list[str] = Field(min_length=2, max_length=4)
    aspect: str = Field(min_length=2, max_length=300, description="What to compare, e.g. 'retention periods'")

    @model_validator(mode="after")
    def _ids(self) -> CompareDocumentsInput:

        if len(set(self.document_ids)) != len(self.document_ids):
            raise ValueError("document_ids must be different documents")
        for d in self.document_ids:
            if not re.fullmatch(DOC_ID, d):
                raise ValueError(f"invalid document id: {d[:40]}")
        return self


class DocumentFindings(ToolOutput):
    document_id: str
    document_name: str
    passages: list[Passage]


class CompareDocumentsOutput(AnswerOutput):
    aspect: str
    per_document: list[DocumentFindings]


def compare_documents(ctx: ToolContext, args: CompareDocumentsInput) -> ToolResult:
    per_doc: list[DocumentFindings] = []
    evidence: list[ScoredChunk] = []
    for doc_id in args.document_ids:
        doc = _readable_doc(ctx, doc_id)
        hits, _ = ctx.services.pipeline.retrieve(
            ctx.principal, args.aspect, options=RetrievalOptions(top_k=3), filters={"document_id": [doc.id]}
        )
        per_doc.append(
            DocumentFindings(document_id=doc.id, document_name=doc.name, passages=[_passage(h) for h in hits])
        )
        evidence.extend(hits)
    names = ", ".join(d.document_name for d in per_doc)
    question = (
        f"Compare {names} on this aspect: {args.aspect}. State what each document says and where they differ."
    )
    evidence.sort(key=lambda h: h.score, reverse=True)
    answer = ctx.services.generator.answer(question, evidence)
    out = CompareDocumentsOutput(
        aspect=args.aspect,
        per_document=per_doc,
        answer=answer.answer,
        answered=answer.answered,
        citations=_citations(answer),
        generation_mode=answer.generation_mode,
    )
    return ToolResult(output=out, evidence=evidence, answer=answer)


# --- get_document_metadata --------------------------------------------------------------
class GetDocumentMetadataInput(ToolInput):
    document_id: str | None = Field(default=None, pattern=DOC_ID)
    document_name: str | None = Field(default=None, min_length=1, max_length=255)

    @model_validator(mode="after")
    def _one(self) -> GetDocumentMetadataInput:
        if not (self.document_id or self.document_name):
            raise ValueError("give document_id or document_name")
        return self


class DocumentMetadataOutput(ToolOutput):
    document_id: str
    name: str
    title: str | None
    content_type: str
    page_count: int | None
    chunk_count: int
    size_bytes: int
    tags: list[str]
    visibility: str
    version: int
    uploaded_at: str
    uploaded_by: str
    flagged_for_injection: bool
    document_ids: list[str]


def get_document_metadata(ctx: ToolContext, args: GetDocumentMetadataInput) -> ToolResult:
    if args.document_id:
        doc = _readable_doc(ctx, args.document_id)
    else:
        name = (args.document_name or "").lower()
        docs = ctx.services.repo.list_readable(ctx.principal, limit=10_000)
        match = next((d for d in docs if d.name.lower() == name), None) or next(
            (d for d in docs if name in d.name.lower() or (d.title and name in d.title.lower())), None
        )
        if match is None:
            raise NotFoundError("Document not found")
        doc = match
    out = DocumentMetadataOutput(
        document_id=doc.id,
        name=doc.name,
        title=doc.title,
        content_type=doc.content_type,
        page_count=doc.page_count,
        chunk_count=doc.chunk_count,
        size_bytes=doc.size_bytes,
        tags=doc.tags,
        visibility=doc.visibility,
        version=doc.version,
        uploaded_at=doc.created_at.isoformat(),
        uploaded_by=doc.owner_id,
        flagged_for_injection=doc.injection_score
        >= ctx.services.settings.security.injection_redact_threshold,
        document_ids=[doc.id],
    )
    return ToolResult(output=out)


# --- request_document_deletion (high risk: needs approval) -------------------------------
class RequestDeletionInput(ToolInput):
    document_id: str = Field(pattern=DOC_ID)
    reason: str = Field(min_length=3, max_length=300)


class DeletionOutput(ToolOutput):
    document_id: str
    document_name: str
    deleted: bool


def request_document_deletion(ctx: ToolContext, args: RequestDeletionInput) -> ToolResult:
    """Runs only after an approver accepted it; ``ctx.principal`` is then the approver."""
    doc = ctx.services.repo.get_for_tenant(ctx.principal.tenant_id, args.document_id)
    if doc is None:
        raise NotFoundError("Document not found")
    ctx.services.ingestion.delete(ctx.principal, doc.id)
    return ToolResult(output=DeletionOutput(document_id=doc.id, document_name=doc.name, deleted=True))


def preview_deletion(ctx: ToolContext, args: RequestDeletionInput) -> dict[str, str]:
    """Checked before the approval request is created, so approvers see a real target."""
    doc = _readable_doc(ctx, args.document_id)
    if not ctx.principal.is_admin and doc.owner_id != ctx.principal.user_id:
        raise ValidationFailed("You can only request deletion of documents you uploaded")
    return {"document_id": doc.id, "document_name": doc.name}


TOOLS: list[ToolSpec] = [
    ToolSpec(
        name="search_documents",
        description="Search the documents the user can access. Returns passages with ids and scores.",
        input_model=SearchDocumentsInput,
        output_model=SearchDocumentsOutput,
        permission=Permission.RAG_QUERY,
        handler=search_documents,
        referenceable=("chunk_ids", "document_ids"),
    ),
    ToolSpec(
        name="retrieve_document",
        description="Read the text of one document (first chunks) by id.",
        input_model=RetrieveDocumentInput,
        output_model=RetrieveDocumentOutput,
        permission=Permission.DOCUMENTS_READ,
        handler=retrieve_document,
    ),
    ToolSpec(
        name="summarize_sources",
        description="Write a cited summary of specific passages, given their chunk ids.",
        input_model=SummarizeSourcesInput,
        output_model=AnswerOutput,
        permission=Permission.RAG_QUERY,
        handler=summarize_sources,
    ),
    ToolSpec(
        name="compare_documents",
        description="Compare 2-4 documents on one aspect, with citations from each.",
        input_model=CompareDocumentsInput,
        output_model=CompareDocumentsOutput,
        permission=Permission.RAG_QUERY,
        handler=compare_documents,
    ),
    ToolSpec(
        name="get_document_metadata",
        description="Get a document's metadata (name, pages, upload date, owner) by id or name. No content.",
        input_model=GetDocumentMetadataInput,
        output_model=DocumentMetadataOutput,
        permission=Permission.DOCUMENTS_READ,
        handler=get_document_metadata,
        referenceable=("document_ids",),
    ),
    ToolSpec(
        name="request_document_deletion",
        description="Ask to delete a document. Needs approval by a tenant admin before anything is deleted.",
        input_model=RequestDeletionInput,
        output_model=DeletionOutput,
        permission=Permission.DOCUMENTS_WRITE,
        handler=request_document_deletion,
        risk="high",
    ),
]
