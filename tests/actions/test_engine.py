"""The engine puts the mode into the gate first, then runs each side effect once."""

from decimal import Decimal

from kavach.gateway import reasons as R
from kavach.sims.principals import RIYA_ID
from kavach.watch.ladder import FROZEN, L2, L3, L4, NORMAL, Transition

from .conftest import T0

PUT = "P-BTC-112000-171025"


def move(to_mode, from_mode=NORMAL, cause="test"):
    return Transition(RIYA_ID, T0, from_mode, to_mode, cause, {"why": "test"})


async def test_l3_lets_only_risk_reducing_orders_through_and_cancels_risk_increasing_ones(gateway, engine):
    gateway.state.set_position(RIYA_ID, "BTCUSD", 100, Decimal("100000"))
    record = engine.apply(move(L3))
    assert record.lane_mode == L3 and gateway.store.principal(RIYA_ID).lane_mode == L3
    await engine.idle()
    opening = await gateway.place_order(
        RIYA_ID, {"product_symbol": PUT, "size": 100, "side": "sell", "order_type": "limit_order", "limit_price": "500"}
    )
    assert opening.status_code == 403 and opening.payload["error"]["reasons"] == [R.NOT_RISK_REDUCING]
    close = {
        "product_symbol": "BTCUSD",
        "size": 10,
        "side": "sell",
        "order_type": "limit_order",
        "limit_price": "99000",
        "reduce_only": True,
    }
    assert (await gateway.place_order(RIYA_ID, close)).status_code == 200
    cancels = [c for c in gateway.venue.calls if c.path == "/v2/orders/all"]
    assert len(cancels) == 1 and cancels[0].body["cancel_reduce_only_orders"] is False
    kinds = [e.data["kind"] for e in gateway.bus.recent("action")]
    assert kinds == ["cancel_risk_increasing"]
    assert engine.apply(move(L3)).lane_mode == L3  # repeated: no second cancel
    await engine.idle()
    assert len([c for c in gateway.venue.calls if c.path == "/v2/orders/all"]) == 1
    assert [e.data["to_mode"] for e in gateway.bus.recent("ladder")] == [L3]


async def test_l2_throttles_at_the_lane_pace_and_leaving_l2_removes_it(gateway, engine):
    engine.apply(move(L2))
    order = {"product_symbol": PUT, "size": 100, "side": "sell", "order_type": "limit_order", "limit_price": "500"}
    codes = [(await gateway.place_order(RIYA_ID, order)).status_code for _ in range(3)]
    assert codes == [200, 200, 403]  # Riya's lane pace is 20 a minute: two tokens, then THROTTLED
    assert engine.throttles.active()[RIYA_ID]["per_minute"] == 20
    engine.apply(move(NORMAL, from_mode=L2))
    assert engine.throttles.active() == {}
    assert [e.data["kind"] for e in gateway.bus.recent("action")] == ["throttle_on", "throttle_off"]


async def test_freeze_cancels_and_unknown_keys_are_ignored(gateway, engine):
    engine.apply(move(FROZEN))
    await engine.idle()
    assert gateway.store.principal(RIYA_ID).lane_mode == FROZEN
    assert engine.apply(Transition("nobody", T0, NORMAL, L3, "test")) is None


async def test_l4_runs_flatten_and_reports_it(gateway, engine):
    gateway.state.set_position(RIYA_ID, "BTCUSD", 100, Decimal("100000"))
    engine.apply(move(L4))
    await engine.idle()
    flatten = gateway.bus.recent("action")[-1].data
    assert flatten["kind"] == "flatten" and flatten["result"] == {"ok": True, "orders": 4, "residual": {}}
