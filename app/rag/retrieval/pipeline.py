"""The retrieval pipeline.

Order of operations for one request::

    readable document ids (authorization)  ->  optional user document filters
    -> queries: original [+ rewrite] [+ multi-query variants]           (LLM, optional)
    -> per query: vector search [+ BM25] -> fusion                      (hybrid, optional)
    -> merge queries (best score per chunk)
    -> filters: page/metadata, threshold, keywords, diversity
    -> rerank -> context window -> injection redaction -> top_k

Authorization happens first and inside the stores: the list of readable document ids is
passed into every vector and keyword query. Nothing later can widen it.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from app.core.config import RerankerName, RetrievalSettings, Settings
from app.llm.base import LLMProvider
from app.llmops.latency import timed
from app.llmops.tracing import span
from app.rag.embeddings.base import EmbeddingProvider
from app.rag.models import DocumentRecord, RetrievalTrace, ScoredChunk
from app.rag.query.transformations import QueryTransformer
from app.rag.reranking.base import LexicalReranker, NoopReranker, Reranker
from app.rag.retrieval.context_window import enrich_with_neighbors
from app.rag.retrieval.filters import multi_faceted_filter
from app.rag.retrieval.fusion import ranked, rrf_fusion, weighted_fusion
from app.rag.retrieval.keyword import BM25KeywordIndex
from app.rag.retrieval.vector_store import VectorStore
from app.security.input_validation import validate_metadata_filters
from app.security.principal import Principal
from app.security.prompt_injection import PromptInjectionDetector
from app.storage.repositories import DocumentRepository

DOCUMENT_LEVEL_FILTERS = {"document_id", "document_name", "source", "content_type", "tags"}


class RetrievalOptions(BaseModel):
    """Per-request overrides. ``None`` means "use the configured default"."""

    top_k: int | None = Field(default=None, ge=1, le=50)
    hybrid: bool | None = None
    fusion: str | None = Field(default=None, pattern="^(weighted|rrf)$")
    alpha: float | None = Field(default=None, ge=0.0, le=1.0)
    reranker: RerankerName | None = None
    rerank_top_n: int | None = Field(default=None, ge=1, le=50)
    query_rewrite: bool | None = None
    multi_query: bool | None = None
    similarity_threshold: float | None = Field(default=None, ge=0.0, le=1.0)
    min_evidence_score: float | None = Field(default=None, ge=0.0, le=1.0)
    context_window_neighbors: int | None = Field(default=None, ge=0, le=3)
    relative_score_cutoff: float | None = Field(default=None, ge=0.0, le=1.0)
    required_keywords: list[str] | None = Field(default=None, max_length=10)

    def merged(self, base: RetrievalSettings) -> RetrievalSettings:
        updates = {k: v for k, v in self.model_dump(exclude={"required_keywords"}).items() if v is not None}
        return base.model_copy(update=updates)


def _doc_matches(doc: DocumentRecord, filters: dict[str, Any]) -> bool:
    for key, expected in filters.items():
        if key not in DOCUMENT_LEVEL_FILTERS:
            continue
        actual: Any = (
            doc.id if key == "document_id" else getattr(doc, "name" if key == "document_name" else key)
        )
        if key == "tags":
            wanted = expected if isinstance(expected, list) else [expected]
            if not set(wanted) & set(actual or []):
                return False
        elif isinstance(expected, list):
            if actual not in expected:
                return False
        elif actual != expected:
            return False
    return True


class RetrievalPipeline:
    def __init__(
        self,
        settings: Settings,
        repo: DocumentRepository,
        store: VectorStore,
        keyword_index: BM25KeywordIndex,
        embeddings: EmbeddingProvider,
        llm: LLMProvider | None,
    ):
        self.settings = settings
        self.repo = repo
        self.store = store
        self.keyword_index = keyword_index
        self.embeddings = embeddings
        self.llm = llm
        self.detector = PromptInjectionDetector()
        self._rerankers: dict[str, Reranker] = {}

    # ------------------------------------------------------------------------------------
    def reranker(self, name: str) -> Reranker:
        if name not in self._rerankers:
            if name == "lexical":
                self._rerankers[name] = LexicalReranker()
            elif name == "cross_encoder":
                from app.rag.reranking.cross_encoder import CrossEncoderReranker

                self._rerankers[name] = CrossEncoderReranker(self.settings.retrieval.cross_encoder_model)
            elif name == "llm":
                if self.llm is None:
                    return LexicalReranker()  # explicit fallback; reported in the trace
                from app.rag.reranking.llm import LLMReranker

                self._rerankers[name] = LLMReranker(self.llm)
            else:
                self._rerankers[name] = NoopReranker()
        return self._rerankers[name]

    def allowed_document_ids(self, principal: Principal, filters: dict[str, Any]) -> list[str]:
        doc_filters = {k: v for k, v in filters.items() if k in DOCUMENT_LEVEL_FILTERS}
        if not doc_filters:
            return self.repo.readable_ids(principal)
        docs = self.repo.list_readable(principal, limit=100_000)
        return [d.id for d in docs if _doc_matches(d, doc_filters)]

    def _expand_queries(self, query: str, cfg: RetrievalSettings, trace: dict[str, Any]) -> list[str]:
        queries = [query]
        if self.llm is None or not (cfg.query_rewrite or cfg.multi_query):
            if cfg.query_rewrite or cfg.multi_query:
                trace["query_expansion"] = "skipped: no LLM configured"
            return queries
        transformer = QueryTransformer(self.llm)
        if cfg.query_rewrite and (rewritten := transformer.rewrite(query)):
            queries.append(rewritten)
        if cfg.multi_query:
            queries.extend(transformer.multi_query(query, cfg.multi_query_count))
        return list(dict.fromkeys(queries))

    def _search_one(
        self, principal: Principal, q: str, ids: list[str], cfg: RetrievalSettings, timings: dict[str, float]
    ) -> tuple[dict[str, float], dict[str, dict[str, float]], dict[str, list[float] | None]]:
        with timed("retrieval.embed_query", timings):
            qvec = self.embeddings.embed_query(q)
        native = self.store.supports_native_hybrid and cfg.hybrid
        with timed("retrieval.vector", timings):
            vhits = self.store.query(
                principal.tenant_id, qvec, k=cfg.candidate_k, document_ids=ids, text=q if native else None
            )
        vec_scores = {h.chunk_id: h.score for h in vhits}
        vectors = {h.chunk_id: h.vector for h in vhits}
        parts: dict[str, dict[str, float]] = {cid: {"vector": round(s, 4)} for cid, s in vec_scores.items()}

        if not cfg.hybrid or native:
            return vec_scores, parts, vectors

        with timed("retrieval.keyword", timings):
            khits = self.keyword_index.search(principal.tenant_id, q, k=cfg.candidate_k, document_ids=ids)
        kw_scores = {cid: s for cid, _, s in khits}
        for cid, s in kw_scores.items():
            parts.setdefault(cid, {})["bm25"] = round(s, 4)
        with timed("retrieval.fusion", timings):
            if cfg.fusion == "rrf":
                fused = rrf_fusion([ranked(vec_scores), ranked(kw_scores)], k=cfg.rrf_k)
            else:
                fused = weighted_fusion(vec_scores, kw_scores, cfg.alpha)
        for cid, s in fused.items():
            parts.setdefault(cid, {})["fused"] = round(s, 4)
        return fused, parts, vectors

    # ------------------------------------------------------------------------------------
    def retrieve(
        self,
        principal: Principal,
        query: str,
        *,
        options: RetrievalOptions | None = None,
        filters: dict[str, Any] | None = None,
    ) -> tuple[list[ScoredChunk], RetrievalTrace]:
        options = options or RetrievalOptions()
        cfg = options.merged(self.settings.retrieval)
        filters = validate_metadata_filters(filters)
        timings: dict[str, float] = {}
        strategy: dict[str, Any] = {
            "vector_store": self.store.name,
            "hybrid": cfg.hybrid,
            "fusion": "native"
            if self.store.supports_native_hybrid and cfg.hybrid
            else (cfg.fusion if cfg.hybrid else "none"),
            "alpha": cfg.alpha,
            "reranker": cfg.reranker,
            "top_k": cfg.top_k,
            "embedding_model": self.embeddings.name,
        }

        with span("rag.retrieve", tenant=principal.tenant_id, hybrid=cfg.hybrid, reranker=cfg.reranker) as s:
            with timed("retrieval.authorize", timings):
                ids = self.allowed_document_ids(principal, filters)
            queries = self._expand_queries(query, cfg, strategy)
            trace = RetrievalTrace(
                original_query=query, queries=queries, strategy=strategy, timings_ms=timings
            )
            # Pydantic copies the dict on validation: keep writing into the trace's own copy.
            timings = trace.timings_ms
            if not ids:
                s.set_attribute("rag.returned", 0)
                return [], trace

            best: dict[str, float] = {}
            parts: dict[str, dict[str, float]] = {}
            vectors: dict[str, list[float] | None] = {}
            for q in queries:
                scores, p, vecs = self._search_one(principal, q, ids, cfg, timings)
                for cid, sc in scores.items():
                    if sc > best.get(cid, -1.0):
                        best[cid] = sc
                        parts[cid] = p.get(cid, {})
                vectors.update({k: v for k, v in vecs.items() if v is not None})

            ordered = ranked(best)[: cfg.candidate_k]
            allowed = set(ids)
            records = [
                c for c in self.repo.chunks_by_ids(principal.tenant_id, ordered) if c.document_id in allowed
            ]
            hits = [
                ScoredChunk(
                    chunk=c,
                    score=float(min(1.0, max(0.0, best[c.chunk_id]))),
                    scores=parts.get(c.chunk_id, {}),
                    vector=vectors.get(c.chunk_id),
                )
                for c in records
            ]
            trace.candidates = len(hits)

            page_filters = {k: v for k, v in filters.items() if k == "page_number"}
            with timed("retrieval.filters", timings):
                hits = multi_faceted_filter(
                    hits,
                    metadata_filters=page_filters or None,
                    score_threshold=cfg.similarity_threshold,
                    required_keywords=options.required_keywords,
                    diversity_threshold=cfg.diversity_threshold,
                )

            reranker = self.reranker(cfg.reranker)
            strategy["reranker_used"] = reranker.name
            with timed("retrieval.rerank", timings):
                hits = reranker.rerank(
                    query, hits, max(cfg.rerank_top_n, cfg.top_k) if reranker.name != "none" else cfg.top_k
                )

            hits = hits[: cfg.top_k]
            if hits and cfg.relative_score_cutoff > 0:
                floor = hits[0].score * cfg.relative_score_cutoff
                hits = [h for h in hits if h.score >= floor]
            if cfg.context_window_neighbors:
                with timed("retrieval.context_window", timings):
                    hits = enrich_with_neighbors(
                        hits,
                        self.repo,
                        principal.tenant_id,
                        neighbors=cfg.context_window_neighbors,
                        overlap_words=self.settings.chunking.chunk_overlap,
                    )

            hits = self.contain_injections(hits, trace)
            trace.returned = len(hits)
            trace.top_score = round(hits[0].score, 4) if hits else 0.0
            s.set_attribute("rag.candidates", trace.candidates)
            s.set_attribute("rag.returned", trace.returned)
        return hits, trace

    def contain_injections(self, hits: list[ScoredChunk], trace: RetrievalTrace) -> list[ScoredChunk]:
        threshold = self.settings.security.injection_redact_threshold
        out = []
        for h in hits:
            report = self.detector.scan(h.chunk.text)
            if report.score >= threshold:
                trace.redacted_chunks.append(h.chunk.chunk_id)
                clean = self.detector.neutralize(h.chunk.text, report)
                h = h.model_copy(update={"chunk": h.chunk.model_copy(update={"text": clean})})
            out.append(h)
        return out
