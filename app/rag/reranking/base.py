"""Reranker interface and the two rerankers that need no model.

Every reranker returns hits with ``score`` replaced by its own score in [0, 1] (the previous
score stays in ``scores``). A reranker score is *absolute* (how well this chunk matches the
query), which is what the "enough evidence?" gate needs; fused scores are only relative.
"""

from __future__ import annotations

import itertools
from typing import Protocol

from app.rag.models import ScoredChunk
from app.rag.retrieval.text import tokenize


class Reranker(Protocol):
    name: str

    def rerank(self, query: str, hits: list[ScoredChunk], top_n: int) -> list[ScoredChunk]: ...


def _rescored(hit: ScoredChunk, name: str, score: float) -> ScoredChunk:
    score = float(max(0.0, min(1.0, score)))
    return hit.model_copy(update={"score": score, "scores": {**hit.scores, name: round(score, 4)}})


class NoopReranker:
    name = "none"

    def rerank(self, query: str, hits: list[ScoredChunk], top_n: int) -> list[ScoredChunk]:
        return sorted(hits, key=lambda h: h.score, reverse=True)[:top_n]


class LexicalReranker:
    """Baseline: share of the query's content words (and word pairs) found in the chunk.

    No model, deterministic, fast. It cannot tell paraphrases apart, so it is the fallback,
    not the recommended reranker when a model is available.
    """

    name = "lexical"

    def __init__(self, pair_weight: float = 0.3, prior_weight: float = 0.15):
        self.pair_weight = pair_weight
        self.prior_weight = prior_weight

    def score(self, query: str, text: str) -> float:
        q = tokenize(query)
        if not q:
            return 0.0
        c = tokenize(text)
        c_set = set(c)
        unigram = len(set(q) & c_set) / len(set(q))
        q_pairs = set(itertools.pairwise(q))
        if not q_pairs:
            return unigram
        c_pairs = set(itertools.pairwise(c))
        pairs = len(q_pairs & c_pairs) / len(q_pairs)
        return (1 - self.pair_weight) * unigram + self.pair_weight * pairs

    def rerank(self, query: str, hits: list[ScoredChunk], top_n: int) -> list[ScoredChunk]:
        rescored = []
        for h in hits:
            lexical = self.score(query, f"{h.chunk.document_name} {h.chunk.text}")
            # A small share of the retrieval score breaks ties between equally covering chunks.
            combined = (1 - self.prior_weight) * lexical + self.prior_weight * h.score
            rescored.append(_rescored(h, self.name, combined))
        return sorted(rescored, key=lambda h: h.score, reverse=True)[:top_n]
