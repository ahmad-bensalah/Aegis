"""Model metadata: provider, version label and price per million tokens.

Prices are configuration, not facts baked into the code: update them when your contract or
the public price list changes. Local models (Ollama) cost 0. A model missing from the table
gets ``price_known=False`` and its cost is reported as unknown, not as zero.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from pydantic import BaseModel


class ModelInfo(BaseModel):
    name: str
    provider: str
    kind: str  # chat | embedding | rerank
    input_per_million: float = 0.0
    cached_input_per_million: float = 0.0
    output_per_million: float = 0.0
    price_known: bool = True
    notes: str = ""


_DEFAULTS: dict[str, ModelInfo] = {
    # Local models: no per-token price.
    "qwen2.5:3b": ModelInfo(name="qwen2.5:3b", provider="ollama", kind="chat"),
    "llama3.2:3b": ModelInfo(name="llama3.2:3b", provider="ollama", kind="chat"),
    "nomic-embed-text": ModelInfo(name="nomic-embed-text", provider="ollama", kind="embedding"),
    "hashing-768": ModelInfo(
        name="hashing-768", provider="local", kind="embedding", notes="offline test embedder"
    ),
    "cross-encoder/ms-marco-MiniLM-L-6-v2": ModelInfo(
        name="cross-encoder/ms-marco-MiniLM-L-6-v2", provider="local", kind="rerank"
    ),
}


class ModelRegistry:
    """Looks up model info. Extra entries can be loaded from ``AEGIS_MODEL_PRICES`` (a JSON file)."""

    def __init__(self, extra: dict[str, ModelInfo] | None = None):
        self._models = dict(_DEFAULTS)
        path = os.environ.get("AEGIS_MODEL_PRICES")
        if path and Path(path).is_file():
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            for name, info in data.items():
                self._models[name] = ModelInfo(name=name, **info)
        if extra:
            self._models.update(extra)

    def get(self, name: str, provider: str = "unknown", kind: str = "chat") -> ModelInfo:
        if name in self._models:
            return self._models[name]
        free = provider in {"ollama", "local", "none"}
        return ModelInfo(name=name, provider=provider, kind=kind, price_known=free)

    def all(self) -> list[ModelInfo]:
        return list(self._models.values())


registry = ModelRegistry()
