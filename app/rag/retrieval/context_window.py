"""Context window enrichment: show the model the chunks around each hit.

Adapted from ``retrieve_with_context_overlap`` in NirDiamant/RAG_Techniques,
``all_rag_techniques_runnable_scripts/context_enrichment_window_around_chunk.py`` (custom
non-commercial license, see THIRD_PARTY_NOTICES.md). Same neighbour range and the same
overlap trimming when neighbours are joined. Changes: neighbours are fetched by
``(document_id, chunk_index)`` from the database (the original scanned the whole FAISS
index for every neighbour), and overlap is trimmed in words because Aegis chunks overlap
in words, not characters. Two hits from the same document never repeat a neighbour.
"""

from __future__ import annotations

from app.rag.models import ScoredChunk
from app.storage.repositories import DocumentRepository


def join_with_overlap(texts: list[str], overlap_words: int) -> str:
    if not texts:
        return ""
    words = texts[0].split()
    for nxt in texts[1:]:
        words.extend(nxt.split()[overlap_words:])
    return " ".join(words)


def enrich_with_neighbors(
    hits: list[ScoredChunk],
    repo: DocumentRepository,
    tenant_id: str,
    *,
    neighbors: int,
    overlap_words: int,
) -> list[ScoredChunk]:
    if neighbors <= 0 or not hits:
        return hits
    used: dict[str, set[int]] = {}
    out = []
    for hit in hits:
        c = hit.chunk
        start, end = max(0, c.chunk_index - neighbors), c.chunk_index + neighbors
        taken = used.setdefault(c.document_id, set())
        window = [
            n
            for n in repo.document_chunks(tenant_id, c.document_id, start=start, end=end)
            if n.chunk_index == c.chunk_index or n.chunk_index not in taken
        ]
        taken.update(n.chunk_index for n in window)
        if len(window) <= 1:
            out.append(hit)
            continue
        # Only join neighbours on the same page as the hit (when pages are known), so page
        # references in citations stay correct.
        if c.page_number is not None:
            window = [n for n in window if n.page_number == c.page_number]
        text = join_with_overlap([n.text for n in window], overlap_words)
        out.append(hit.model_copy(update={"chunk": c.model_copy(update={"text": text})}))
    return out
