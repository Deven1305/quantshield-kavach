"""Feeds Delta's WebSocket messages into the state cache on the testnet venue.

Private socket: ``orders`` (open/closed bookkeeping) and ``v2/user_trades`` (fills, attributed to the principal whose
order it was). Public socket: ``mark_price`` and ``ticker`` (marks, option delta, mark IV). Every message also proves
the feed is alive for the staleness guard. Fills of orders KAVACH did not place (for example from Delta's web UI) go to
a default principal, so the account's exposure is never invisible to the gate.

The feed is supervised: a failed start-up seed (a refused key or IP, a network error) or a socket that stops is retried
for as long as the server runs, and until it runs again the state is stale, so the gate refuses new risk meanwhile.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from kavach.delta.models import Position, Product
from kavach.delta.rest import DeltaRest
from kavach.delta.ws import DeltaWS
from kavach.state.cache import StateCache

log = logging.getLogger("kavach.feed")

RETRY_SECONDS = (5.0, 10.0, 30.0, 60.0)
STEADY_SECONDS = 120.0  # a run that lasted this long retries from the shortest wait again


@dataclass(frozen=True)
class FeedHealth:
    """What the console shows about the gate's own feed: following it since when, or why it stopped and when the
    next try is due."""

    following: bool = False
    since: float | None = None
    error: str | None = None
    failures: int = 0
    retry_at: float | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def describe(exc: BaseException) -> str:
    """The kind of failure and Delta's code (such as ip_not_whitelisted_for_api_key), short enough for a public page
    and free of URLs; the server log keeps the full message."""
    code = getattr(exc, "code", None)
    return f"{type(exc).__name__} ({code})" if code else type(exc).__name__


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


def market_symbols(
    products: Iterable[Product], underlyings: Sequence[str], *, also_perps: Sequence[str] = ()
) -> tuple[list[str], list[str]]:
    """(mark_price symbols, ticker symbols) for the underlyings our lanes trade: perps, plus their option chains.
    ``also_perps`` adds the marks of other perpetuals (the console's watchlist): an order for a coin no lane trades is
    then refused for its lane, with that reason, instead of as unpriced."""
    wanted = set(underlyings)
    products = list(products)
    perps = sorted({p.symbol for p in products if p.is_perpetual and p.underlying in wanted})
    chains = sorted({c for p in products if p.underlying in wanted and (c := option_chain(p))})
    extra = {p.symbol for p in products if p.is_perpetual and p.symbol in set(also_perps)}
    return [f"MARK:{s}" for s in sorted({*perps, *extra})], perps + chains


class DeltaStateFeed:
    def __init__(
        self,
        cache: StateCache,
        *,
        default_principal: str,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._cache = cache
        self._default = default_principal
        self._clock = clock
        self._sleep = sleep
        self.health = FeedHealth()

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
        """Follow the sockets until one stops, then stop them all and raise why. Prices from the public socket alone
        must not keep the state fresh while the private one, which brings the fills, is down: the state goes stale
        instead, and the gate refuses new risk until :meth:`follow` starts the feed again."""

        async def consume(ws: DeltaWS) -> None:
            async for message in ws.messages():
                self.handle(message)

        if not sockets:
            return
        tasks = [asyncio.create_task(consume(ws)) for ws in sockets]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        for task in done:
            error = None if task.cancelled() else task.exception()
            if error is not None:
                raise error

    async def follow(
        self,
        rest: DeltaRest,
        *sockets: DeltaWS,
        retry: Sequence[float] = RETRY_SECONDS,
        steady: float = STEADY_SECONDS,
    ) -> None:
        """Seed from REST, then follow the sockets; when either step fails (a refused key or IP, a network error, a
        socket that stops), wait and do both again, for as long as the server runs. Nothing is trusted before a run
        is seeded, so a failed start leaves the state stale (the gate fails safe) rather than half-known, and the gate
        recovers by itself once Delta answers again, for example after the machine's IP is whitelisted."""
        attempt = 0
        while True:
            started = self._clock()
            try:
                seeded = await self.seed(rest)
                self.health = FeedHealth(following=True, since=self._clock(), failures=self.health.failures)
                log.info("state seeded with %d positions; following the sockets", seeded)
                await self.run(*sockets)
                error, detail = "a socket closed", "a socket closed"
            except Exception as exc:  # retried below; meanwhile the state goes stale and the gate fails safe
                error, detail = describe(exc), f"{type(exc).__name__}: {exc}"
            if self._clock() - started >= steady:
                attempt = 0
            wait = retry[min(attempt, len(retry) - 1)]
            attempt += 1
            self.health = FeedHealth(error=error, failures=self.health.failures + 1, retry_at=self._clock() + wait)
            log.warning("state feed stopped (%s); starting it again in %.0f s", detail, wait)
            await self._sleep(wait)
