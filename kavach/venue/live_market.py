"""Live market data from Delta India's public tickers: real prices for paper trading and the console's market view.

Unsigned public GETs only. Rule 1 allows them on production, and the client here is built without keys, so it cannot
sign (the signer refuses production hosts in any case). Two calls cover what KAVACH follows:
- every perpetual's ticker, every ``perp_every`` seconds;
- every option ticker of the followed underlyings, every ``option_every`` seconds.
Each call costs 3 weight of the IP's 20,000 per 5 minutes, so a 1.5 s poll stays under 4% of the budget.

The class offers the interface the exchange simulator reads (``mark``, ``delta``, ``price``, ``minute_range``,
``products``), so ``PaperVenue`` can fill orders on live prices with the replay's matching code.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections import deque
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any

from kavach.delta.models import CALL, FUTURES, PERPETUAL, PUT, Product
from kavach.delta.rest import DeltaRest

log = logging.getLogger("kavach.live_market")

PRODUCTION_SOURCE = "Delta India (live, public prices)"
TESTNET_SOURCE = "Delta India testnet (live)"
# What the console's market view lists, in this order; every other followed symbol is still priced for the gate.
WATCHLIST = ("BTCUSD", "ETHUSD", "SOLUSD", "XRPUSD", "BNBUSD", "AVAXUSD", "LTCUSD", "BCHUSD")
PERP_UNDERLYINGS = ("BTC", "ETH", "SOL", "XRP", "BNB", "AVAX", "LTC", "BCH", "DOGE", "ADA")
OPTION_UNDERLYINGS = ("BTC",)
OPTION_EXPIRIES = 3  # paper trading keeps the nearest option expiries, not the whole chain
RANGE_SECONDS = 60.0


def _num(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None  # NaN is not a price


@dataclass(frozen=True)
class Quote:
    """One symbol's public ticker, as Delta sent it (percentages are Delta's, already in percent)."""

    symbol: str
    mark: float
    ts: float
    kind: str = PERPETUAL
    underlying: str = ""
    last: float | None = None
    bid: float | None = None
    ask: float | None = None
    spot: float | None = None
    change_24h_pct: float | None = None
    high_24h: float | None = None
    low_24h: float | None = None
    volume_usd: float | None = None
    open_interest_usd: float | None = None
    funding_rate_pct: float | None = None
    delta: float | None = None
    mark_iv: float | None = None
    band_low: float | None = None
    band_high: float | None = None
    tick: float | None = None

    @classmethod
    def from_ticker(cls, item: Mapping[str, Any], now: float) -> Quote | None:
        mark = _num(item.get("mark_price"))
        symbol = item.get("symbol")
        if mark is None or mark <= 0 or not symbol:
            return None
        quotes = item.get("quotes") or {}
        greeks = item.get("greeks") or {}
        band = item.get("price_band") or {}
        kind = str(item.get("contract_type") or "")
        is_option = kind in (CALL, PUT)
        iv = _num(quotes.get("mark_iv"))
        return cls(
            symbol=str(symbol),
            mark=mark,
            ts=now,
            kind=kind,
            underlying=str(item.get("underlying_asset_symbol") or ""),
            last=_num(item.get("close")),
            bid=_num(quotes.get("best_bid")),
            ask=_num(quotes.get("best_ask")),
            spot=_num(item.get("spot_price")),
            change_24h_pct=_num(item.get("mark_change_24h")),
            high_24h=_num(item.get("mark_high_24h")) or _num(item.get("high")),
            low_24h=_num(item.get("mark_low_24h")) or _num(item.get("low")),
            volume_usd=_num(item.get("turnover_usd")),
            open_interest_usd=_num(item.get("oi_value_usd")),
            funding_rate_pct=None if is_option else _num(item.get("funding_rate")),
            delta=_num(greeks.get("delta")) if is_option else None,
            mark_iv=iv if is_option and iv is not None and iv > 0 else None,
            band_low=_num(band.get("lower_limit")),
            band_high=_num(band.get("upper_limit")),
            tick=_num(item.get("tick_size")),
        )

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def option_expiry(product: Product) -> str | None:
    """The settlement date (YYYY-MM-DD) of an option, used to keep the nearest expiries."""
    if not product.settlement_time:
        return None
    try:
        return datetime.fromisoformat(product.settlement_time.replace("Z", "+00:00")).astimezone(UTC).date().isoformat()
    except ValueError:
        return None


def pick_products(
    products: Iterable[Product],
    *,
    perp_underlyings: Sequence[str] = PERP_UNDERLYINGS,
    option_underlyings: Sequence[str] = OPTION_UNDERLYINGS,
    expiries: int = OPTION_EXPIRIES,
) -> list[Product]:
    """The live products paper trading offers: the main perpetuals and the nearest option expiries."""
    products = list(products)  # read twice below; a generator would be empty the second time
    perps = [p for p in products if p.contract_type == PERPETUAL and p.underlying in perp_underlyings]
    options = [p for p in products if p.is_option and p.underlying in option_underlyings and option_expiry(p)]
    keep = sorted({option_expiry(p) for p in options})[:expiries]
    return perps + [p for p in options if option_expiry(p) in keep]


class LiveMarket:
    """The latest public ticker of every followed symbol, refreshed by ``run``."""

    def __init__(
        self,
        rest: DeltaRest,
        *,
        source: str,
        products: Iterable[Product] = (),
        option_underlyings: Sequence[str] = OPTION_UNDERLYINGS,
        perp_every: float = 1.5,
        option_every: float = 5.0,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.rest = rest
        self.source = source
        self.products: dict[str, Product] = {p.symbol: p for p in products}
        self._option_underlyings = tuple(option_underlyings)
        self._perp_every = perp_every
        self._option_every = option_every
        self._clock = clock
        self._quotes: dict[str, Quote] = {}
        self._history: dict[str, deque[tuple[float, float]]] = {}
        self.last_update: float | None = None
        self.errors = 0
        self.listeners: list[Callable[[list[Quote]], None]] = []

    # ------------------------------------------------------------------ loading and polling

    async def load_products(self) -> list[Product]:
        """The products paper trading offers (live perpetuals and the nearest option expiries)."""
        kinds = [PERPETUAL, CALL, PUT] if self._option_underlyings else [PERPETUAL]
        raw = await self.rest.get_products(contract_types=kinds, states=["live"])
        chosen = pick_products(
            (Product.from_api(p) for p in raw if p.get("symbol")), option_underlyings=self._option_underlyings
        )
        self.products = {p.symbol: p for p in chosen}
        return chosen

    def apply(self, items: Iterable[Mapping[str, Any]], now: float | None = None) -> list[Quote]:
        """Store the tickers of followed symbols (every symbol when no product list is set)."""
        now = self._clock() if now is None else now
        updated = []
        for item in items:
            quote = Quote.from_ticker(item, now)
            if quote is None or (self.products and quote.symbol not in self.products):
                continue
            self._quotes[quote.symbol] = quote
            history = self._history.setdefault(quote.symbol, deque())
            history.append((now, quote.mark))
            while history and history[0][0] < now - RANGE_SECONDS:
                history.popleft()
            updated.append(quote)
        if updated:
            self.last_update = now
            for listener in self.listeners:
                listener(updated)
        return updated

    async def refresh_perps(self) -> int:
        payload = await self.rest.get_tickers(contract_types=[PERPETUAL])
        return len(self.apply(self.rest.result(payload) or []))

    async def refresh_options(self) -> int:
        if not self._option_underlyings:
            return 0
        payload = await self.rest.get_tickers(
            contract_types=[CALL, PUT], underlying_asset_symbols=list(self._option_underlyings)
        )
        return len(self.apply(self.rest.result(payload) or []))

    async def _poll(self, refresh: Callable[[], Any], every: float) -> None:
        while True:
            try:
                await refresh()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # the next poll retries; the state goes stale meanwhile and the gate fails safe
                self.errors += 1
                log.warning("live prices not refreshed: %s", type(exc).__name__)
            await asyncio.sleep(every)

    async def run(self) -> None:
        polls = [asyncio.create_task(self._poll(self.refresh_perps, self._perp_every))]
        if self._option_underlyings:
            polls.append(asyncio.create_task(self._poll(self.refresh_options, self._option_every)))
        try:
            await asyncio.gather(*polls)
        finally:
            for task in polls:
                task.cancel()
            for task in polls:
                with contextlib.suppress(asyncio.CancelledError):
                    await task

    # ------------------------------------------------------------------ reads

    def quote(self, symbol: str) -> Quote | None:
        return self._quotes.get(symbol)

    def quotes(self) -> list[Quote]:
        return list(self._quotes.values())

    def age(self, now: float | None = None) -> float | None:
        if self.last_update is None:
            return None
        return max(0.0, (self._clock() if now is None else now) - self.last_update)

    def mark(self, symbol: str, t: float | None = None) -> float | None:
        quote = self._quotes.get(symbol)
        return quote.mark if quote is not None else None

    def _underlying_in_btc(self, underlying: str) -> float | None:
        if underlying == "BTC":
            return 1.0
        price, btc = self.mark(f"{underlying}USD"), self.price()
        if price is None or not btc:
            return None
        return price / btc

    def delta(self, symbol: str, t: float | None = None) -> float | None:
        """BTC-equivalent delta per unit of the underlying (1.0 for a BTC perpetual), so one contract's BTC delta is
        ``contract_value * delta`` for every product, as in the replay."""
        product = self.products.get(symbol)
        quote = self._quotes.get(symbol)
        if product is None or quote is None:
            return None
        if product.contract_type in (PERPETUAL, FUTURES):
            unit = 1.0
        elif quote.delta is not None:
            unit = quote.delta
        else:
            return None
        ratio = self._underlying_in_btc(product.underlying)
        return None if ratio is None else unit * ratio

    def price(self, t: float | None = None) -> float:
        """BTC's price: the BTCUSD perpetual's spot index, or its mark."""
        quote = self._quotes.get("BTCUSD")
        if quote is None:
            return 0.0
        return quote.spot or quote.mark

    def minute_range(self, t: float | None = None, symbol: str = "BTCUSD") -> float:
        history = self._history.get(symbol)
        if not history:
            return 0.0
        marks = [m for _, m in history]
        return max(marks) - min(marks)

    def iv(self, t: float | None = None) -> float:
        """The median option mark IV across the followed chain (shown only; each option uses its own IV)."""
        ivs = sorted(q.mark_iv for q in self._quotes.values() if q.mark_iv)
        return ivs[len(ivs) // 2] if ivs else 0.0

    def snapshot(self, symbols: Sequence[str] = WATCHLIST) -> dict[str, Any]:
        """The console's market view: the watchlist's quotes, where the prices come from and how old they are."""
        return {
            "source": self.source,
            "age_seconds": None if (age := self.age()) is None else round(age, 2),
            "errors": self.errors,
            "quotes": [self._quotes[s].as_dict() for s in symbols if s in self._quotes],
        }
