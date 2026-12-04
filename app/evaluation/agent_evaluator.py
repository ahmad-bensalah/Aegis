"""Runs the agent cases of a dataset and scores their traces.

Suite aggregation (pass rate, tool accuracy, nearest-rank p95 latency) follows
``evaluate_suite`` in NirDiamant/GenAI_Agents' ``trace_based_agent_evaluation.ipynb``
(custom non-commercial license, see THIRD_PARTY_NOTICES.md); the metrics reported are
Aegis' (argument match, invalid calls, failures, workflow success).
"""

from __future__ import annotations

import time
from typing import Any

from app.core.exceptions import AegisError
from app.evaluation.environment import EvalEnvironment
from app.evaluation.metrics.agent import TraceScore, score_trace
from app.llmops.latency import percentile


class AgentEvaluator:
    def __init__(self, env: EvalEnvironment, pause: float = 0.0):
        self.env = env
        self.pause = pause

    def run(self) -> dict[str, Any]:
        scores: list[TraceScore] = []
        rows: list[dict[str, Any]] = []
        for i, case in enumerate(self.env.dataset.agent_cases):
            if i and self.pause:
                time.sleep(self.pause)
            principal = self.env.principals[case.user]
            try:
                run = self.env.container.orchestrator.start(principal, case.task)
                score = score_trace(case, run, self.env.doc_ids)
            except AegisError as exc:
                run, score = None, score_trace(case, None, self.env.doc_ids, error=exc.message)
            scores.append(score)
            rows.append(
                {
                    "case_id": case.id,
                    "user": case.user,
                    "status": score.status,
                    "score": score.total,
                    **{f"check_{k}": v for k, v in score.checks.items()},
                    "tool_calls": score.tool_calls,
                    "invalid_tool_calls": score.invalid_tool_calls,
                    "failed_tool_calls": score.failed_tool_calls,
                    "tools_used": score.tools_used,
                    "latency_ms": score.latency_ms,
                    "planner": run.plan.planner if run and run.plan else None,
                }
            )
        return {"cases": rows, "summary": summarize(scores)}


def summarize(scores: list[TraceScore]) -> dict[str, Any]:
    if not scores:
        return {"cases": 0}
    n = len(scores)

    def rate(check: str) -> float:
        return round(sum(s.checks.get(check, False) for s in scores) / n, 4)

    latencies = [s.latency_ms for s in scores]
    return {
        "cases": n,
        "pass_rate": round(sum(s.total == 1.0 for s in scores) / n, 4),
        "mean_score": round(sum(s.total for s in scores) / n, 4),
        "task_completion": rate("status"),
        "tool_selection_accuracy": rate("tool_selection"),
        "argument_match_rate": rate("argument_match"),
        "runs_without_invalid_calls": rate("no_invalid_calls"),
        "evidence_rate": rate("evidence"),
        "total_tool_calls": sum(s.tool_calls for s in scores),
        "avg_tool_calls": round(sum(s.tool_calls for s in scores) / n, 2),
        "invalid_tool_calls": sum(s.invalid_tool_calls for s in scores),
        "failed_tool_calls": sum(s.failed_tool_calls for s in scores),
        "errors": sum(1 for s in scores if s.status == "error"),
        "latency_ms": {
            "p50": round(percentile(latencies, 0.5), 2),
            "p95": round(percentile(latencies, 0.95), 2),
        },
    }
