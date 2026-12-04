"""ChromaDB vector store (local default).

Each tenant gets its own collection, so tenants are separated physically as well as by the
document-id filter. Embeddings are computed by Aegis and passed in; Chroma's built-in
embedding function is never used.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from app.rag.models import ChunkRecord
from app.rag.retrieval.vector_store import VectorHit, cosine_to_similarity


class ChromaVectorStore:
    name = "chroma"
    supports_native_hybrid = False

    def __init__(self, path: Path):
        import chromadb

        path.mkdir(parents=True, exist_ok=True)
        self._client = chromadb.PersistentClient(path=str(path))

    @staticmethod
    def collection_name(tenant_id: str) -> str:
        return "aegis_" + hashlib.sha256(tenant_id.encode("utf-8")).hexdigest()[:24]

    def _collection(self, tenant_id: str) -> Any:
        return self._client.get_or_create_collection(
            name=self.collection_name(tenant_id),
            embedding_function=None,
            configuration={"hnsw": {"space": "cosine"}},
            metadata={"tenant_id": tenant_id},
        )

    def upsert(self, tenant_id: str, chunks: list[ChunkRecord], vectors: list[list[float]]) -> None:
        if not chunks:
            return
        metadatas: list[dict[str, Any]] = []
        for c in chunks:
            meta: dict[str, Any] = {
                "tenant_id": tenant_id,
                "document_id": c.document_id,
                "document_name": c.document_name,
                "chunk_index": c.chunk_index,
            }
            if c.page_number is not None:  # Chroma rejects None metadata values
                meta["page_number"] = c.page_number
            metadatas.append(meta)
        self._collection(tenant_id).upsert(
            ids=[c.chunk_id for c in chunks],
            embeddings=vectors,
            metadatas=metadatas,
            documents=[c.text for c in chunks],
        )

    def delete_document(self, tenant_id: str, document_id: str) -> None:
        self._collection(tenant_id).delete(where={"document_id": document_id})

    def query(
        self, tenant_id: str, vector: list[float], *, k: int, document_ids: list[str], text: str | None = None
    ) -> list[VectorHit]:
        if not document_ids:
            return []
        collection = self._collection(tenant_id)
        count = collection.count()
        if count == 0:
            return []
        where: dict[str, Any] = (
            {"document_id": document_ids[0]}
            if len(document_ids) == 1
            else {"document_id": {"$in": document_ids}}
        )
        result = collection.query(
            query_embeddings=[vector],
            n_results=min(k, count),
            where=where,
            include=["distances", "metadatas", "embeddings"],
        )
        ids = result.get("ids", [[]])[0]
        distances = result.get("distances", [[]])[0]
        metadatas = result.get("metadatas", [[]])[0]
        embeddings = result.get("embeddings")
        vectors = embeddings[0] if embeddings is not None and len(embeddings) else [None] * len(ids)
        hits = []
        for cid, dist, meta, vec in zip(ids, distances, metadatas, vectors, strict=False):
            # Defence in depth: never trust the filter alone.
            if meta.get("tenant_id") != tenant_id or meta.get("document_id") not in document_ids:
                continue
            hits.append(
                VectorHit(
                    chunk_id=cid,
                    document_id=str(meta["document_id"]),
                    score=cosine_to_similarity(float(dist)),
                    vector=[float(x) for x in vec] if vec is not None else None,
                )
            )
        return hits

    def healthy(self) -> bool:
        try:
            self._client.heartbeat()
            return True
        except Exception:
            return False
