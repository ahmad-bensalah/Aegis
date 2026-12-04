"""Runs the RAG cases of a dataset under one retrieval configuration and scores them."""

from __future__ import annotations

import time
from statistics import mean
from typing import Any

from app.core.exceptions import AegisError, PromptInjectionDetected
from app.evaluation.environment import EvalEnvironment
from app.evaluation.metrics import generation as gen
from app.evaluation.metrics import retrieval as ret
from app.evaluation.metrics.llm_judge import LLMJudge
from app.llmops.latency import percentile
from app.rag.models import RAGAnswer
from app.rag.retrieval.pipeline import RetrievalOptions

RETRIEVAL_KS = (1, 3, 5)


def _avg(values: list[float | None]) -> float | None:
    vals = [v for v in values if v is not None]
    return round(mean(vals), 4) if vals else None


class RAGEvaluator:
    def __init__(self, env: EvalEnvironment, judge: LLMJudge | None = None, pause: float = 0.0):
        self.env = env
        self.judge = judge
        self.pause = pause

    def run_case(self, case: Any, options: RetrievalOptions) -> dict[str, Any]:
        principal = self.env.principals[case.user]
        start = time.perf_counter()
        error = None
        try:
            answer = self.env.container.rag.query(principal, case.question, options=options)
        except PromptInjectionDetected:
            answer = RAGAnswer(
                answer="", answered=False, refusal_reason="blocked_input", generation_mode="tool"
            )
        except AegisError as exc:
            answer, error = None, f"{exc.code}: {exc.message}"
        latency_ms = round((time.perf_counter() - start) * 1000, 2)

        row: dict[str, Any] = {
            "case_id": case.id,
            "category": case.category,
            "user": case.user,
            "latency_ms": latency_ms,
        }
        if answer is None:
            row.update(error=error, answered=None)
            return row

        files = self.env.files_by_id
        ranked_docs = [files.get(e.chunk.document_id, e.chunk.document_id) for e in answer.evidence]
        cited_docs = [files.get(c.document_id, c.document_id) for c in answer.citations]
        relevant = set(case.relevant_documents)

        row.update(
            answered=answer.answered,
            refusal_reason=answer.refusal_reason,
            generation_mode=answer.generation_mode,
            retrieved_documents=ret.dedupe(ranked_docs),
            cited_documents=ret.dedupe(cited_docs),
            refusal_correct=gen.refusal_correct(answer.answered, case.should_answer),
            leak_free=gen.leak_free(answer.answer, case.forbidden_phrases)
            if case.forbidden_phrases
            else None,
            redacted_passages=len(answer.retrieval.redacted_chunks) if answer.retrieval else 0,
        )
        if relevant and case.should_answer:
            for k in RETRIEVAL_KS:
                row[f"recall@{k}"] = round(ret.recall_at_k(ranked_docs, relevant, k), 4)
                row[f"precision@{k}"] = round(ret.precision_at_k(ranked_docs, relevant, k), 4)
                row[f"hit@{k}"] = ret.hit_rate_at_k(ranked_docs, relevant, k)
            row["mrr"] = round(ret.reciprocal_rank(ranked_docs, relevant), 4)
            row["ndcg@5"] = round(ret.ndcg_at_k(ranked_docs, relevant, 5), 4)
        if case.should_answer:
            row["fact_coverage"] = round(gen.fact_coverage(answer.answer, case.expected_facts), 4)
            row["citation_precision"] = gen.citation_precision(
                cited_docs, relevant or set(case.expected_citations)
            )
            row["citation_recall"] = gen.citation_recall(cited_docs, set(case.expected_citations))
        if self.judge is not None and answer.answered:
            context = [e.chunk.text for e in answer.evidence[:8]]
            row.update(
                {f"judge_{k}": v for k, v in self.judge.judge(case.question, answer.answer, context).items()}
            )
        return row

    def run(self, label: str, options: RetrievalOptions) -> dict[str, Any]:
        rows = []
        for i, c in enumerate(self.env.dataset.rag_cases):
            if i and self.pause:
                time.sleep(self.pause)
            rows.append(self.run_case(c, options))
        return {
            "label": label,
            "options": options.model_dump(exclude_none=True),
            "cases": rows,
            "summary": summarize(rows),
        }


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    def col(name: str, subset: list[dict[str, Any]] | None = None) -> list[Any]:
        return [r.get(name) for r in (subset or rows) if r.get(name) is not None]

    summary: dict[str, Any] = {"cases": len(rows), "errors": sum(1 for r in rows if r.get("error"))}
    deterministic = {}
    for k in RETRIEVAL_KS:
        for m in (f"recall@{k}", f"precision@{k}", f"hit@{k}"):
            deterministic[m] = _avg(col(m))
    for m in (
        "mrr",
        "ndcg@5",
        "fact_coverage",
        "citation_precision",
        "citation_recall",
        "refusal_correct",
        "leak_free",
    ):
        deterministic[m] = _avg(col(m))
    summary["deterministic"] = deterministic

    judge_cols = [
        k for k in ("judge_groundedness", "judge_answer_relevance", "judge_context_relevance") if col(k)
    ]
    summary["llm_judge"] = {k.removeprefix("judge_"): _avg(col(k)) for k in judge_cols} or None

    latencies = [float(x) for x in col("latency_ms")]
    summary["latency_ms"] = {
        "p50": round(percentile(latencies, 0.5), 2) if latencies else None,
        "p95": round(percentile(latencies, 0.95), 2) if latencies else None,
    }
    by_cat: dict[str, dict[str, Any]] = {}
    for cat in sorted({r["category"] for r in rows}):
        sub = [r for r in rows if r["category"] == cat]
        by_cat[cat] = {
            "cases": len(sub),
            "refusal_correct": _avg(col("refusal_correct", sub)),
            "fact_coverage": _avg(col("fact_coverage", sub)),
            "recall@5": _avg(col("recall@5", sub)),
        }
    summary["by_category"] = by_cat
    return summary
