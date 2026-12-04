"""Result fusion for hybrid search.

``weighted_fusion`` is adapted from ``fusion_retrieval`` in NirDiamant/RAG_Techniques,
``all_rag_techniques_runnable_scripts/fusion_retrieval.py`` (custom non-commercial license,
see THIRD_PARTY_NOTICES.md). It keeps the original idea: min-max normalise vector and BM25
scores, then combine them as ``alpha * vector + (1 - alpha) * bm25``.

Changes, including two fixes:

* The original builds three lists (all documents, BM25 scores, vector results) in three
  different orders and adds them position by position, so a score can be attributed to the
  wrong chunk. Here every score is keyed by ``chunk_id``.
* The original divides by ``max - min`` without a guard; equal scores (for example a single
  candidate) divide by zero. Here equal positive scores normalise to 1.0, all-zero to 0.0.
* It works on candidate sets from both retrievers instead of scoring the whole corpus.

``rrf_fusion`` (Reciprocal Rank Fusion, Cormack et al. 2009) is added as a rank-based
alternative that needs no score normalisation.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence


def min_max(scores: Mapping[str, float]) -> dict[str, float]:
    if not scores:
        return {}
    lo, hi = min(scores.values()), max(scores.values())
    if hi == lo:
        return {k: (1.0 if hi > 0 else 0.0) for k in scores}
    return {k: (v - lo) / (hi - lo) for k, v in scores.items()}


def weighted_fusion(
    vector_scores: Mapping[str, float], keyword_scores: Mapping[str, float], alpha: float
) -> dict[str, float]:
    """Combine two score maps. A chunk missing from one retriever gets 0 for that part."""
    if not 0.0 <= alpha <= 1.0:
        raise ValueError("alpha must be between 0 and 1")
    v = min_max(vector_scores)
    b = min_max(keyword_scores)
    ids = set(v) | set(b)
    return {cid: alpha * v.get(cid, 0.0) + (1.0 - alpha) * b.get(cid, 0.0) for cid in ids}


def rrf_fusion(rankings: Sequence[Sequence[str]], k: int = 60) -> dict[str, float]:
    """Reciprocal Rank Fusion, rescaled to [0, 1] (1.0 = ranked first by every list)."""
    if not rankings:
        return {}
    raw: dict[str, float] = {}
    for ranking in rankings:
        for rank, cid in enumerate(ranking, start=1):
            raw[cid] = raw.get(cid, 0.0) + 1.0 / (k + rank)
    best_possible = len(rankings) / (k + 1)
    return {cid: score / best_possible for cid, score in raw.items()}


def ranked(scores: Mapping[str, float]) -> list[str]:
    return [cid for cid, _ in sorted(scores.items(), key=lambda kv: kv[1], reverse=True)]
