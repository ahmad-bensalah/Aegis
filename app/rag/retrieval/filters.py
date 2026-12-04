"""Post-retrieval filters.

Adapted from ``multi_faceted_filtering.py`` in NirDiamant/RAG_Techniques
(``all_rag_techniques_runnable_scripts/``, custom non-commercial license, see
THIRD_PARTY_NOTICES.md). Same four filters, applied in the same order: metadata, similarity
threshold, required keywords, diversity. Changes: they work on Aegis ``ScoredChunk``
objects, and the diversity filter reuses the vectors returned by the store instead of
re-embedding every candidate.

These filters narrow what the *user* asked for. They are not a security boundary: tenant
and document permissions are enforced earlier, inside the vector-store query.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from app.rag.models import ScoredChunk


def apply_metadata_filter(hits: list[ScoredChunk], filters: dict[str, Any] | None) -> list[ScoredChunk]:
    if not filters:
        return hits

    def _match(hit: ScoredChunk) -> bool:
        for key, expected in filters.items():
            actual = getattr(hit.chunk, key, None)
            if isinstance(expected, list):
                if actual not in expected:
                    return False
            elif actual != expected:
                return False
        return True

    return [h for h in hits if _match(h)]


def apply_similarity_threshold(hits: list[ScoredChunk], threshold: float) -> list[ScoredChunk]:
    return [h for h in hits if h.score >= threshold]


def apply_content_filter(
    hits: list[ScoredChunk], keywords: list[str] | None, require_all: bool = True
) -> list[ScoredChunk]:
    if not keywords:
        return hits
    lowered = [k.lower() for k in keywords]
    out = []
    for h in hits:
        text = h.chunk.text.lower()
        matches = [k in text for k in lowered]
        if all(matches) if require_all else any(matches):
            out.append(h)
    return out


def apply_diversity_filter(hits: list[ScoredChunk], similarity_threshold: float) -> list[ScoredChunk]:
    """Drop near-duplicates greedily, keeping the higher-ranked one. Hits without vectors are kept."""
    kept: list[ScoredChunk] = []
    kept_vectors: list[np.ndarray] = []
    for h in hits:
        if h.vector is None:
            kept.append(h)
            continue
        v = np.asarray(h.vector, dtype=np.float32)
        norm = float(np.linalg.norm(v)) or 1.0
        v = v / norm
        if any(float(v @ other) >= similarity_threshold for other in kept_vectors):
            continue
        kept.append(h)
        kept_vectors.append(v)
    return kept


def multi_faceted_filter(
    hits: list[ScoredChunk],
    *,
    metadata_filters: dict[str, Any] | None = None,
    score_threshold: float | None = None,
    required_keywords: list[str] | None = None,
    diversity_threshold: float | None = None,
) -> list[ScoredChunk]:
    out = hits
    if metadata_filters:
        out = apply_metadata_filter(out, metadata_filters)
    if score_threshold is not None and score_threshold > 0:
        out = apply_similarity_threshold(out, score_threshold)
    if required_keywords:
        out = apply_content_filter(out, required_keywords)
    if diversity_threshold is not None:
        out = apply_diversity_filter(out, diversity_threshold)
    return out
