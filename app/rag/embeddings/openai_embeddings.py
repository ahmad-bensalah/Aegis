"""Embeddings through an OpenAI-compatible endpoint (Ollama, OpenAI, Azure OpenAI)."""

from __future__ import annotations

import time

import openai

from app.core.exceptions import ProviderError
from app.llmops.cost_tracking import LedgerRow, Usage, estimate_cost, ledger
from app.llmops.latency import latency
from app.llmops.tracing import span


class OpenAIEmbeddings:
    def __init__(
        self, client: openai.OpenAI, model: str, provider: str, *, dimensions: int, batch_size: int = 32
    ):
        self.client = client
        self.model = model
        self.provider = provider
        self.dimensions = dimensions
        self.batch_size = batch_size
        self.name = f"{provider}:{model}"

    def _embed(self, texts: list[str], operation: str) -> list[list[float]]:
        vectors: list[list[float]] = []
        for i in range(0, len(texts), self.batch_size):
            batch = texts[i : i + self.batch_size]
            start = time.perf_counter()
            with span(
                "embeddings.create",
                **{"llm.provider": self.provider, "llm.model": self.model, "batch": len(batch)},
            ):
                try:
                    resp = self.client.embeddings.create(model=self.model, input=batch)
                except openai.APIError as exc:
                    raise ProviderError(
                        f"{self.provider} embedding call failed ({type(exc).__name__})"
                    ) from exc
            elapsed = (time.perf_counter() - start) * 1000
            usage = Usage(input_tokens=getattr(resp.usage, "prompt_tokens", 0) or 0)
            latency.observe(f"embeddings.{operation}", elapsed)
            ledger.record(
                LedgerRow(
                    operation=f"embed_{operation}",
                    model=self.model,
                    provider=self.provider,
                    usage=usage,
                    latency_ms=round(elapsed, 2),
                    cost_usd=estimate_cost(self.model, self.provider, usage),
                )
            )
            batch_vectors = [list(d.embedding) for d in sorted(resp.data, key=lambda d: d.index)]
            if batch_vectors and len(batch_vectors[0]) != self.dimensions:
                raise ProviderError(
                    f"Embedding model returned {len(batch_vectors[0])} dimensions, "
                    f"but AEGIS_EMBEDDINGS__DIMENSIONS is {self.dimensions}"
                )
            vectors.extend(batch_vectors)
        return vectors

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return self._embed(texts, "documents") if texts else []

    def embed_query(self, text: str) -> list[float]:
        return self._embed([text], "query")[0]
