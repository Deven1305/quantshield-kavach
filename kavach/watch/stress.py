"""Market stress from the mark price (live feed or replay): volatility spikes, drawdowns and wide spreads.

- Volatility: the 5-minute realized volatility of 1-minute log returns, as a z-score of its logarithm against the
  trailing 24 hours (log, because realized volatility is right-skewed: the raw z-score fires dozens of times on a calm
  day). Minutes with zero realized volatility (a flat feed) are left out of the baseline instead of floored, so the
  baseline does not depend on an arbitrary floor.
- Drawdown: the fall from the highest price of the last 30 minutes.
- Spread: the current bid-ask spread against its median over the last hour, when a quote is available.

Stress is on when z > 3, drawdown > 5% or spread > 4x median (``StressConfig``). On the October 2025 candles this stays
off on 8 and 9 October (highest z 2.92) and turns on at 20:52 UTC on 10 October (02:22 IST), 28 minutes before the
low at 21:20.
"""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

import numpy as np

VOL_SPIKE, DRAWDOWN, SPREAD_WIDE = "VOL_SPIKE", "DRAWDOWN", "SPREAD_WIDE"


@dataclass(frozen=True)
class StressConfig:
    vol_z: float = 3.0
    drawdown: float = 0.05
    spread_ratio: float = 4.0
    vol_minutes: int = 5
    baseline_minutes: int = 1440
    min_baseline_minutes: int = 120  # below this there is no volatility z-score yet
    high_minutes: int = 30
    spread_minutes: int = 60


@dataclass(frozen=True)
class StressReading:
    ts: float
    symbol: str
    price: float
    vol_z: float | None
    drawdown: float
    spread_ratio: float | None
    flags: tuple[str, ...]

    @property
    def stressed(self) -> bool:
        return bool(self.flags)

    def as_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "price": self.price,
            "vol_z": None if self.vol_z is None else round(self.vol_z, 2),
            "drawdown": round(self.drawdown, 4),
            "spread_ratio": None if self.spread_ratio is None else round(self.spread_ratio, 2),
            "flags": list(self.flags),
            "stressed": self.stressed,
        }


class StressDetector:
    def __init__(self, symbol: str = "BTCUSD", config: StressConfig | None = None) -> None:
        self.symbol = symbol
        self.config = cfg = config or StressConfig()
        self._minute: int | None = None
        self._current = math.nan
        self._closes: deque[float] = deque(maxlen=max(cfg.vol_minutes, cfg.high_minutes) + 1)
        self._log_rv: deque[float] = deque(maxlen=cfg.baseline_minutes)
        self._spreads: deque[tuple[float, float]] = deque()

    def _realized_vol(self, prices: list[float]) -> float | None:
        if len(prices) < self.config.vol_minutes + 1:
            return None
        returns = np.diff(np.log(prices[-(self.config.vol_minutes + 1) :]))
        return float(np.sqrt((returns**2).sum()))

    def _close_minute(self) -> None:
        self._closes.append(self._current)
        rv = self._realized_vol(list(self._closes))
        if rv is not None and rv > 0:
            self._log_rv.append(math.log(rv))

    def seed(self, closes: Iterable[tuple[float, float]]) -> None:
        """History before the live (or replay) start, as (ts, price) minute closes, so the z-score is ready at once."""
        for ts, price in closes:
            self.update(ts, price)

    def update(self, ts: float, price: float, spread: float | None = None) -> StressReading:
        cfg = self.config
        minute = int(ts // 60)
        if self._minute is not None and minute > self._minute and math.isfinite(self._current):
            self._close_minute()
        self._minute = minute
        self._current = float(price)

        prices = [*self._closes, self._current]
        vol_z = None
        rv = self._realized_vol(prices)
        if rv is not None and rv > 0 and len(self._log_rv) >= cfg.min_baseline_minutes:
            baseline = np.array(self._log_rv)
            spread_of_logs = float(baseline.std())
            if spread_of_logs > 0:
                vol_z = (math.log(rv) - float(baseline.mean())) / spread_of_logs
        high = max([*list(self._closes)[-(cfg.high_minutes - 1) :], self._current])
        drawdown = max(0.0, 1.0 - self._current / high)

        ratio = None
        if spread is not None and spread >= 0:
            while self._spreads and self._spreads[0][0] <= ts - cfg.spread_minutes * 60:
                self._spreads.popleft()
            if self._spreads:
                median = float(np.median([s for _, s in self._spreads]))
                ratio = spread / median if median > 0 else None
            self._spreads.append((ts, spread))

        flags = []
        if vol_z is not None and vol_z > cfg.vol_z:
            flags.append(VOL_SPIKE)
        if drawdown > cfg.drawdown:
            flags.append(DRAWDOWN)
        if ratio is not None and ratio > cfg.spread_ratio:
            flags.append(SPREAD_WIDE)
        return StressReading(ts, self.symbol, self._current, vol_z, drawdown, ratio, tuple(flags))
