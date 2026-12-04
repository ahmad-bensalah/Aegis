"""Vector store interface and the in-memory implementation.

Contract shared by all stores:

* ``query`` must receive the list of document ids the caller may read and must only return
  chunks from those documents. An empty list returns nothing (no "match all" shortcut).
* Scores are similarities in [0, 1], higher is better.
"""

from __future__ import annotations

import threading
from typing import Protocol

import numpy as np
from pydantic import BaseModel

from app.rag.models import ChunkRecord


class VectorHit(BaseModel):
    chunk_id: str
    document_id: str
    score: float
    vector: list[float] | None = None
    # Set by stores that do keyword + vector search natively (Azure AI Search).
    native_hybrid: bool = False


class VectorStore(Protocol):
    name: str
    supports_native_hybrid: bool

    def upsert(self, tenant_id: str, chunks: list[ChunkRecord], vectors: list[list[float]]) -> None: ...

    def delete_document(self, tenant_id: str, document_id: str) -> None: ...

    def query(
        self,
        tenant_id: str,
        vector: list[float],
        *,
        k: int,
        document_ids: list[str],
        text: str | None = None,
    ) -> list[VectorHit]: ...

    def healthy(self) -> bool: ...


def cosine_to_similarity(distance: float) -> float:
    """Chroma's cosine distance is ``1 - cos``. Map to [0, 1], clipping negative cosine to 0."""
    return float(min(1.0, max(0.0, 1.0 - distance)))


class InMemoryVectorStore:
    """NumPy cosine search. For tests and tiny demos; data is lost on restart."""

    name = "memory"
    supports_native_hybrid = False

    def __init__(self) -> None:
        self._data: dict[str, dict[str, tuple[str, np.ndarray]]] = {}
        self._lock = threading.Lock()

    def upsert(self, tenant_id: str, chunks: list[ChunkRecord], vectors: list[list[float]]) -> None:
        with self._lock:
            space = self._data.setdefault(tenant_id, {})
            for chunk, vec in zip(chunks, vectors, strict=True):
                arr = np.asarray(vec, dtype=np.float32)
                norm = float(np.linalg.norm(arr)) or 1.0
                space[chunk.chunk_id] = (chunk.document_id, arr / norm)

    def delete_document(self, tenant_id: str, document_id: str) -> None:
        with self._lock:
            space = self._data.get(tenant_id, {})
            for cid in [c for c, (d, _) in space.items() if d == document_id]:
                del space[cid]

    def query(
        self, tenant_id: str, vector: list[float], *, k: int, document_ids: list[str], text: str | None = None
    ) -> list[VectorHit]:
        if not document_ids:
            return []
        allowed = set(document_ids)
        q = np.asarray(vector, dtype=np.float32)
        q = q / (float(np.linalg.norm(q)) or 1.0)
        with self._lock:
            items = [(cid, d, v) for cid, (d, v) in self._data.get(tenant_id, {}).items() if d in allowed]
        if not items:
            return []
        matrix = np.stack([v for _, _, v in items])
        sims = matrix @ q
        order = np.argsort(-sims)[:k]
        return [
            VectorHit(
                chunk_id=items[i][0],
                document_id=items[i][1],
                score=float(max(0.0, min(1.0, sims[i]))),
                vector=items[i][2].tolist(),
            )
            for i in order
        ]

    def healthy(self) -> bool:
        return True
