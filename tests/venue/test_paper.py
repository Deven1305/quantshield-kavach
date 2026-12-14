"""Paper trading on live prices: fills at the live touch, resting limits, no fill without a price, the account view."""

from decimal import Decimal

import pytest

from kavach.delta.models import Product
from kavach.delta.rest import DeltaRest
from kavach.state.cache import StateCache
from kavach.venue.live_market import LiveMarket
from kavach.venue.paper import PaperVenue, feed_live_state
from kavach.venue.replay_driver import owner_fills

BTC = Product(
    id=27, symbol="BTCUSD", contract_type="perpetual_futures", contract_value=Decimal("0.001"),
    tick_size=Decimal("0.5"), underlying="BTC",
)  # fmt: skip
ETH = Product(
    id=3136, symbol="ETHUSD", contract_type="perpetual_futures", contract_value=Decimal("0.01"),
    tick_size=Decimal("0.05"), underlying="ETH",
)  # fmt: skip


class Clock:
    now = 1_797_000_000.0

    def __call__(self) -> float:
        return self.now


def tick(symbol, mark, bid=None, ask=None, underlying="BTC"):
    return {
        "symbol": symbol,
        "contract_type": "perpetual_futures",
        "underlying_asset_symbol": underlying,
        "mark_price": str(mark),
        "quotes": {"best_bid": None if bid is None else str(bid), "best_ask": None if ask is None else str(ask)},
    }


async def paper():
    clock = Clock()
    market = LiveMarket(DeltaRest("https://api.india.delta.exchange"), source="test", products=[BTC, ETH], clock=clock)
    market.apply([tick("BTCUSD", 50_000, 49_999.5, 50_000.5)])
    venue = PaperVenue(market, clock=clock)
    await venue.load_products()
    return clock, market, venue


async def order(v, **body):
    return await v.forward("POST", "/v2/orders", body={"order_type": "market_order", **body})


async def test_market_orders_fill_at_the_live_touch():
    _, _, v = await paper()
    buy = await order(v, product_symbol="BTCUSD", side="buy", size=10)
    assert buy.ok and buy.payload["result"]["state"] == "closed" and v.fills[-1].price == 50_000.5
    sell = await order(v, product_id=27, side="sell", size=4)
    assert sell.ok and v.fills[-1].price == 49_999.5 and v.positions["BTCUSD"].size == 6


async def test_limits_rest_until_the_live_mark_crosses_them():
    clock, market, v = await paper()
    resting = await order(v, product_symbol="BTCUSD", side="buy", size=2, order_type="limit_order", limit_price="49000")
    assert resting.ok and resting.payload["result"]["state"] == "open"
    v.advance(clock())
    assert not v.fills
    clock.now += 2
    market.apply([tick("BTCUSD", 48_990, 48_989.5, 48_990.5)])
    v.advance(clock())
    assert v.fills[-1].price == 49_000.0 and v.positions["BTCUSD"].size == 2 and not v.open_orders


async def test_no_live_price_means_no_fill():
    _, _, v = await paper()
    reply = await order(v, product_symbol="ETHUSD", side="buy", size=1)
    assert reply.status_code == 503 and reply.payload["error"]["code"] == "no_live_price" and not v.fills


async def test_tickers_answer_in_deltas_shape_from_live_quotes():
    _, _, v = await paper()
    reply = await v.forward("GET", "/v2/tickers/BTCUSD")
    assert reply.ok and reply.result["mark_price"] == "50000.0" and reply.result["quotes"]["best_ask"] == "50000.5"
    products = await v.forward("GET", "/v2/products")
    assert {p["symbol"] for p in products.result} == {"BTCUSD", "ETHUSD"}


async def test_fills_reach_kavachs_state_for_the_orders_owner():
    clock, market, v = await paper()
    state = StateCache(clock=clock, product_lookup={"BTCUSD": BTC, "ETHUSD": ETH}.get, require_feed=True)
    v.on_fill = owner_fills(state, default="fleet")
    reply = await order(v, product_symbol="BTCUSD", side="buy", size=3)
    state.record_accepted("desk", str(reply.result["id"]))
    feed_live_state(state, market.quotes())
    v.advance(clock())  # immediate fills are delivered on the next advance, after the gate recorded the owner
    snap = state.snapshot("desk")
    assert snap.positions["BTCUSD"].size == 3 and not snap.stale


async def test_the_account_view_marks_positions_to_the_live_price():
    _, market, v = await paper()
    await order(v, product_symbol="BTCUSD", side="buy", size=10)
    market.apply([tick("BTCUSD", 51_000, 50_999.5, 51_000.5)])
    acct = v.account(inr_per_usd=85.0)
    pos = acct["positions"][0]
    assert pos["symbol"] == "BTCUSD" and pos["size"] == 10
    assert pos["upl_usd"] == pytest.approx(10 * 0.001 * 999.5, abs=0.01)
    assert acct["equity_usd"] == pytest.approx(acct["balance_usd"] + acct["unrealized_usd"])
    assert acct["fills"][0]["side"] == "buy" and acct["prices"]["source"] == "test"


async def test_open_orders_carry_the_key_that_sent_them():
    clock, _, v = await paper()
    state = StateCache(clock=clock, product_lookup={"BTCUSD": BTC}.get)
    reply = await order(v, product_symbol="BTCUSD", side="buy", size=1, order_type="limit_order", limit_price="40000")
    state.record_accepted("desk", str(reply.result["id"]))
    acct = v.account(inr_per_usd=85.0, owner_of=state.owner_of)
    assert acct["open_orders"][0]["principal"] == "desk"
