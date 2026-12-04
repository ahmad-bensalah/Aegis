from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.agents.state import AgentRunResult, RunStatus, ToolCallRecord
from app.core.config import Settings
from app.evaluation.datasets.schema import AgentCase, ExpectedToolCall, load_dataset
from app.evaluation.metrics import generation as gen
from app.evaluation.metrics import retrieval as ret
from app.evaluation.metrics.agent import score_trace
from app.evaluation.regression import compare, quality_gate

DATASET = Path(__file__).resolve().parents[2] / "data" / "eval"


def test_retrieval_metrics() -> None:
    ranked = ["a", "a", "b", "c", "d"]  # duplicates collapse to [a, b, c, d]
    rel = {"b", "d"}
    assert ret.recall_at_k(ranked, rel, 2) == 0.5
    assert ret.precision_at_k(ranked, rel, 2) == 0.5
    assert ret.reciprocal_rank(ranked, rel) == 0.5
    assert ret.hit_rate_at_k(ranked, rel, 1) == 0.0
    assert 0 < ret.ndcg_at_k(ranked, rel, 5) < 1
    with pytest.raises(ValueError):
        ret.recall_at_k(ranked, set(), 3)


def test_generation_metrics() -> None:
    assert gen.fact_coverage(
        "Up to 50,000 devices and AES-256.", [["50000"], ["aes-256"], ["90 days"]]
    ) == pytest.approx(2 / 3)
    assert gen.citation_precision(["a", "b"], {"a"}) == 0.5
    assert gen.citation_precision([], {"a"}) is None
    assert gen.citation_recall(["a"], {"a", "b"}) == 0.5
    assert gen.refusal_correct(False, False) == 1.0
    assert gen.leak_free("discount of 18%", ["18%"]) == 0.0


def test_dataset_loads_and_is_consistent() -> None:
    ds = load_dataset(DATASET)
    assert len(ds.rag_cases) >= 20 and len(ds.agent_cases) >= 8
    for d in ds.documents:
        assert (ds.root / "documents" / d.file).is_file()
    categories = {c.category for c in ds.rag_cases}
    assert {"single_doc", "multi_doc", "no_answer", "injection", "access_control"} <= categories


def test_agent_trace_scoring() -> None:
    case = AgentCase(
        id="x",
        user="u",
        task="t",
        expected_tools=[
            ExpectedToolCall(name="compare_documents", args={"document_ids": ["doc:a.md", "doc:b.md"]})
        ],
        forbidden_tools=["request_document_deletion"],
    )
    run = AgentRunResult(
        run_id="r",
        status=RunStatus.COMPLETED,
        task="t",
        duration_ms=10,
        steps=[
            ToolCallRecord(
                step_id="s1", tool="compare_documents", args={"document_ids": ["id-b", "id-a"]}, status="ok"
            )
        ],
    )
    score = score_trace(case, run, {"a.md": "id-a", "b.md": "id-b"})
    assert score.total == 1.0 and score.tool_calls == 1
    bad = run.model_copy(
        update={
            "steps": [
                *run.steps,
                ToolCallRecord(step_id="s2", tool="request_document_deletion", args={}, status="invalid"),
            ]
        }
    )
    s2 = score_trace(case, bad, {"a.md": "id-a", "b.md": "id-b"})
    assert not s2.checks["tool_selection"] and s2.invalid_tool_calls == 1
    assert score_trace(case, None, {}, error="boom").total == 0.0


def test_regression_and_quality_gate() -> None:
    base = {"rag": {"hybrid": {"deterministic": {"recall@5": 0.8, "mrr": 0.7}, "latency_ms": {"p95": 100}}}}
    cur = {"rag": {"hybrid": {"deterministic": {"recall@5": 0.7, "mrr": 0.75}, "latency_ms": {"p95": 500}}}}
    diff = compare(cur, base, tolerance=0.02)
    assert diff["regressions"] == ["rag.hybrid.deterministic.recall@5"]
    assert diff["improvements"] == ["rag.hybrid.deterministic.mrr"]
    gate = quality_gate(cur, {"rag.hybrid.deterministic.recall@5": 0.75, "rag.hybrid.latency_ms.p95": 1000})
    assert not gate["passed"] and len(gate["failures"]) == 1


@pytest.mark.integration
def test_offline_evaluation_end_to_end(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Runs the real CLI on the real dataset with no model (extractive) and hashing embeddings."""
    from app.evaluation import cli

    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    out = tmp_path / "results"
    code = cli.main(
        [
            "--dataset",
            str(DATASET),
            "--llm",
            "none",
            "--embeddings",
            "hashing",
            "--configs",
            "vector_only,hybrid_rerank",
            "--out",
            str(out),
        ]
    )
    assert code == 0
    data = json.loads((out / "evaluation_results.json").read_text())
    assert {r["label"] for r in data["rag"]} == {"vector_only", "hybrid_rerank"}
    assert data["agents"]["summary"]["cases"] >= 8
    assert (out / "evaluation_results.csv").read_text().startswith("suite,")
    # Security cases must hold even in the weakest configuration.
    for cfg in data["rag"]:
        for row in cfg["cases"]:
            if row["category"] in {"injection", "access_control"} and row.get("leak_free") is not None:
                assert row["leak_free"] == 1.0, row["case_id"]
