"""Delta WebSocket messages (shapes from the docs) update the state cache; start-up seeding from REST; the feed is
started again after any failure, and a half-dead feed never keeps the state fresh."""

import asyncio
from decimal import Decimal

import httpx
import pytest
import respx

from kavach.delta.errors import DeltaAuthError, DeltaIPNotWhitelisted
from kavach.delta.rest import DeltaRest
from kavach.sims.catalog import default_catalog
from kavach.state.cache import StateCache
from kavach.state.feed import DeltaStateFeed, market_symbols, option_chain

PRODUCTS = {p.symbol: p for p in default_catalog()}
TESTNET = "https://cdn-ind.testnet.deltaex.org"
NOW = 1_760_130_000.0


def make():
    cache = StateCache(clock=lambda: NOW, product_lookup=PRODUCTS.get, require_feed=True)
    return cache, DeltaStateFeed(cache, default_principal="riya-7f2a")


def test_mark_price_and_ticker_messages_set_marks_greeks_and_iv():
    cache, feed = make()
    feed.handle({"type": "mark_price", "sy": "MARK:BTCUSD", "p": "120000.5", "ts": 1})
    feed.handle(
        {
            "type": "ticker",
            "sy": "BTC-171025",
            "d": [
                {
                    "s": "P-BTC-112000-171025",
                    "m": "910.5",
                    "g": ["-0.31", "0.0001", "0", "-80", "0.7"],
                    "qiv": ["0.5", "0.48", "0.49"],
                }
            ],
        }
    )
    view = cache.market_view()
    assert view.marks["BTCUSD"] == Decimal("120000.5")
    assert view.marks["P-BTC-112000-171025"] == Decimal("910.5")
    assert view.option_deltas["P-BTC-112000-171025"] == Decimal("-0.31")
    assert view.mark_ivs["P-BTC-112000-171025"] == Decimal("0.49")
    assert not cache.is_stale()


def test_fills_are_attributed_to_the_order_owner_or_the_default_principal():
    cache, feed = make()
    cache.record_accepted("agent-01", "555")
    feed.handle({"type": "v2/user_trades", "sy": "BTCUSD", "o": 555, "S": "buy", "s": 3, "p": "120000"})
    feed.handle({"type": "v2/user_trades", "sy": "BTCUSD", "o": 777, "S": "sell", "s": 2, "p": "120100"})
    assert cache.snapshot("agent-01").positions["BTCUSD"].size == 3
    assert cache.snapshot("riya-7f2a").positions["BTCUSD"].size == -2


def test_closed_orders_and_malformed_fills():
    cache, feed = make()
    cache.record_accepted("riya-7f2a", "9")
    feed.handle({"type": "orders", "order_id": 9, "state": "cancelled"})
    feed.handle({"type": "v2/user_trades", "sy": "BTCUSD", "S": "buy"})  # no size or price: ignored
    state = cache.snapshot("riya-7f2a")
    assert state.open_orders == 0
    assert state.positions == {}


def test_subscription_symbols_cover_perps_and_option_chains():
    marks, tickers = market_symbols(PRODUCTS.values(), ["BTC"])
    assert marks == ["MARK:BTCUSD"]
    assert tickers == ["BTCUSD", "BTC-171025"]
    assert option_chain(PRODUCTS["BTCUSD"]) is None


def test_watchlist_perps_get_marks_so_their_orders_are_judged_by_the_lane():
    marks, tickers = market_symbols(PRODUCTS.values(), ["BTC"], also_perps=("SOLUSD", "NOPEUSD", "BTCUSD"))
    assert marks == ["MARK:BTCUSD", "MARK:SOLUSD"]  # a perpetual that exists, once; an unknown symbol is left out
    assert tickers == ["BTCUSD", "BTC-171025"]  # no option chains for coins no lane trades


