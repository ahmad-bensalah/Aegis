"""Text analysis for keyword search and the hashing embedder.

Adapted from ``_STOP_WORDS``, ``_stem`` and ``_terms`` in Shubhamsaboo/awesome-llm-apps,
``rag_tutorials/agentic_typed_rag_pydanticai/rag.py`` (Apache-2.0, see
THIRD_PARTY_NOTICES.md). Changes: split into ``tokenize`` (unigrams, used by BM25) and
``terms`` (unigrams + bigrams, used by the hashing embedder); stop-word list trimmed.
"""

from __future__ import annotations

import itertools
import re

STOP_WORDS = frozenset(
    [
        "a",
        "about",
        "after",
        "all",
        "also",
        "an",
        "and",
        "any",
        "are",
        "as",
        "at",
        "be",
        "been",
        "before",
        "but",
        "by",
        "can",
        "could",
        "did",
        "do",
        "does",
        "for",
        "from",
        "had",
        "has",
        "have",
        "how",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "may",
        "more",
        "most",
        "no",
        "not",
        "of",
        "on",
        "or",
        "our",
        "out",
        "over",
        "so",
        "some",
        "such",
        "than",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "to",
        "too",
        "under",
        "up",
        "us",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "while",
        "who",
        "why",
        "will",
        "with",
        "would",
        "you",
        "your",
    ]
)

_TOKEN = re.compile(r"[a-z0-9]+")


def stem(token: str) -> str:
    for suffix in ("ingly", "edly", "ing", "ed", "es", "s"):
        if token.endswith(suffix) and len(token) > len(suffix) + 3:
            return token[: -len(suffix)]
    return token


def tokenize(text: str) -> list[str]:
    return [stem(t) for t in _TOKEN.findall(text.casefold()) if t not in STOP_WORDS]


def terms(text: str) -> list[str]:
    tokens = tokenize(text)
    return tokens + [f"{a}:{b}" for a, b in itertools.pairwise(tokens)]
