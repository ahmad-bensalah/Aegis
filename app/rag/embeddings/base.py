"""Embedding provider interface."""

from __future__ import annotations

from typing import Protocol


class EmbeddingProvider(Protocol):
    #: Identifier stored with each document, so a model change can be detected.
    name: str
    dimensions: int

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...
