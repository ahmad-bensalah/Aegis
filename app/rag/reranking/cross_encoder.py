"""Cross-encoder reranker (local model).

Adapted from ``CrossEncoderRetriever`` in NirDiamant/RAG_Techniques,
``all_rag_techniques_runnable_scripts/reranking.py`` (custom non-commercial license, see
THIRD_PARTY_NOTICES.md): score ``(query, passage)`` pairs with a cross-encoder and keep the
top n. Changes: the model loads lazily and once per process; raw logits go through a
sigmoid so scores are in [0, 1]; a missing optional dependency is a clear configuration error.

Needs ``pip install '.[local-rerank]'`` (pulls in PyTorch). On first use the model
(~90 MB for the default) is downloaded from the Hugging Face hub.
"""

from __future__ import annotations

import math
import threading
from typing import Any

from app.core.exceptions import ConfigurationError
from app.llmops.latency import timed
from app.rag.models import ScoredChunk
from app.rag.reranking.base import _rescored

_models: dict[str, Any] = {}
_lock = threading.Lock()


def _load(model_name: str) -> Any:
    with _lock:
        if model_name not in _models:
            try:
                from sentence_transformers import CrossEncoder
            except ImportError as exc:
                raise ConfigurationError(
                    "Reranker 'cross_encoder' needs the local-rerank extra: pip install '.[local-rerank]'"
                ) from exc
            _models[model_name] = CrossEncoder(model_name)
        return _models[model_name]


class CrossEncoderReranker:
    name = "cross_encoder"

    def __init__(self, model_name: str):
        self.model_name = model_name

    def rerank(self, query: str, hits: list[ScoredChunk], top_n: int) -> list[ScoredChunk]:
        if not hits:
            return []
        model = _load(self.model_name)
        pairs = [[query, h.chunk.text] for h in hits]
        with timed("rerank.cross_encoder"):
            logits = model.predict(pairs)
        rescored = [
            _rescored(h, self.name, 1.0 / (1.0 + math.exp(-float(s))))
            for h, s in zip(hits, logits, strict=True)
        ]
        return sorted(rescored, key=lambda h: h.score, reverse=True)[:top_n]
