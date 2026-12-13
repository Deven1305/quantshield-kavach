"""Latency and outcome counters for the dashboard ribbon: Cedar time and full KAVACH overhead, measured separately.

KAVACH overhead is the time spent inside the proxy for one request, excluding the upstream call to Delta; the Cedar
time is only the policy evaluation. Showing both answers the judges' question "what does the check cost?" honestly.
"""

from __future__ import annotations

from collections import Counter, deque
from collections.abc import Iterable
from typing import Any


class LatencyWindow:
    """The last ``size`` samples; percentiles are computed on demand (the dashboard asks a few times a second)."""

    def __init__(self, size: int = 10_000) -> None:
        self._samples: deque[float] = deque(maxlen=size)

    def add(self, value: float) -> None:
        self._samples.append(value)

    def percentile(self, fraction: float) -> float | None:
        if not self._samples:
            return None
        ordered = sorted(self._samples)
        index = min(len(ordered) - 1, max(0, round(fraction * (len(ordered) - 1))))
        return ordered[index]

    def summary(self) -> dict[str, Any]:
        return {"p50": self.percentile(0.50), "p99": self.percentile(0.99), "n": len(self._samples)}


class GatewayMetrics:
    def __init__(self) -> None:
        self.cedar_us = LatencyWindow()
        self.overhead_us = LatencyWindow()
        self.upstream_ms = LatencyWindow()
        self.outcomes: Counter[str] = Counter()
        self.reasons: Counter[str] = Counter()

    def record(
        self,
        *,
        outcome: str,
        reasons: Iterable[str],
        cedar_us: int,
        overhead_us: int,
        upstream_ms: float | None,
        fail_safe: bool = False,
    ) -> None:
        self.outcomes[outcome] += 1
        if fail_safe:
            self.outcomes["fail_safe"] += 1
        self.reasons.update(reasons)
        self.cedar_us.add(cedar_us)
        self.overhead_us.add(overhead_us)
        if upstream_ms is not None:
            self.upstream_ms.add(upstream_ms)

    def summary(self) -> dict[str, Any]:
        return {
            "cedar_us": self.cedar_us.summary(),
            "kavach_overhead_us": self.overhead_us.summary(),
            "upstream_ms": self.upstream_ms.summary(),
            "outcomes": dict(self.outcomes),
            "reasons": dict(self.reasons),
        }
