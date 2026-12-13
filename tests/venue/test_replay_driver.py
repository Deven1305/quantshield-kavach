"""The replay driver: a fast clock, deferred fills booked to the order's owner, and the feed into KAVACH's state."""

from decimal import Decimal

from kavach.sims.catalog import default_catalog
from kavach.state.cache import StateCache
from kavach.venue.replay_driver import REPLAY_START, ReplayClock, build_replay_venue, feed_state, owner_fills


class Mono:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def test_the_replay_clock_runs_faster_than_the_wall():
    mono = Mono()
    clock = ReplayClock(speed=60, monotonic=mono)
    assert clock() == REPLAY_START
    mono.now += 2.5
    assert clock() == REPLAY_START + 150


async def test_fills_reach_the_owner_after_the_gate_records_the_order():
    mono = Mono()
    clock = ReplayClock(speed=60, monotonic=mono)
    products = {p.symbol: p for p in default_catalog()}
    state = StateCache(clock=clock, product_lookup=products.get)
    venue = build_replay_venue(clock)
    venue.on_fill = owner_fills(state, default="riya-7f2a")
    reply = await venue.forward(
        "POST", "/v2/orders", body={"product_symbol": "BTCUSD", "size": 10, "side": "buy", "order_type": "market_order"}
    )
    state.record_accepted("agent-01", str(reply.payload["result"]["id"]))  # what the gate does after the venue answers
    assert state.snapshot("agent-01").positions == {}  # deferred: not booked inside the order call
    venue.advance(clock())
    assert state.snapshot("agent-01").positions["BTCUSD"].size == 10
    feed_state(state, venue.market, ["BTCUSD", "P-BTC-112000-171025"], clock())
    view = state.market_view()
    assert view.mark("BTCUSD") == Decimal(str(round(venue.market.price(clock()), 6)))
    assert not state.is_stale()
