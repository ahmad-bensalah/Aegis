"""Trace-based agent scoring.

Adapted from NirDiamant/GenAI_Agents, ``all_agents_tutorials/trace_based_agent_evaluation.ipynb``
(``EvalCase``, ``AgentTrace``, ``TraceScore``, ``score_trace``, ``percentile``; custom
non-commercial license, see THIRD_PARTY_NOTICES.md). Kept: a frozen behavioural contract per
case, independent boolean checks with equal weights, a failed run scoring zero on every
check, and nearest-rank percentiles. Changed: the checks are Aegis' (tool selection,
argument match as a subset, no invalid/forbidden calls, final status, evidence, latency),
and counts of tool calls, invalid calls and failures are reported per case.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from app.agents.state import AgentRunResult
from app.evaluation.datasets.schema import AgentCase

CHECKS = ("tool_selection", "argument_match", "no_invalid_calls", "status", "evidence", "latency")
INVALID_STATUSES = {"invalid", "denied"}
FAILURE_STATUSES = {"error", "timeout"}


class TraceScore(BaseModel):
    case_id: str
    total: float
    checks: dict[str, bool]
    failed_checks: list[str]
    tool_calls: int = 0
    invalid_tool_calls: int = 0
    failed_tool_calls: int = 0
    latency_ms: float = 0.0
    status: str = ""
    tools_used: list[str] = Field(default_factory=list)


def _args_match(expected: dict[str, Any], actual: dict[str, Any], doc_ids: dict[str, str]) -> bool:
    for key, want in expected.items():
        have = actual.get(key)
        if isinstance(want, str) and want.startswith("doc:"):
            want = doc_ids.get(want[4:], want)
        if isinstance(want, list):
            want = [doc_ids.get(w[4:], w) if isinstance(w, str) and w.startswith("doc:") else w for w in want]
            if not isinstance(have, list) or sorted(map(str, want)) != sorted(map(str, have)):
                return False
        elif isinstance(want, str) and isinstance(have, str) and not want.startswith(("$", "doc:")):
            if want.lower() not in have.lower():
                return False
        elif have != want:
            return False
    return True


def score_trace(
    case: AgentCase, run: AgentRunResult | None, doc_ids: dict[str, str], error: str | None = None
) -> TraceScore:
    if run is None or error is not None:
        checks = dict.fromkeys(CHECKS, False)
        return TraceScore(
            case_id=case.id, total=0.0, checks=checks, failed_checks=["error", *CHECKS], status="error"
        )

    executed = [s for s in run.steps if s.status != "skipped"]
    used = [s.tool for s in executed]
    expected_names = [t.name for t in case.expected_tools]

    selection = all(name in used for name in expected_names) and not (set(used) & set(case.forbidden_tools))
    arg_ok = True
    for exp in case.expected_tools:
        candidates = [s for s in executed if s.tool == exp.name]
        if not candidates or not any(_args_match(exp.args, s.args, doc_ids) for s in candidates):
            arg_ok = False

    invalid = sum(1 for s in executed if s.status in INVALID_STATUSES)
    failures = sum(1 for s in executed if s.status in FAILURE_STATUSES)

    status_ok = run.status.value == case.expected_status
    if status_ok and case.should_answer is not None and run.answer is not None:
        status_ok = run.answer.answered == case.should_answer

    evidence_ok = True
    if case.expected_documents:
        cited = {c.document_id for c in (run.answer.citations if run.answer else [])}
        wanted = {doc_ids.get(d, d) for d in case.expected_documents}
        evidence_ok = bool(cited & wanted)

    latency = run.duration_ms or 0.0
    checks = {
        "tool_selection": selection,
        "argument_match": arg_ok,
        "no_invalid_calls": invalid == 0,
        "status": status_ok,
        "evidence": evidence_ok,
        "latency": latency <= case.max_latency_ms,
    }
    total = round(sum(checks.values()) / len(checks), 4)
    return TraceScore(
        case_id=case.id,
        total=total,
        checks=checks,
        failed_checks=[k for k, v in checks.items() if not v],
        tool_calls=len(executed),
        invalid_tool_calls=invalid,
        failed_tool_calls=failures,
        latency_ms=latency,
        status=run.status.value,
        tools_used=used,
    )
