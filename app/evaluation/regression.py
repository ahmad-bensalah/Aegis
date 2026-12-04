"""Baseline comparison and quality gate.

``compare`` diffs every numeric metric of two summaries. ``quality_gate`` checks absolute
thresholds and returns every failure (not just the first), following ``check_quality_gate``
in NirDiamant/GenAI_Agents' ``trace_based_agent_evaluation.ipynb`` (custom non-commercial
license, see THIRD_PARTY_NOTICES.md).

Higher is better for every metric except names containing "latency", "errors", "invalid" or
"failed".
"""

from __future__ import annotations

from typing import Any

LOWER_IS_BETTER = ("latency", "errors", "invalid", "failed", "p50", "p95")


def flatten(d: dict[str, Any], prefix: str = "") -> dict[str, float]:
    out: dict[str, float] = {}
    for k, v in d.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict):
            out.update(flatten(v, f"{key}."))
        elif isinstance(v, int | float) and not isinstance(v, bool):
            out[key] = float(v)
    return out


def _lower_is_better(metric: str) -> bool:
    return any(tag in metric for tag in LOWER_IS_BETTER)


def compare(current: dict[str, Any], baseline: dict[str, Any], tolerance: float = 0.02) -> dict[str, Any]:
    cur, base = flatten(current), flatten(baseline)
    deltas, regressions, improvements = {}, [], []
    for metric in sorted(set(cur) & set(base)):
        delta = round(cur[metric] - base[metric], 4)
        deltas[metric] = {"baseline": base[metric], "current": cur[metric], "delta": delta}
        if "latency" in metric or metric.endswith("cases"):
            continue  # latency depends on the machine; case counts are not quality
        worse = delta > tolerance if _lower_is_better(metric) else delta < -tolerance
        better = delta < -tolerance if _lower_is_better(metric) else delta > tolerance
        if worse:
            regressions.append(metric)
        elif better:
            improvements.append(metric)
    return {
        "tolerance": tolerance,
        "deltas": deltas,
        "regressions": regressions,
        "improvements": improvements,
    }


def quality_gate(summary: dict[str, Any], thresholds: dict[str, float]) -> dict[str, Any]:
    flat = flatten(summary)
    failures = []
    for metric, limit in thresholds.items():
        if metric not in flat:
            failures.append(f"{metric}: missing")
            continue
        value = flat[metric]
        if _lower_is_better(metric):
            if value > limit:
                failures.append(f"{metric} {value:.4f} > {limit:.4f}")
        elif value < limit:
            failures.append(f"{metric} {value:.4f} < {limit:.4f}")
    return {"passed": not failures, "failures": failures}