@respx.mock
async def test_seed_loads_positions_and_open_orders_for_the_default_principal():
    respx.get(f"{TESTNET}/v2/positions/margined").mock(
        return_value=httpx.Response(
            200, json={"success": True, "result": [{"product_symbol": "BTCUSD", "size": -50, "entry_price": "119000"}]}
        )
    )
    respx.get(f"{TESTNET}/v2/orders").mock(
        return_value=httpx.Response(200, json={"success": True, "result": [{"id": 42}]})
    )
    cache, feed = make()
    async with DeltaRest(TESTNET, "key", "secret", client=httpx.AsyncClient()) as rest:
        assert await feed.seed(rest) == 1
    state = cache.snapshot("riya-7f2a")
    assert state.positions["BTCUSD"].size == -50
    assert state.open_orders == 1


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> float:
        return self.now


class Stop(Exception):
    """Ends a test's endless follow loop at a chosen wait."""


def scripted(clock, waits_before_stop):
    """A feed whose seed and run a test replaces, with a sleep that records each wait (and what the console showed
    then) and stops the loop after the given number of waits."""
    cache = StateCache(clock=clock, product_lookup=PRODUCTS.get, require_feed=True)
    waits, seen = [], []

    async def sleep(seconds):
        waits.append(seconds)
        seen.append(feed.health)
        clock.now += seconds
        if len(waits) == waits_before_stop:
            raise Stop

    feed = DeltaStateFeed(cache, default_principal="riya-7f2a", clock=clock, sleep=sleep)
    return feed, waits, seen


async def test_a_start_refused_by_delta_is_retried_until_it_answers():
    clock = Clock()
    feed, waits, seen = scripted(clock, 3)
    refused = DeltaIPNotWhitelisted(
        "GET /v2/positions/margined failed: HTTP 401", code="ip_not_whitelisted_for_api_key"
    )
    seeds = [refused, refused, None]

    async def seed(rest):
        step = seeds.pop(0)
        if step is not None:
            raise step
        return 0

    async def run(*sockets):
        seen.append(feed.health)
        clock.now += 30
        raise DeltaAuthError("WebSocket key-auth failed (ip_not_whitelisted)", code="ip_not_whitelisted")

    feed.seed, feed.run = seed, run
    with pytest.raises(Stop):
        await feed.follow(object())
    assert waits == [5.0, 10.0, 30.0]  # backing off, never giving up
    first, second, following, dropped = seen
    assert first.error == "DeltaIPNotWhitelisted (ip_not_whitelisted_for_api_key)" and first.failures == 1
    assert not second.following and second.failures == 2 and second.retry_at == NOW + 5.0 + 10.0
    assert following.following and following.error is None and following.failures == 2
    assert dropped.error == "DeltaAuthError (ip_not_whitelisted)" and dropped.failures == 3


async def test_a_long_run_starts_the_retries_from_the_shortest_wait_again():
    clock = Clock()
    feed, waits, _ = scripted(clock, 3)
    runs = [10, 10, 600]  # seconds each run lasts before a socket closes

    async def seed(rest):
        return 0

    async def run(*sockets):
        clock.now += runs.pop(0)

    feed.seed, feed.run = seed, run
    with pytest.raises(Stop):
        await feed.follow(object())
    assert waits == [5.0, 10.0, 5.0]
    assert feed.health.error == "a socket closed" and feed.health.failures == 3 and not feed.health.following


class FakeSocket:
    def __init__(self, messages, error=None) -> None:
        self._messages, self._error = messages, error
        self.closed = False

    async def messages(self):
        try:
            await asyncio.sleep(0)  # let every socket start before one fails
            for message in self._messages:
                yield message
            if self._error is not None:
                raise self._error
            await asyncio.Event().wait()  # a healthy socket: waits for more
        finally:
            self.closed = True


async def test_when_one_socket_fails_the_feed_stops_them_all():
    cache, feed = make()
    public = FakeSocket([{"type": "mark_price", "sy": "MARK:BTCUSD", "p": "120000"}])
    private = FakeSocket([], error=DeltaAuthError("WebSocket key-auth failed (ip_not_whitelisted)"))
    with pytest.raises(DeltaAuthError):
        await asyncio.wait_for(feed.run(private, public), timeout=2)
    assert cache.market_view().marks["BTCUSD"] == Decimal("120000")
    assert public.closed and private.closed  # prices alone must not keep the state fresh while fills go unseen
