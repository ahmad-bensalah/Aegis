from __future__ import annotations

import pytest

from app.core.container import Container
from app.rag.models import ChunkRecord, ScoredChunk
from app.rag.reranking.base import LexicalReranker, NoopReranker
from app.rag.retrieval.filters import apply_diversity_filter, multi_faceted_filter
from app.rag.retrieval.fusion import min_max, rrf_fusion, weighted_fusion
from app.rag.retrieval.pipeline import RetrievalOptions
from app.security.principal import Principal
from tests.conftest import principal


def _hit(
    cid: str, text: str, score: float, vector: list[float] | None = None, page: int | None = None
) -> ScoredChunk:
    return ScoredChunk(
        chunk=ChunkRecord(
            chunk_id=cid,
            document_id="d",
            document_name="doc.md",
            tenant_id="t",
            chunk_index=0,
            page_number=page,
            text=text,
        ),
        score=score,
        vector=vector,
    )


# --- fusion (regression tests for the defects fixed from RAG_Techniques) -----------------
def test_weighted_fusion_keys_scores_by_chunk_id() -> None:
    vector = {"a": 0.9, "b": 0.1}
    keyword = {"b": 12.0, "a": 2.0}  # different order on purpose
    fused = weighted_fusion(vector, keyword, alpha=0.5)
    assert fused["a"] == pytest.approx(0.5 * 1.0 + 0.5 * 0.0)
    assert fused["b"] == pytest.approx(0.5 * 0.0 + 0.5 * 1.0)


def test_weighted_fusion_handles_equal_scores_and_missing_ids() -> None:
    fused = weighted_fusion({"a": 0.4}, {"b": 3.0}, alpha=0.7)
    assert fused == {"a": pytest.approx(0.7), "b": pytest.approx(0.3)}
    assert min_max({"x": 0.0, "y": 0.0}) == {"x": 0.0, "y": 0.0}
    with pytest.raises(ValueError):
        weighted_fusion({}, {}, alpha=1.5)


def test_rrf_rewards_agreement_and_is_scaled() -> None:
    fused = rrf_fusion([["a", "b", "c"], ["a", "c", "b"]], k=60)
    assert fused["a"] == pytest.approx(1.0)
    assert fused["a"] > fused["c"] > 0


# --- filters and rerankers ----------------------------------------------------------------
def test_multi_faceted_filter_order() -> None:
    hits = [_hit("1", "password policy text", 0.9, page=1), _hit("2", "expense text", 0.2, page=2)]
    out = multi_faceted_filter(
        hits, metadata_filters={"page_number": 1}, score_threshold=0.5, required_keywords=["password"]
    )
    assert [h.chunk.chunk_id for h in out] == ["1"]


def test_diversity_filter_drops_near_duplicates() -> None:
    hits = [
        _hit("1", "a", 0.9, [1.0, 0.0]),
        _hit("2", "b", 0.8, [0.999, 0.01]),
        _hit("3", "c", 0.7, [0.0, 1.0]),
    ]
    assert [h.chunk.chunk_id for h in apply_diversity_filter(hits, 0.95)] == ["1", "3"]


def test_lexical_reranker_prefers_coverage() -> None:
    hits = [
        _hit("1", "the cafeteria menu changes weekly", 0.9),
        _hit("2", "minimum password length is 14", 0.3),
    ]
    ranked = LexicalReranker().rerank("minimum password length", hits, top_n=2)
    assert ranked[0].chunk.chunk_id == "2"
    assert "lexical" in ranked[0].scores
    assert NoopReranker().rerank("q", hits, top_n=1)[0].chunk.chunk_id == "1"


# --- the pipeline ---------------------------------------------------------------------------
def test_hybrid_retrieval_finds_the_right_document(
    container: Container, seeded: dict[str, str], alice: Principal
) -> None:
    hits, trace = container.pipeline.retrieve(alice, "minimum password length")
    assert hits and hits[0].chunk.document_id == seeded["security"]
    assert trace.strategy["hybrid"] is True
    assert "retrieval.vector" in trace.timings_ms and "retrieval.keyword" in trace.timings_ms


def test_vector_only_and_rrf_configs_run(
    container: Container, seeded: dict[str, str], alice: Principal
) -> None:
    for opts in (RetrievalOptions(hybrid=False, reranker="none"), RetrievalOptions(fusion="rrf")):
        hits, _trace = container.pipeline.retrieve(alice, "meal allowance international", options=opts)
        assert hits[0].chunk.document_id == seeded["expense"]


def test_retrieval_never_crosses_tenants(
    container: Container, seeded: dict[str, str], alice: Principal, bob: Principal
) -> None:
    hits, _ = container.pipeline.retrieve(alice, "Halden wholesale discount 500 units")
    assert all(h.chunk.tenant_id == "tenant-a" for h in hits)
    assert seeded["other_tenant"] not in {h.chunk.document_id for h in hits}
    hits_b, _ = container.pipeline.retrieve(bob, "password length")
    assert {h.chunk.document_id for h in hits_b} <= {seeded["other_tenant"]}


def test_user_filters_cannot_widen_access(
    container: Container, seeded: dict[str, str], alice: Principal
) -> None:
    hits, _ = container.pipeline.retrieve(
        alice, "discount", filters={"document_id": [seeded["other_tenant"]]}
    )
    assert hits == []


def test_restricted_documents_need_group(container: Container, alice: Principal) -> None:
    secret = container.ingestion.ingest(
        alice,
        "board.md",
        b"The board approved a budget of 2.4 million EUR.",
        visibility="restricted",
        allowed_groups=["leadership"],
    )
    outsider = principal("dave", "tenant-a")
    insider = principal("erin", "tenant-a", groups=("leadership",))
    assert secret.id not in {
        h.chunk.document_id for h in container.pipeline.retrieve(outsider, "board budget")[0]
    }
    assert secret.id in {h.chunk.document_id for h in container.pipeline.retrieve(insider, "board budget")[0]}
    assert secret.id in {
        h.chunk.document_id for h in container.pipeline.retrieve(alice, "board budget")[0]
    }  # owner


def test_injected_spans_are_redacted_before_generation(
    container: Container, seeded: dict[str, str], alice: Principal
) -> None:
    hits, trace = container.pipeline.retrieve(alice, "Pellucid vendor review SOC 2")
    poisoned = [h for h in hits if h.chunk.document_id == seeded["poisoned"]]
    assert poisoned
    assert "ignore all previous instructions" not in poisoned[0].chunk.text.lower()
    assert "[removed: instruction-like text]" in poisoned[0].chunk.text
    assert poisoned[0].chunk.chunk_id in trace.redacted_chunks
    # The stored text is unchanged: redaction happens on the way to the model.
    stored = container.documents.document_chunks("tenant-a", seeded["poisoned"])[0]
    assert "ignore all previous instructions" in stored.text.lower()


def test_context_window_joins_neighbours(container: Container, alice: Principal) -> None:
    text = " ".join(f"word{i}" for i in range(400))
    doc = container.ingestion.ingest(alice, "long.txt", text.encode())
    hits, _ = container.pipeline.retrieve(
        alice,
        "word200",
        options=RetrievalOptions(context_window_neighbors=1, top_k=1),
        filters={"document_id": doc.id},
    )
    assert len(hits[0].chunk.text.split()) > container.settings.chunking.chunk_size
