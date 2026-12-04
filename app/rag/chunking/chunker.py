"""Word-window chunking that keeps page numbers.

``chunk_words`` is adapted from ``chunk_text`` in Shubhamsaboo/awesome-llm-apps,
``rag_tutorials/agentic_typed_rag_pydanticai/rag.py`` (Apache-2.0, see
THIRD_PARTY_NOTICES.md). Changes: chunks are built per page so each one knows where it came
from, and ids are stable (``<document_id>:<index>``) so re-ingesting a document replaces its
chunks instead of duplicating them.
"""

from __future__ import annotations

from pydantic import BaseModel

from app.rag.ingestion.extractors import ExtractedDocument


class TextChunk(BaseModel):
    chunk_id: str
    chunk_index: int
    page_number: int | None
    text: str
    word_count: int


def chunk_words(text: str, chunk_size: int, overlap: int) -> list[str]:
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")
    if overlap < 0 or overlap >= chunk_size:
        raise ValueError("overlap must be non-negative and smaller than chunk_size")
    words = text.split()
    if not words:
        return []
    chunks: list[str] = []
    step = chunk_size - overlap
    for start in range(0, len(words), step):
        window = words[start : start + chunk_size]
        if not window:
            break
        chunks.append(" ".join(window))
        if start + chunk_size >= len(words):
            break
    return chunks


def chunk_document(
    document_id: str, doc: ExtractedDocument, chunk_size: int, overlap: int
) -> list[TextChunk]:
    out: list[TextChunk] = []
    for page in doc.pages:
        for piece in chunk_words(page.text, chunk_size, overlap):
            index = len(out)
            out.append(
                TextChunk(
                    chunk_id=f"{document_id}:{index:04d}",
                    chunk_index=index,
                    page_number=page.page_number,
                    text=piece,
                    word_count=len(piece.split()),
                )
            )
    return out
