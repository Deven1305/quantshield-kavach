"""Delta WebSocket messages (shapes from the docs) update the state cache; start-up seeding from REST."""

from decimal import Decimal

import httpx
import respx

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
