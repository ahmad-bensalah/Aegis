"""Timing helpers and a per-process latency summary (count, mean, p50, p95 per stage)."""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from collections.abc import Iterator
from contextlib import contextmanager
from math import ceil


def percentile(values: list[float], q: float) -> float:
    """Nearest-rank percentile (same definition as the agent evaluator)."""
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[max(0, ceil(q * len(ordered)) - 1)]


class LatencyRecorder:
    def __init__(self, window: int = 2000):
        self._samples: dict[str, deque[float]] = defaultdict(lambda: deque(maxlen=window))
        self._lock = threading.Lock()

    def observe(self, stage: str, ms: float) -> None:
        with self._lock:
            self._samples[stage].append(ms)

    def summary(self) -> dict[str, dict[str, float]]:
        with self._lock:
            snapshot = {k: list(v) for k, v in self._samples.items()}
        return {
            stage: {
                "count": len(vals),
                "mean_ms": round(sum(vals) / len(vals), 2),
                "p50_ms": round(percentile(vals, 0.5), 2),
                "p95_ms": round(percentile(vals, 0.95), 2),
            }
            for stage, vals in snapshot.items()
            if vals
        }


latency = LatencyRecorder()


@contextmanager
def timed(stage: str, sink: dict[str, float] | None = None) -> Iterator[None]:
    """Time a block; record it globally and optionally into ``sink[stage]``."""
    start = time.perf_counter()
    try:
        yield
    finally:
        ms = (time.perf_counter() - start) * 1000
        latency.observe(stage, ms)
        if sink is not None:
            sink[stage] = round(sink.get(stage, 0.0) + ms, 2)
