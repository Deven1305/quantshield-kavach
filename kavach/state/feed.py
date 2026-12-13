"""Feeds Delta's WebSocket messages into the state cache on the testnet venue.

Private socket: ``orders`` (open/closed bookkeeping) and ``v2/user_trades`` (fills, attributed to the principal whose
order it was). Public socket: ``mark_price`` and ``ticker`` (marks, option delta, mark IV). Every message also proves
the feed is alive for the staleness guard. Fills of orders KAVACH did not place (for example from Delta's web UI) go to
a default principal, so the account's exposure is never invisible to the gate.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from kavach.delta.models import Position, Product
from kavach.delta.rest import DeltaRest
from kavach.delta.ws import DeltaWS
from kavach.state.cache import StateCache

log = logging.getLogger("kavach.feed")


def _decimal(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def option_chain(product: Product) -> str | None:
    """Delta's option-chain subscription symbol, ``ASSET-DDMMYY`` (for example ``BTC-171025``)."""
    if not product.is_option or not product.settlement_time:
        return None
    try:
        expiry = datetime.fromisoformat(product.settlement_time.replace("Z", "+00:00"))
    except ValueError:
        return None
    return f"{product.underlying}-{expiry:%d%m%y}"


def market_symbols(products: Iterable[Product], underlyings: Sequence[str]) -> tuple[list[str], list[str]]:
    """(mark_price symbols, ticker symbols) for the underlyings our lanes trade: perps, plus their option chains."""
    wanted = set(underlyings)
    products = list(products)
    perps = sorted({p.symbol for p in products if p.is_perpetual and p.underlying in wanted})
    chains = sorted({c for p in products if p.underlying in wanted and (c := option_chain(p))})
    return [f"MARK:{s}" for s in perps], perps + chains


class DeltaStateFeed:
    def __init__(self, cache: StateCache, *, default_principal: str) -> None:
        self._cache = cache
        self._default = default_principal

    def handle(self, message: Mapping[str, Any]) -> None:
        kind = message.get("type")
        if kind == "mark_price":
            price = _decimal(message.get("p"))
            if price is not None:
                self._cache.set_mark(str(message.get("sy", "")).removeprefix("MARK:"), price)
        elif kind == "ticker":
            for item in message.get("d") or []:
                self._ticker_item(item)
        elif kind == "v2/user_trades":
            self._fill(message)
        elif kind == "orders" and message.get("state") in ("closed", "cancelled"):
            self._cache.record_closed(str(message.get("order_id")))
        self._cache.mark_feed_alive()

    def _ticker_item(self, item: Mapping[str, Any]) -> None:
        symbol = str(item.get("s") or "")
        if not symbol:
            return
        mark = _decimal(item.get("m"))
        if mark is not None:
            self._cache.set_mark(symbol, mark)
        greeks = item.get("g") or []
        ivs = item.get("qiv") or []
        delta = _decimal(greeks[0]) if greeks else None
        mark_iv = _decimal(ivs[2]) if len(ivs) > 2 else None
        if delta is not None or mark_iv is not None:
            self._cache.set_option_greeks(symbol, delta=delta, mark_iv=mark_iv)

    def _fill(self, message: Mapping[str, Any]) -> None:
        price = _decimal(message.get("p"))
        size = _decimal(message.get("s"))
        side = message.get("S")
        symbol = message.get("sy")
        if price is None or size is None or side not in ("buy", "sell") or not symbol:
            log.warning("ignoring a malformed fill message")
            return
        owner = self._cache.owner_of(str(message.get("o"))) or self._default
        self._cache.apply_fill(owner, str(symbol), str(side), int(size), price)

    async def seed(self, rest: DeltaRest) -> int:
        """Start-up only: existing positions and open orders, all owned by the default principal."""
        count = 0
        for item in rest.result(await rest.get_margined_positions()) or []:
            position = Position.from_api(item)
            if position.size and position.entry_price is not None:
                self._cache.set_position(self._default, position.product_symbol, position.size, position.entry_price)
                count += 1
        for order in rest.result(await rest.get_open_orders()) or []:
            if order.get("id") is not None and self._cache.owner_of(str(order["id"])) is None:
                self._cache.record_accepted(self._default, str(order["id"]))
        return count

    async def run(self, *sockets: DeltaWS) -> None:
        async def consume(ws: DeltaWS) -> None:
            async for message in ws.messages():
                self.handle(message)

        await asyncio.gather(*(consume(ws) for ws in sockets))
