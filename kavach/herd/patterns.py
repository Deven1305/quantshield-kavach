"""Herd radar: when one key trips (L3 or above), warn the keys that look like it. A warning is L1 and nothing more:
the radar never throttles, restricts or closes a key because another one tripped.

Every ``every`` seconds the radar samples each key's book from the state cache: net delta and day P&L. A key's pattern
is its last ``window`` samples, each feature z-scored against the key's own history, flattened. On a trip, the keys
of the same archetype whose current pattern has cosine similarity at or above ``threshold`` with the tripped key's are
its look-alikes: one matrix multiply over all candidates.
"""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from kavach.gateway.entities import PrincipalRecord
from kavach.state.cache import StateCache

FEATURES = ("net_delta_btc", "day_pnl_inr")


@dataclass(frozen=True)
class HerdWarning:
    ts: float
    tripped: str
    archetype: str
    checked: int
    warned: tuple[tuple[str, float], ...] = field(default_factory=tuple)

    def as_dict(self) -> dict[str, Any]:
        return {
            "ts": self.ts,
            "tripped": self.tripped,
            "archetype": self.archetype,
            "checked": self.checked,
            "count": len(self.warned),
            "warned": [{"key": k, "similarity": round(s, 3)} for k, s in self.warned],
        }


def cosine_scores(target: np.ndarray, candidates: np.ndarray) -> np.ndarray:
    """Cosine similarity of ``target`` with each row of ``candidates`` (zero for a zero vector)."""
    norms = np.linalg.norm(candidates, axis=1) * np.linalg.norm(target)
    with np.errstate(divide="ignore", invalid="ignore"):
        scores = candidates @ target / norms
    return np.where(norms > 0, scores, 0.0)


class HerdRadar:
    def __init__(
        self,
        state: StateCache,
        principal: Callable[[str], PrincipalRecord | None],
        *,
        every: float = 10.0,
        window: int = 12,
        history: int = 720,
        threshold: float = 0.8,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._state = state
        self._principal = principal
        self.every, self.window, self.threshold = every, window, threshold
        self._clock = clock
        self._rings: dict[str, deque[tuple[float, float]]] = {}
        self._history = history
        self._last: float | None = None

    def observe(self, now: float | None = None) -> bool:
        """Sample every key's book if ``every`` seconds have passed; True when it sampled."""
        now = self._clock() if now is None else now
        if self._last is not None and now - self._last < self.every:
            return False
        self._last = now
        for key in self._state.principals():
            snap = self._state.snapshot(key)
            ring = self._rings.setdefault(key, deque(maxlen=self._history))
            ring.append((float(snap.net_delta_btc), float(snap.day_pnl_inr)))
        return True

    def pattern(self, key: str) -> np.ndarray | None:
        ring = self._rings.get(key)
        if ring is None or len(ring) < self.window + 2:
            return None
        values = np.array(ring)
        spread = values.std(axis=0)
        spread[spread == 0] = 1.0
        recent = (values[-self.window :] - values.mean(axis=0)) / spread
        return recent.ravel()

    def on_trip(self, key: str, now: float | None = None) -> HerdWarning | None:
        tripped = self._principal(key)
        target = self.pattern(key)
        if tripped is None or target is None:
            return None
        candidates: list[str] = []
        rows: list[np.ndarray] = []
        for other in self._rings:
            record = self._principal(other)
            if other == key or record is None or record.archetype != tripped.archetype:
                continue
            vector = self.pattern(other)
            if vector is not None:
                candidates.append(other)
                rows.append(vector)
        now = self._clock() if now is None else now
        if not rows:
            return HerdWarning(now, key, tripped.archetype, 0)
        scores = cosine_scores(target, np.vstack(rows))
        warned = tuple(
            sorted(
                ((k, float(s)) for k, s in zip(candidates, scores, strict=True) if s >= self.threshold),
                key=lambda x: -x[1],
            )
        )
        return HerdWarning(now, key, tripped.archetype, len(candidates), warned)


def herd_hook(
    radar: HerdRadar, publish: Callable[[str, dict[str, Any]], Any]
) -> Callable[[Any], list[tuple[str, str]]]:
    """The ladder runner's ``on_trip``: find a tripped key's look-alikes, publish them on the herd topic, and name
    the keys to warn with the reason a dashboard and an alert show."""

    def on_trip(trip: Any) -> list[tuple[str, str]]:
        warning = radar.on_trip(trip.key, trip.ts)
        if warning is None:
            return []
        publish("herd", warning.as_dict())
        return [(key, f"herd early warning: looks like {trip.key} (similarity {s:.2f})") for key, s in warning.warned]

    return on_trip
