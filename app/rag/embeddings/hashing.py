"""Offline hashing embedder.

Adapted from ``HashingEmbeddingBackend`` in Shubhamsaboo/awesome-llm-apps,
``rag_tutorials/agentic_typed_rag_pydanticai/rag.py`` (Apache-2.0, see
THIRD_PARTY_NOTICES.md). Changes: synchronous API, shares Aegis' tokenizer.

This is a feature-hashing bag of terms, not a semantic model. It finds passages that share
words (and word pairs) with the query and nothing more. Aegis uses it for tests, CI and
fully offline runs; it is never selected silently (``AEGIS_EMBEDDINGS__PROVIDER=hashing``).
"""

from __future__ import annotations

import hashlib
import math

from app.rag.retrieval.text import terms


class HashingEmbeddings:
    def __init__(self, dimensions: int = 768):
        if dimensions < 64:
            raise ValueError("dimensions must be at least 64")
        self.dimensions = dimensions
        self.name = f"hashing-{dimensions}"

    def _embed(self, text: str) -> list[float]:
        vector = [0.0] * self.dimensions
        for term in terms(text):
            digest = hashlib.blake2b(term.encode("utf-8"), digest_size=8).digest()
            position = int.from_bytes(digest, "big") % self.dimensions
            vector[position] += 1.0 if digest[0] & 1 else -1.0
        norm = math.sqrt(sum(v * v for v in vector))
        return [v / norm for v in vector] if norm else vector

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._embed(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._embed(text)
