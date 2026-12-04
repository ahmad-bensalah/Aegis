"""Query rewriting, step-back queries, decomposition and multi-query generation.

The three prompts are adapted from ``RAGQueryProcessor`` in NirDiamant/RAG_Techniques,
``all_rag_techniques_runnable_scripts/query_transformations.py`` (custom non-commercial
license, see THIRD_PARTY_NOTICES.md). Changes: answers come back as JSON validated by
Pydantic instead of free text split on newlines; a failed call returns the original query
(retrieval should degrade, not fail); generated queries are length-capped and de-duplicated.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.core.exceptions import ProviderError
from app.llm.base import ChatMessage, LLMProvider, structured_call

REWRITE_PROMPT = (
    "You are an AI assistant tasked with reformulating user queries to improve retrieval in a RAG "
    "system. Given the original query, rewrite it to be more specific, detailed, and likely to "
    "retrieve relevant information. Keep names, numbers and quoted terms exactly as written. "
    'Reply as JSON: {"query": "..."}'
)
STEP_BACK_PROMPT = (
    "You are an AI assistant tasked with generating broader, more general queries to improve "
    "context retrieval in a RAG system. Given the original query, generate a step-back query that "
    'is more general and can help retrieve relevant background information. Reply as JSON: {"query": "..."}'
)
DECOMPOSE_PROMPT = (
    "You are an AI assistant tasked with breaking down complex queries into simpler sub-queries for a "
    "RAG system. Given the original query, decompose it into 2-4 simpler sub-queries that, when "
    "answered together, would provide a comprehensive response to the original query. If the query "
    'is already simple, return it alone. Reply as JSON: {"queries": ["...", "..."]}'
)
MULTI_QUERY_PROMPT = (
    "Write {n} different search queries that would find passages answering the user's question. "
    "Use different wording and synonyms; keep names and numbers unchanged. "
    'Reply as JSON: {{"queries": ["...", "..."]}}'
)

MAX_QUERY_CHARS = 300


class SingleQuery(BaseModel):
    query: str = Field(min_length=1, max_length=1000)


class QueryList(BaseModel):
    queries: list[str] = Field(min_length=1, max_length=8)


def _clean(queries: list[str], original: str) -> list[str]:
    seen = {original.strip().lower()}
    out = []
    for q in queries:
        q = " ".join(q.split())[:MAX_QUERY_CHARS]
        if q and q.lower() not in seen:
            seen.add(q.lower())
            out.append(q)
    return out


class QueryTransformer:
    def __init__(self, llm: LLMProvider):
        self.llm = llm

    def _single(self, system: str, query: str, operation: str) -> str | None:
        try:
            result, _ = structured_call(
                self.llm,
                [
                    ChatMessage(role="system", content=system),
                    ChatMessage(role="user", content=f"Original query: {query}"),
                ],
                SingleQuery,
                operation=operation,
                max_tokens=150,
            )
        except ProviderError:
            return None
        cleaned = _clean([result.query], query)
        return cleaned[0] if cleaned else None

    def _list(self, system: str, query: str, operation: str, limit: int) -> list[str]:
        try:
            result, _ = structured_call(
                self.llm,
                [
                    ChatMessage(role="system", content=system),
                    ChatMessage(role="user", content=f"Original query: {query}"),
                ],
                QueryList,
                operation=operation,
                max_tokens=300,
            )
        except ProviderError:
            return []
        return _clean(result.queries, query)[:limit]

    def rewrite(self, query: str) -> str | None:
        return self._single(REWRITE_PROMPT, query, "query_rewrite")

    def step_back(self, query: str) -> str | None:
        return self._single(STEP_BACK_PROMPT, query, "query_step_back")

    def decompose(self, query: str, limit: int = 4) -> list[str]:
        return self._list(DECOMPOSE_PROMPT, query, "query_decompose", limit)

    def multi_query(self, query: str, n: int = 3) -> list[str]:
        return self._list(MULTI_QUERY_PROMPT.format(n=n), query, "multi_query", n)
