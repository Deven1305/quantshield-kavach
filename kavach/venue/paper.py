"""Paper trading on Delta India's live prices: Delta's REST shapes and a simulated account, with real marks and quotes.

The matching and accounting are the replay simulator's (margin, fees, liquidation, reduce-only, post-only), fed by
``LiveMarket`` instead of historical candles:
- market orders and marketable limits fill at the live best ask (buys) or best bid (sells);
- resting limits fill at their price when the live mark crosses them.
Nothing is sent to any exchange. This lets KAVACH run on real market data without testnet keys, and it is the fallback
when the venue's IP cannot be whitelisted on the day.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Mapping
from decimal import Decimal
from typing import Any

from kavach.delta.models import PERPETUAL, Product
from kavach.state.cache import StateCache
from kavach.venue.base import VenueReply
from kavach.venue.live_market import LiveMarket, Quote
from kavach.venue.replay import Fill, ReplayConfig, ReplayVenue

PAPER_CAPITAL_USD = 10_000.0
FILLS_KEPT = 200


class PaperVenue(ReplayVenue):
    name = "paper"

    def __init__(
        self,
        market: LiveMarket,
        *,
        config: ReplayConfig | None = None,
        clock: Callable[[], float] = time.time,
        on_fill: Callable[[Fill], None] | None = None,
    ) -> None:
        super().__init__(
            market,  # type: ignore[arg-type]  # LiveMarket offers the reads the simulator makes
            clock=clock,
            config=config or ReplayConfig(capital_usd=PAPER_CAPITAL_USD),
            on_fill=on_fill,
            defer_fills=True,
        )
        self.live: LiveMarket = market

    async def aclose(self) -> None:
        await self.live.rest.aclose()

    async def load_products(self) -> list[Product]:
        if not self.live.products:
            await self.live.load_products()
        self._products = list(self.live.products.values())
        self._by_symbol = dict(self.live.products)
        self._by_id = {p.id: p for p in self._products}
        return list(self._products)

    # ------------------------------------------------------------------ prices

    def _taker_price(self, product: Product, side: str, t: float) -> float:
        quote = self.live.quote(product.symbol)
        if quote is None:
            return 0.0
        touch = quote.ask if side == "buy" else quote.bid
        if touch:
            return touch
        tick = float(product.tick_size)  # an empty side of the book: cross the mark by one tick
        return quote.mark + tick if side == "buy" else max(tick, quote.mark - tick)

    def _place(self, body: Mapping[str, Any], t: float) -> VenueReply:
        product = self._by_symbol.get(str(body.get("product_symbol"))) or self._by_id.get(
            int(body.get("product_id") or -1)
        )
        if product is not None and self.live.mark(product.symbol) is None:
            return self._reject("no_live_price", 503)  # never fill at a made-up price
        return super()._place(body, t)

    def _ticker(self, symbol: str, t: float) -> dict[str, Any]:
        quote = self.live.quote(symbol)
        if quote is None:
            return {"symbol": symbol, "mark_price": None}
        return ticker_json(quote)

    # ------------------------------------------------------------------ the console's account view

    def account(self, inr_per_usd: float, owner_of: Callable[[str], str | None] | None = None) -> dict[str, Any]:
        t = self.now()
        positions = []
        unrealized = 0.0
        for symbol, pos in self.positions.items():
            if not pos.size:
                continue
            product = self._by_symbol[symbol]
            mark = self.live.mark(symbol)
            cv = float(product.contract_value)
            upl = pos.size * cv * ((mark if mark is not None else pos.entry) - pos.entry)
            unrealized += upl
            positions.append(
                {
                    "symbol": symbol,
                    "size": pos.size,
                    "entry": round(pos.entry, 6),
                    "mark": mark,
                    "notional_usd": round(abs(pos.size) * cv * (mark or pos.entry), 2),
                    "upl_usd": round(upl, 2),
                }
            )
        balance = self.config.capital_usd + self.realized - self.fees
        margin = self._margin(self.positions, t, initial=False)
        fills = [
            {
                "ts": f.ts,
                "order_id": f.order_id,
                "symbol": f.symbol,
                "side": f.side,
                "size": f.size,
                "price": f.price,
                "fee_usd": round(f.fee, 4),
                "liquidation": f.liquidation,
            }
            for f in self.fills[-FILLS_KEPT:]
        ][::-1]
        return {
            "venue": self.name,
            "currency": "USD",
            "inr_per_usd": inr_per_usd,
            "capital_usd": self.config.capital_usd,
            "balance_usd": round(balance, 2),
            "unrealized_usd": round(unrealized, 2),
            "equity_usd": round(balance + unrealized, 2),
            "realized_usd": round(self.realized, 2),
            "fees_usd": round(self.fees, 2),
            "margin_used_usd": round(margin, 2),
            "available_usd": round(balance + unrealized - margin, 2),
            "liquidated_at": self.liquidated_at,
            "positions": positions,
            "open_orders": [
                {**order, "principal": owner_of(str(order["id"])) if owner_of else None}
                for order in self.open_orders.values()
            ],
            "fills": fills,
            "prices": {"source": self.live.source, "age_seconds": self.live.age()},
        }


def ticker_json(quote: Quote) -> dict[str, Any]:
    """A quote in the shape of Delta's ticker (the fields bots read), so a bot sees the same JSON as on Delta."""
    out: dict[str, Any] = {
        "symbol": quote.symbol,
        "contract_type": quote.kind,
        "mark_price": str(quote.mark),
        "spot_price": None if quote.spot is None else str(quote.spot),
        "close": quote.last,
        "mark_change_24h": None if quote.change_24h_pct is None else str(quote.change_24h_pct),
        "quotes": {
            "best_bid": None if quote.bid is None else str(quote.bid),
            "best_ask": None if quote.ask is None else str(quote.ask),
            "mark_iv": None if quote.mark_iv is None else str(quote.mark_iv),
        },
        "paper": True,
    }
    if quote.kind != PERPETUAL and quote.delta is not None:
        out["greeks"] = {"delta": str(quote.delta)}
    return out


def feed_live_state(state: StateCache, quotes: list[Quote]) -> None:
    """What the testnet's public socket gives KAVACH, from live tickers: marks, and option delta and IV. Each update
    proves the feed alive, so if Delta's prices stop coming the state goes stale and the gate fails safe (LiveMarket
    polls options only after a good perpetual poll, so options alone never keep stale perpetual marks alive)."""
    for quote in quotes:
        state.set_mark(quote.symbol, Decimal(str(quote.mark)))
        if quote.delta is not None or quote.mark_iv is not None:
            state.set_option_greeks(
                quote.symbol,
                delta=None if quote.delta is None else Decimal(str(quote.delta)),
                mark_iv=None if quote.mark_iv is None else Decimal(str(quote.mark_iv)),
            )
    if quotes:
        state.mark_feed_alive()


async def drive_paper(venue: PaperVenue, *, every_seconds: float = 0.5) -> None:
    """Fill resting orders the live mark crossed, deliver fills to KAVACH's state, check margin; until cancelled."""
    while True:
        venue.advance(venue.now())
        await asyncio.sleep(every_seconds)
