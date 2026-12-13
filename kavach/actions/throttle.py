"""Token buckets for keys in L2_THROTTLE: orders flow at the lane's pace and no faster.

The gate asks ``exceeded(key)`` for every order of a throttled key (``GatewayService.throttle``); a key without a
bucket is never throttled. A bucket holds a tenth of a minute's orders (at least one) and refills at the lane pace, so
a burst drains it and further risk-increasing orders get THROTTLED until tokens come back. Risk-reducing orders still
pass the gate (the THROTTLED policy exempts them) even when they take the last token.
"""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass


@dataclass
class _Bucket:
    per_minute: int
    capacity: float
    tokens: float
    updated: float


class ThrottleBook:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._buckets: dict[str, _Bucket] = {}
        self._lock = threading.Lock()

    def configure(self, key: str, per_minute: int) -> None:
        capacity = max(1.0, math.ceil(per_minute / 10))
        with self._lock:
            self._buckets[key] = _Bucket(max(0, per_minute), capacity, capacity, self._clock())

    def remove(self, key: str) -> None:
        with self._lock:
            self._buckets.pop(key, None)

    def exceeded(self, key: str) -> bool:
        """Take one token; True when there is none (the order is over the lane pace)."""
        with self._lock:
            bucket = self._buckets.get(key)
            if bucket is None:
                return False
            now = self._clock()
            refill = (now - bucket.updated) * bucket.per_minute / 60.0
            bucket.tokens = min(bucket.capacity, bucket.tokens + refill)
            bucket.updated = now
            if bucket.tokens >= 1.0:
                bucket.tokens -= 1.0
                return False
            return True

    def active(self) -> dict[str, dict[str, float]]:
        with self._lock:
            return {k: {"per_minute": b.per_minute, "capacity": b.capacity} for k, b in sorted(self._buckets.items())}
