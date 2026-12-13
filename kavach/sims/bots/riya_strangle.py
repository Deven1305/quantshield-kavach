"""Riya's bot: a short BTC weekly strangle, delta-hedged with the perpetual every 5 minutes, and the retry bug.

The bug, as found in many retail bots: on any failed reply (a timeout, or a refusal) it resends the same order at once,
in a tight loop, with no backoff and no client_order_id, and it books a position only from replies that came back OK.
So an order that timed out but filled never enters the bot's own book, and every retry that also fills is a duplicate
it never knows about; its later hedges are computed from that wrong book.

The bot talks to an ``OrderClient``: straight to a venue (Bot A) or through KAVACH (Bot B). Everything else is equal.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from kavach.gateway.service import GatewayService
from kavach.venue.base import Venue

PERP = "BTCUSD"
CONTRACT_BTC = 0.001  # BTCUSD perpetual and BTC options: 0.001 BTC per contract


class OrderClient(Protocol):
    async def place(self, order: dict[str, Any]) -> tuple[int, Any]: ...

    async def delta(self, symbol: str) -> float: ...


class VenueClient:
    """Bot A: orders straight to the venue."""

    def __init__(self, venue: Venue) -> None:
        self._venue = venue

    async def place(self, order: dict[str, Any]) -> tuple[int, Any]:
        reply = await self._venue.forward("POST", "/v2/orders", body=order)
        return reply.status_code, reply.payload

    async def delta(self, symbol: str) -> float:
        return await _ticker_delta(self._venue, symbol)


class GatewayClient:
    """Bot B: orders through KAVACH's gate as its key; reads pass through to the venue, like the proxy's reads."""

    def __init__(self, gateway: GatewayService, principal: str) -> None:
        self._gateway = gateway
        self._principal = principal

    async def place(self, order: dict[str, Any]) -> tuple[int, Any]:
        result = await self._gateway.place_order(self._principal, order)
        return result.status_code, result.payload

    async def delta(self, symbol: str) -> float:
        return await _ticker_delta(self._gateway.venue, symbol)


async def _ticker_delta(venue: Venue, symbol: str) -> float:
    if symbol == PERP:
        return 1.0
    reply = await venue.forward("GET", f"/v2/tickers/{symbol}")
    return float(((reply.payload or {}).get("result") or {}).get("greeks", {}).get("delta") or 0.0)


@dataclass(frozen=True)
class StrangleConfig:
    put: str = "P-BTC-112000-171025"
    call: str = "C-BTC-126000-171025"
    size: int = 100  # contracts per leg: one lot
    hedge_every: float = 300.0  # seconds; hedges run when the clock crosses a multiple of it
    min_hedge: int = 5  # contracts
    retries: int = 30


@dataclass
class BotStats:
    sent: int = 0
    accepted: int = 0
    statuses: Counter[int] = field(default_factory=Counter)
    refusals: Counter[str] = field(default_factory=Counter)

    def as_dict(self) -> dict[str, Any]:
        return {
            "sent": self.sent,
            "accepted": self.accepted,
            "statuses": dict(self.statuses),
            "refusals": dict(self.refusals),
        }


class RiyaStrangle:
    def __init__(
        self, client: OrderClient, *, config: StrangleConfig | None = None, clock: Callable[[], float]
    ) -> None:
        self._client = client
        self.config = config or StrangleConfig()
        self._clock = clock
        self.book: Counter[str] = Counter()  # what the bot believes it holds, from OK replies only
        self.stats = BotStats()
        self.opened = False
        self.last_hedge: float | None = None

    async def _send(self, order: dict[str, Any]) -> bool:
        """The bug: resend on any failure, at once, up to ``retries`` times; book only an OK reply."""
        for _ in range(1 + self.config.retries):
            status, payload = await self._client.place(order)
            self.stats.sent += 1
            self.stats.statuses[status] += 1
            if status == 200:
                self.stats.accepted += 1
                signed = order["size"] if order["side"] == "buy" else -order["size"]
                self.book[order["product_symbol"]] += signed
                return True
            error = (payload or {}).get("error") or {}
            for reason in error.get("reasons") or [error.get("code") or str(status)]:
                self.stats.refusals[reason] += 1
        return False

    async def open(self) -> None:
        for symbol in (self.config.put, self.config.call):
            await self._send(
                {"product_symbol": symbol, "size": self.config.size, "side": "sell", "order_type": "market_order"}
            )
        self.opened = True
        self.last_hedge = self._clock()

    async def book_delta_btc(self) -> float:
        total = 0.0
        for symbol, size in self.book.items():
            if size:
                total += size * CONTRACT_BTC * await self._client.delta(symbol)
        return total

    async def hedge(self) -> None:
        delta = await self.book_delta_btc()
        contracts = round(abs(delta) / CONTRACT_BTC)
        self.last_hedge = self._clock()
        if contracts >= self.config.min_hedge:
            side = "sell" if delta > 0 else "buy"
            await self._send({"product_symbol": PERP, "size": contracts, "side": side, "order_type": "market_order"})

    async def step(self) -> None:
        if not self.opened:
            await self.open()
            return
        every = self.config.hedge_every
        if self.last_hedge is not None and self._clock() // every > self.last_hedge // every:
            await self.hedge()  # on the clock: 21:10, 21:15, 21:20 ...
