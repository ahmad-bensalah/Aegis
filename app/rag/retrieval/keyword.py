"""BM25 keyword search, one index per tenant.

The index is built from chunks in the database on first use and rebuilt after a document is
added or deleted. Building is O(chunks in the tenant), fine for thousands of chunks; for
large corpora use Azure AI Search, which does BM25 server-side.

The analyser is ``text.tokenize`` (stop words, light stemming) rather than the
``text.split()`` used in RAG_Techniques' ``create_bm25_index``, so "policies" matches "policy".
"""

from __future__ import annotations

import threading

import numpy as np
from rank_bm25 import BM25Okapi

from app.rag.retrieval.text import tokenize
from app.storage.repositories import DocumentRepository


class _TenantIndex:
    def __init__(self, chunk_ids: list[str], doc_ids: list[str], corpus: list[list[str]]):
        self.chunk_ids = chunk_ids
        self.doc_ids = doc_ids
        self.bm25 = BM25Okapi(corpus) if corpus else None


class BM25KeywordIndex:
    def __init__(self, repo: DocumentRepository):
        self.repo = repo
        self._indexes: dict[str, _TenantIndex] = {}
        self._lock = threading.Lock()

    def invalidate(self, tenant_id: str) -> None:
        with self._lock:
            self._indexes.pop(tenant_id, None)

    def _index(self, tenant_id: str) -> _TenantIndex:
        with self._lock:
            idx = self._indexes.get(tenant_id)
        if idx is not None:
            return idx
        chunks = self.repo.chunks_for_tenant(tenant_id)
        corpus = [tokenize(f"{c.document_name} {c.text}") or ["_"] for c in chunks]
        idx = _TenantIndex([c.chunk_id for c in chunks], [c.document_id for c in chunks], corpus)
        with self._lock:
            self._indexes[tenant_id] = idx
        return idx

    def search(
        self, tenant_id: str, query: str, *, k: int, document_ids: list[str]
    ) -> list[tuple[str, str, float]]:
        """Return (chunk_id, document_id, raw_bm25_score) for the best k chunks in allowed documents."""
        if not document_ids:
            return []
        tokens = tokenize(query)
        idx = self._index(tenant_id)
        if idx.bm25 is None or not tokens:
            return []
        allowed = set(document_ids)
        scores = np.asarray(idx.bm25.get_scores(tokens))
        mask = np.array([d in allowed for d in idx.doc_ids], dtype=bool)
        if not mask.any():
            return []
        scores = np.where(mask, scores, -np.inf)
        order = np.argsort(-scores)[:k]
        return [
            (idx.chunk_ids[i], idx.doc_ids[i], float(scores[i]))
            for i in order
            if np.isfinite(scores[i]) and scores[i] > 0
        ]
