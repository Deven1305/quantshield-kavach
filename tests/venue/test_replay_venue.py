"""The replay venue: fills and slippage, resting and IOC limits, margin, the timeout trigger, liquidation."""

from decimal import Decimal

import pytest

from kavach.sims.catalog import default_catalog
from kavach.state.cache import StateCache
from kavach.venue.replay import ReplayConfig, ReplayVenue, principal_fills
from kavach.venue.replay_market import Candle, ReplayMarket

PRODUCTS = default_catalog()
T0 = 1_760_119_200.0  # 2025-10-10 18:00 UTC


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> float:
        return self.now


def flat_then(prices):
    """One candle a minute with a 200-wide range around each price (open = close = price)."""
    return ReplayMarket([Candle(T0 + 60 * i, p, p + 100, p - 100, p) for i, p in enumerate(prices)], PRODUCTS)


def venue(prices=(100_000,) * 10, **config):
    clock = Clock()
    return clock, ReplayVenue(flat_then(prices), clock=clock, config=ReplayConfig(**config))


async def place(v, **order):
    return await v.forward("POST", "/v2/orders", body={"order_type": "market_order", **order})


async def test_market_orders_fill_with_slippage_and_fees():
    _, v = venue()
    reply = await place(v, product_symbol="BTCUSD", side="buy", size=100)
    assert reply.ok and reply.payload["result"]["state"] == "closed"
    assert v.fills[0].price == pytest.approx(100_000 + 0.1 * 200)  # a tenth of the minute's range worse
    assert v.positions["BTCUSD"].size == 100 and v.fees == pytest.approx(100 * 0.001 * 100_020 * 0.0005)
    await place(v, product_symbol="BTCUSD", side="sell", size=100)
    assert v.positions["BTCUSD"].size == 0 and v.realized == pytest.approx(0.1 * (99_980 - 100_020))


async def test_limits_rest_or_cancel_and_post_only_never_crosses():
    clock, v = venue(prices=(100_000, 100_000, 98_000, 98_000))
    ioc = await place(
        v,
        product_symbol="BTCUSD",
        side="buy",
        size=10,
        order_type="limit_order",
        limit_price="99000",
        time_in_force="ioc",
    )
    assert ioc.payload["result"]["state"] == "cancelled" and not v.fills
    gtc = await place(v, product_symbol="BTCUSD", side="buy", size=10, order_type="limit_order", limit_price="99000")
    assert gtc.payload["result"]["state"] == "open" and len(v.open_orders) == 1
    clock.now = T0 + 120  # the price falls through the limit
    assert [f.price for f in v.advance(clock.now)] == [99_000.0] and v.open_orders == {}
    crossing = await place(
        v, product_symbol="BTCUSD", side="buy", size=1, order_type="limit_order", limit_price="99000", post_only=True
    )
    assert crossing.status_code == 400 and crossing.payload["error"]["code"] == "post_only_would_cross"


async def test_reduce_only_never_opens_and_is_capped():
    _, v = venue()
    assert (await place(v, product_symbol="BTCUSD", side="sell", size=5, reduce_only=True)).status_code == 400
    await place(v, product_symbol="BTCUSD", side="buy", size=10)
    await place(v, product_symbol="BTCUSD", side="sell", size=50, reduce_only=True)
    assert v.positions["BTCUSD"].size == 0 and v.fills[-1].size == 10


async def test_margin_refuses_what_the_account_cannot_carry():
    _, v = venue(capital_usd=1_000)  # 10x: at most 10,000 USD of notional
    assert (await place(v, product_symbol="BTCUSD", side="buy", size=95)).ok  # 9,500 USD
    refused = await place(v, product_symbol="BTCUSD", side="buy", size=10)
    assert refused.payload["error"]["code"] == "insufficient_margin" and v.rejected == {"insufficient_margin": 1}
    assert (await place(v, product_symbol="BTCUSD", side="sell", size=50)).ok  # shrinking is always allowed


async def test_a_timeout_answers_504_but_the_order_filled():
    clock, v = venue(timeouts=[(T0 + 60, T0 + 80)])
    clock.now = T0 + 65
    reply = await place(v, product_symbol="BTCUSD", side="sell", size=20)
    assert reply.status_code == 504 and reply.payload["error"]["code"] == "upstream_timeout"
    assert v.positions["BTCUSD"].size == -20  # the bug's trigger: it went through
    clock.now = T0 + 80
    assert (await place(v, product_symbol="BTCUSD", side="buy", size=20)).ok


async def test_liquidation_closes_everything_and_refuses_later_orders():
    clock, v = venue(prices=(100_000, 100_000, 111_000, 111_000), capital_usd=1_000)
    await place(v, product_symbol="BTCUSD", side="sell", size=90)  # short 0.09 BTC at 9x
    clock.now = T0 + 60
    assert v.advance(clock.now) == [] and not v.liquidated
    clock.now = T0 + 120  # +11%: the short loses about 990 USD of 1,000, under the 0.5% maintenance margin
    fills = v.advance(clock.now)
    assert v.liquidated and fills[-1].liquidation and v.positions["BTCUSD"].size == 0
    assert v.equity() < 0  # the liquidation itself costs a worse price and a 1% fee
    assert (await place(v, product_symbol="BTCUSD", side="buy", size=1)).payload["error"][
        "code"
    ] == "account_liquidated"
    assert v.summary()["liquidated_at"] == T0 + 120


async def test_fills_reach_kavach_state_and_routes_answer_in_delta_shapes():
    clock, v = venue()
    state = StateCache(clock=clock, product_lookup={p.symbol: p for p in PRODUCTS}.get)
    v._on_fill = principal_fills("riya", state.apply_fill)
    await place(v, product_symbol="P-BTC-112000-171025", side="sell", size=100)
    assert state.snapshot("riya").positions["P-BTC-112000-171025"].size == -100
    ticker = (await v.forward("GET", "/v2/tickers/P-BTC-112000-171025")).payload["result"]
    assert ticker["modelled"] is True and "delta" in ticker["greeks"] and float(ticker["quotes"]["mark_iv"]) > 0
    put_id = next(p.id for p in PRODUCTS if p.symbol == "P-BTC-112000-171025")
    pos = (await v.forward("GET", "/v2/positions", query={"product_id": put_id})).payload["result"]
    assert pos["size"] == -100
    assert v.net_delta_btc() > 0  # a short put is long delta
    assert (await v.forward("GET", "/v2/nowhere")).status_code == 404
    assert state.snapshot("riya").realized_usd == -Decimal(str(v.fees))  # only the fee so far
