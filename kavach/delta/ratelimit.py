"""Client-side accounting for Delta's REST rate limit: 20,000 weight per fixed 5-minute window.

Waiting here, before a request, is cheaper than a 429 from Delta: a 429 blocks every request of the user until the
window resets, including KAVACH's own cancels. The remaining budget is exposed for the dashboard.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable

WINDOW_SECONDS = 300.0
DEFAULT_BUDGET = 20_000

_BATCH_WEIGHT = 25
_HISTORY_WEIGHT = 10
_ORDER_WRITE_WEIGHT = 5
_READ_WEIGHT = 3
_OTHER_WEIGHT = 1

_READ_PREFIXES = (
    "/v2/products",
    "/v2/l2orderbook",
    "/v2/tickers",
    "/v2/positions",
    "/v2/wallet/balances",
    "/v2/history/candles",
)
_HISTORY_PREFIXES = ("/v2/orders/history", "/v2/fills", "/v2/wallet/transactions")


def weight_for(method: str, path: str) -> int:
    """Weight Delta charges for one call (docs, Rate Limits section); unknown endpoints cost 1."""
    verb = method.upper()
    if path.startswith("/v2/orders/batch"):
        return _BATCH_WEIGHT
    if path.startswith(_HISTORY_PREFIXES):
        return _HISTORY_WEIGHT
    if path.startswith("/v2/orders") and verb in ("POST", "PUT", "DELETE"):
        return _ORDER_WRITE_WEIGHT
    if path.startswith("/v2/positions/change_margin") and verb == "POST":
        return _ORDER_WRITE_WEIGHT
    if verb == "GET" and (path.startswith(_READ_PREFIXES) or path == "/v2/orders"):
        return _READ_WEIGHT
    return _OTHER_WEIGHT


class RateLimiter:
    """Fixed-window weight budget. ``acquire`` waits instead of letting a request trip Delta's limit."""

    def __init__(
        self,
        budget: int = DEFAULT_BUDGET,
        window_seconds: float = WINDOW_SECONDS,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._budget = budget
        self._window = window_seconds
        self._clock = clock
        self._sleep = sleep
        self._window_start: float | None = None
        self._used = 0
        self._paused_until = 0.0
        self._lock = asyncio.Lock()

    @property
    def budget(self) -> int:
        return self._budget

    @property
    def remaining(self) -> int:
        self._roll(self._clock())
        return self._budget - self._used

    def _roll(self, now: float) -> None:
        if self._window_start is None or now >= self._window_start + self._window:
            self._window_start = now
            self._used = 0

    async def acquire(self, weight: int) -> None:
        """Wait until ``weight`` fits in the current window (or a 429 pause is over), then spend it."""
        if weight > self._budget:
            raise ValueError(f"weight {weight} exceeds the whole budget {self._budget}")
        async with self._lock:
            while True:
                now = self._clock()
                if now < self._paused_until:
                    await self._sleep(self._paused_until - now)
                    continue
                self._roll(now)
                if self._used + weight <= self._budget:
                    self._used += weight
                    return
                window_start = self._window_start if self._window_start is not None else now
                await self._sleep(window_start + self._window - now)

    def pause_for_reset(self, reset_ms: int | float) -> None:
        """After a 429: stop sending until Delta's window resets, then start a fresh local window."""
        until = self._clock() + max(float(reset_ms), 0.0) / 1000.0
        self._paused_until = max(self._paused_until, until)
        self._window_start = None
        self._used = 0
