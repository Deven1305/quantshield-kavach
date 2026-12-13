"""The replay's market: the real October 2025 mark price, minute by minute, and modelled option marks.

Inside each 1-minute mark candle the price follows a fixed path (open, then the extreme nearer the open's side, then the
other extreme, then close), so a replay is deterministic and still sees each minute's range. Option marks and deltas
come from Black-76 on that price with a scripted implied-volatility path: they are MODELLED, not historical, and every
screen that shows them must say so. Delta's option marks are per unit of the underlying, as here; one contract is
``contract_value`` of it.
"""

from __future__ import annotations

import bisect
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from kavach.delta.models import CALL, PERPETUAL, PUT, Product
from kavach.state.market import black76_delta, black76_price

MODELLED_NOTE = "option prices are modelled (Black-76 on the real BTC mark, scripted implied volatility)"


def utc(text: str) -> float:
    return datetime.fromisoformat(text).replace(tzinfo=UTC).timestamp()


@dataclass(frozen=True)
class Candle:
    start: float
    open: float
    high: float
    low: float
    close: float

    def price_at(self, seconds: float) -> float:
        """A down minute goes open, high, low, close; an up minute open, low, high, close (20 s per leg)."""
        first, second = (self.high, self.low) if self.close < self.open else (self.low, self.high)
        points = (self.open, first, second, self.close)
        x = min(max(seconds, 0.0), 60.0) / 20.0
        leg = min(int(x), 2)
        return points[leg] + (points[leg + 1] - points[leg]) * (x - leg)


@dataclass(frozen=True)
class IvPath:
    """Implied volatility through the crash, as (UTC time, vol) knots joined by straight lines (modelled)."""

    knots: tuple[tuple[float, float], ...] = (
        (utc("2025-10-10T00:00"), 0.45),
        (utc("2025-10-10T20:50"), 0.45),  # the price starts falling at 20:50 UTC
        (utc("2025-10-10T21:10"), 0.55),
        (utc("2025-10-10T21:20"), 0.95),  # the low
        (utc("2025-10-10T22:30"), 0.65),
    )

    def at(self, t: float) -> float:
        times = [k[0] for k in self.knots]
        if t <= times[0]:
            return self.knots[0][1]
        if t >= times[-1]:
            return self.knots[-1][1]
        i = bisect.bisect_right(times, t)
        (t0, v0), (t1, v1) = self.knots[i - 1], self.knots[i]
        return v0 + (v1 - v0) * (t - t0) / (t1 - t0)


def _expiry(product: Product) -> float | None:
    if not product.settlement_time:
        return None
    return datetime.fromisoformat(product.settlement_time.replace("Z", "+00:00")).timestamp()


class ReplayMarket:
    def __init__(self, candles: Sequence[Candle], products: Iterable[Product], *, iv: IvPath | None = None) -> None:
        if not candles:
            raise ValueError("the replay needs candles")
        self._candles = list(candles)
        self._starts = [c.start for c in self._candles]
        self.products = {p.symbol: p for p in products}
        self.iv_path = iv or IvPath()

    @classmethod
    def from_candles(
        cls, frame, products: Iterable[Product], *, start: float | None = None, end: float | None = None
    ) -> ReplayMarket:
        """From a frame with time, open, high, low and close (``kavach.sims.data.candles.load_candles``)."""
        columns = (frame["time"], frame["open"], frame["high"], frame["low"], frame["close"])
        rows = [
            Candle(float(t), float(o), float(h), float(lo), float(c))
            for t, o, h, lo, c in zip(*columns, strict=True)
            if (start is None or t >= start - 60) and (end is None or t <= end)
        ]
        return cls(rows, products)

    @property
    def start(self) -> float:
        return self._candles[0].start

    @property
    def end(self) -> float:
        return self._candles[-1].start + 60.0

    def candle(self, t: float) -> Candle:
        i = max(0, min(bisect.bisect_right(self._starts, t) - 1, len(self._candles) - 1))
        return self._candles[i]

    def price(self, t: float) -> float:
        c = self.candle(t)
        return c.price_at(t - c.start)

    def minute_range(self, t: float) -> float:
        c = self.candle(t)
        return c.high - c.low

    def iv(self, t: float) -> float:
        return self.iv_path.at(t)

    def closes(self, start: float, end: float) -> list[tuple[float, float]]:
        """(time, close) minute closes in [start, end): history to prime the stress detector."""
        return [(c.start + 60.0, c.close) for c in self._candles if start <= c.start < end]

    def _option_inputs(self, product: Product, t: float) -> tuple[float, float, float, bool]:
        expiry = _expiry(product)
        if product.strike_price is None or expiry is None:
            raise ValueError(f"{product.symbol} is not an option")
        years = max(expiry - t, 0.0) / (365.25 * 24 * 3600)
        return self.price(t), float(product.strike_price), years, product.contract_type == CALL

    def mark(self, symbol: str, t: float) -> float | None:
        product = self.products.get(symbol)
        if product is None:
            return None
        if product.contract_type == PERPETUAL:
            return self.price(t)
        if product.contract_type in (CALL, PUT):
            forward, strike, years, is_call = self._option_inputs(product, t)
            return black76_price(forward=forward, strike=strike, years=years, vol=self.iv(t), is_call=is_call)
        return None

    def delta(self, symbol: str, t: float) -> float | None:
        """Delta per unit of the underlying (1.0 for the perpetual)."""
        product = self.products.get(symbol)
        if product is None:
            return None
        if product.contract_type == PERPETUAL:
            return 1.0
        if product.contract_type in (CALL, PUT):
            forward, strike, years, is_call = self._option_inputs(product, t)
            return black76_delta(forward=forward, strike=strike, years=years, vol=self.iv(t), is_call=is_call)
        return None
