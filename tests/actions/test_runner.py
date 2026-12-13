"""The runner: denials and day loss on the bus and in the state become transitions the engine applies."""

from decimal import Decimal

from kavach.actions.runner import LadderRunner, build_ladder
from kavach.gateway.bus import Event
from kavach.sims.principals import RIYA_ID
from kavach.watch.ladder import FROZEN, L3, L4, NORMAL, LadderConfig

from .conftest import T0


def runner_for(gateway, engine, clock):
    ladder = build_ladder(gateway)
    ladder.config = LadderConfig(breach_seconds=5)
    return LadderRunner(ladder, engine, gateway, clock=clock)


async def test_a_hard_limit_denial_on_the_bus_restricts_the_key(gateway, engine, clock):
    runner = runner_for(gateway, engine, clock)
    big = {
        "product_symbol": "P-BTC-112000-171025",
        "size": 400,
        "side": "sell",
        "order_type": "limit_order",
        "limit_price": "500",
    }
    denied = await gateway.place_order(RIYA_ID, big)
    assert denied.status_code == 403
    event = gateway.bus.recent("decision")[-1]
    transition = runner.handle(event)
    assert (transition.to_mode, gateway.store.principal(RIYA_ID).lane_mode) == (L3, L3)
    assert runner.handle(Event(1, "metrics", T0, {})) is None


async def test_a_leaked_key_order_freezes(gateway, engine, clock):
    runner = runner_for(gateway, engine, clock)
    pepe = {"product_symbol": "PEPEUSD", "size": 10, "side": "buy", "order_type": "market_order"}
    await gateway.place_order(RIYA_ID, pepe)
    assert runner.handle(gateway.bus.recent("decision")[-1]).to_mode == FROZEN
    await engine.idle()


async def test_day_loss_at_the_cap_flattens_after_five_seconds_then_the_owner_resumes(gateway, engine, clock):
    runner = runner_for(gateway, engine, clock)
    gateway.state.apply_fill(RIYA_ID, "BTCUSD", "buy", 100, Decimal("100000"))
    gateway.state.set_mark("BTCUSD", Decimal("98000"))  # 0.1 BTC down 2,000 USD each: 17,000 rupees, over the cap
    assert gateway.state.snapshot(RIYA_ID).day_pnl_inr <= -15_000
    assert runner.check(T0) == []
    clock.now = T0 + 6
    [flatten] = runner.check(T0 + 6)
    assert flatten.to_mode == L4 and flatten.numbers["cap_inr"] == 15_000
    await engine.idle()
    assert gateway.state.snapshot(RIYA_ID).positions == {}  # flattened through the gate
    assert runner.resume(RIYA_ID).to_mode == NORMAL
    assert gateway.store.principal(RIYA_ID).lane_mode == NORMAL


async def test_a_trip_warns_look_alikes_at_l1_only(gateway, engine, clock):
    ladder = build_ladder(gateway)
    calls = []

    def on_trip(trip):
        calls.append(trip.key)
        return [("agent-01", "herd early warning: looks like riya-7f2a (similarity 0.90)")]

    runner = LadderRunner(ladder, engine, gateway, clock=clock, on_trip=on_trip)
    runner.force(RIYA_ID, L3)
    assert calls == [RIYA_ID] and ladder.mode("agent-01") == "L1_NUDGE"
    await engine.idle()
