"""Deterministic retrieval metrics at document level.

Retrieved chunks are mapped to their document, deduplicated in rank order, and compared
with the case's ``relevant_documents``. Chunk-level labels would be finer but are brittle:
they change whenever chunking settings change.

All functions return values in [0, 1]. A case with no relevant documents (a "no answer"
question) is excluded from these averages: recall is undefined there.
"""

from __future__ import annotations

import math
from collections.abc import Sequence


def dedupe(ranked: Sequence[str]) -> list[str]:
    return list(dict.fromkeys(ranked))


def recall_at_k(ranked: Sequence[str], relevant: set[str], k: int) -> float:
    if not relevant:
        raise ValueError("recall is undefined without relevant items")
    return len(set(dedupe(ranked)[:k]) & relevant) / len(relevant)


def precision_at_k(ranked: Sequence[str], relevant: set[str], k: int) -> float:
    top = dedupe(ranked)[:k]
    if not top:
        return 0.0
    return sum(1 for d in top if d in relevant) / len(top)


def reciprocal_rank(ranked: Sequence[str], relevant: set[str]) -> float:
    for i, d in enumerate(dedupe(ranked), start=1):
        if d in relevant:
            return 1.0 / i
    return 0.0


def hit_rate_at_k(ranked: Sequence[str], relevant: set[str], k: int) -> float:
    return 1.0 if set(dedupe(ranked)[:k]) & relevant else 0.0


def ndcg_at_k(ranked: Sequence[str], relevant: set[str], k: int) -> float:
    top = dedupe(ranked)[:k]
    dcg = sum(1.0 / math.log2(i + 1) for i, d in enumerate(top, start=1) if d in relevant)
    ideal = sum(1.0 / math.log2(i + 1) for i in range(1, min(len(relevant), k) + 1))
    return dcg / ideal if ideal else 0.0
