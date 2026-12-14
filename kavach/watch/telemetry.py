"""Per-key telemetry once a second: the vector the drift watch forecasts and scores.

Every value comes from the risk state cache or from the gateway's own decision events, never from a model (the
numbers-from-the-log rule), so an alert can always say exactly what moved. A ring buffer keeps about two hours per key.
"""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Mapping
from typing import Any

import numpy as np

from kavach.state.cache import StateCache

FEATURES = ("pace_1m", "cancel_ratio", "error_rate", "mean_size", "net_delta_btc", "upnl_slope_inr_min")
# The smallest change worth a look, per feature: scores are measured in these units at least, so a feature that sat
# at exactly zero (no errors all week) does not make an alarm out of one error.
FEATURE_FLOORS = np.array([1.0, 0.02, 0.02, 1.0, 0.005, 10.0])
ORDER_ACTIONS = frozenset({"PlaceOrder", "EditOrder"})
DEFAULT_CAPACITY = 7200  # two hours at one sample a second


class TelemetryRing:
    """A fixed-size ring of (time, vector) samples for one key, read oldest first."""

    def __init__(self, capacity: int = DEFAULT_CAPACITY, width: int = len(FEATURES)) -> None:
        self.capacity = capacity
        self._times = np.zeros(capacity)
        self._values = np.zeros((capacity, width))
        self._next = 0
        self._count = 0

    def __len__(self) -> int:
        return self._count

    def append(self, ts: float, vector: np.ndarray) -> None:
        self._times[self._next] = ts
        self._values[self._next] = vector
        self._next = (self._next + 1) % self.capacity
        self._count = min(self._count + 1, self.capacity)

    def window(self, n: int | None = None) -> tuple[np.ndarray, np.ndarray]:
        """The last ``n`` samples (all by default) as (times, values[time, feature]), oldest first."""
        n = self._count if n is None else min(n, self._count)
        idx = (self._next - n + np.arange(n)) % self.capacity
        return self._times[idx], self._values[idx]

    def latest(self) -> np.ndarray | None:
        return None if not self._count else self._values[(self._next - 1) % self.capacity].copy()


def _slope_per_minute(points: deque[tuple[float, float]]) -> float:
    if len(points) < 2:
        return 0.0
    t = np.array([p[0] for p in points])
    y = np.array([p[1] for p in points])
    spread = t - t.mean()
    denom = float((spread**2).sum())
    return 0.0 if denom == 0 else float((spread * (y - y.mean())).sum() / denom) * 60.0


class TelemetrySampler:
    def __init__(
        self,
        state: StateCache,
        *,
        inr_per_usd: float = 85.0,
        capacity: int = DEFAULT_CAPACITY,
        size_window: float = 60.0,
        slope_window: float = 300.0,
    ) -> None:
        self._state = state
        self._inr = inr_per_usd
        self._capacity = capacity
        self._size_window = size_window
        self._slope_window = slope_window
        self._rings: dict[str, TelemetryRing] = {}
        self._sizes: dict[str, deque[tuple[float, int]]] = defaultdict(deque)
        self._last_size: dict[str, float] = {}
        self._upnl: dict[str, deque[tuple[float, float]]] = defaultdict(deque)

    def observe_decision(self, data: Mapping[str, Any]) -> None:
        """Order sizes come from decision events: what the key tried to send, allowed or not."""
        principal = data.get("principal")
        if principal and data.get("action") in ORDER_ACTIONS:
            self._sizes[str(principal)].append((float(data.get("ts") or 0.0), int(data.get("size") or 0)))

    def keys(self) -> list[str]:
        return sorted(self._rings)

    def ring(self, key: str) -> TelemetryRing:
        if key not in self._rings:
            self._rings[key] = TelemetryRing(self._capacity)
        return self._rings[key]

    def _mean_size(self, key: str, now: float) -> float:
        """Mean order size over the last minute; while the key is idle it keeps its last value (an idle key's typical
        order did not shrink to zero: the pace shows the idling)."""
        sizes = self._sizes.get(key)
        if sizes:
            while sizes and sizes[0][0] <= now - self._size_window:
                sizes.popleft()
            if sizes:
                self._last_size[key] = float(np.mean([s for _, s in sizes]))
        return self._last_size.get(key, 0.0)

    def sample(self, now: float, *, only: frozenset[str] | None = None) -> dict[str, np.ndarray]:
        """One vector per key (or per key in ``only``), appended to its ring and returned."""
        vectors = {}
        keys = set(self._state.principals()) | set(self._sizes)
        for key in sorted(keys if only is None else keys & only):
            snap = self._state.snapshot(key)
            upnl = self._upnl[key]
            upnl.append((now, float(snap.unrealized_usd) * self._inr))
            while upnl and upnl[0][0] <= now - self._slope_window:
                upnl.popleft()
            vector = np.array(
                [
                    float(snap.pace_1m),
                    snap.cancel_ratio,
                    snap.error_rate,
                    self._mean_size(key, now),
                    float(snap.net_delta_btc),
                    _slope_per_minute(upnl),
                ]
            )
            self.ring(key).append(now, vector)
            vectors[key] = vector
        return vectors
