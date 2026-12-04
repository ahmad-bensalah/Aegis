"""Token usage and cost ledger.

The cost formula is adapted from the ``chat()`` helper in NirDiamant/GenAI_Agents,
``all_agents_tutorials/plan_then_execute_from_scratch.ipynb`` (custom non-commercial
license, see THIRD_PARTY_NOTICES.md): uncached input, cached input and output tokens are
priced separately per million tokens. Changes: prices come from the model registry, rows are
tagged with the operation and request id, and totals are aggregated per process.
"""

from __future__ import annotations

import threading
from collections import deque
from datetime import UTC, datetime

from pydantic import BaseModel, Field

from app.llmops.model_registry import ModelRegistry, registry


class Usage(BaseModel):
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            input_tokens=self.input_tokens + other.input_tokens,
            cached_input_tokens=self.cached_input_tokens + other.cached_input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
        )


class LedgerRow(BaseModel):
    at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    operation: str
    model: str
    provider: str
    usage: Usage
    latency_ms: float
    cost_usd: float | None
    request_id: str | None = None
    ok: bool = True


def estimate_cost(model: str, provider: str, usage: Usage, reg: ModelRegistry = registry) -> float | None:
    info = reg.get(model, provider)
    if not info.price_known:
        return None
    uncached = max(0, usage.input_tokens - usage.cached_input_tokens)
    return (
        uncached * info.input_per_million
        + usage.cached_input_tokens * info.cached_input_per_million
        + usage.output_tokens * info.output_per_million
    ) / 1_000_000


class CostLedger:
    """Thread-safe, bounded in-memory ledger. Exported via /api/v1/llmops/summary."""

    def __init__(self, max_rows: int = 5000):
        self._rows: deque[LedgerRow] = deque(maxlen=max_rows)
        self._lock = threading.Lock()

    def record(self, row: LedgerRow) -> None:
        with self._lock:
            self._rows.append(row)

    def rows(self) -> list[LedgerRow]:
        with self._lock:
            return list(self._rows)

    def summary(self) -> dict[str, object]:
        rows = self.rows()
        by_model: dict[str, dict[str, float]] = {}
        unknown_cost_calls = 0
        for r in rows:
            m = by_model.setdefault(
                r.model,
                {
                    "calls": 0,
                    "errors": 0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "cost_usd": 0.0,
                    "latency_ms": 0.0,
                },
            )
            m["calls"] += 1
            m["errors"] += 0 if r.ok else 1
            m["input_tokens"] += r.usage.input_tokens
            m["output_tokens"] += r.usage.output_tokens
            m["latency_ms"] += r.latency_ms
            if r.cost_usd is None:
                unknown_cost_calls += 1
            else:
                m["cost_usd"] += r.cost_usd
        for m in by_model.values():
            m["avg_latency_ms"] = round(m["latency_ms"] / m["calls"], 2) if m["calls"] else 0.0
            m["cost_usd"] = round(m["cost_usd"], 6)
            del m["latency_ms"]
        return {
            "calls": len(rows),
            "by_model": by_model,
            "total_cost_usd": round(sum(r.cost_usd or 0.0 for r in rows), 6),
            "calls_with_unknown_price": unknown_cost_calls,
        }


ledger = CostLedger()
