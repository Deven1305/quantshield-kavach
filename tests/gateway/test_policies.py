"""Table-driven policy tests: at least one case per reason code, the allow cases, and the risk-reducing exceptions."""

import gc
import os
import statistics

import pytest

from kavach.gateway import reasons as R
from kavach.gateway.decision import DecisionEngine, OrderContext
from kavach.gateway.entities import EntityStore
from kavach.sims.catalog import BTCUSD, PEPEUSD, default_catalog
from kavach.sims.principals import AGENT, AGENT_ID, DEMO_PRINCIPALS, RIYA, RIYA_ID, STRATEGY_ID

PUT = "P-BTC-112000-171025"
CALL = "C-BTC-130000-171025"
ENGINE = DecisionEngine()


def store(**riya_changes):
    principals = [p.model_copy(update=riya_changes) if p.id == RIYA_ID and riya_changes else p for p in DEMO_PRINCIPALS]
    return EntityStore(principals, default_catalog())


def decide(principal, action, symbol, **ctx):
    snapshot = ctx.pop("_store", None) or store()
    return ENGINE.decide(snapshot.snapshot(), principal, action, symbol, OrderContext(**ctx))


IN_LANE = {"size": 100, "side": "sell", "order_type": "limit_order", "leverage_x100": 500, "pace_1m": 3}

CASES = [
    # (name, principal, action, symbol, context, expected reasons; () means allowed)
    ("in-lane short put", RIYA_ID, "PlaceOrder", PUT, IN_LANE, ()),
    ("in-lane short call", RIYA_ID, "PlaceOrder", CALL, IN_LANE, ()),
    ("size above lane", RIYA_ID, "PlaceOrder", PUT, {**IN_LANE, "size": 300}, (R.SIZE_ABOVE_LANE,)),
    ("pace above lane", RIYA_ID, "PlaceOrder", PUT, {**IN_LANE, "pace_1m": 21}, (R.PACE_ABOVE_LANE,)),
    ("leverage above lane", RIYA_ID, "SetLeverage", BTCUSD.symbol, {"leverage_x100": 2500}, (R.LEVERAGE_ABOVE_LANE,)),
    (
        "order at leverage above lane",
        RIYA_ID,
        "PlaceOrder",
        PUT,
        {**IN_LANE, "leverage_x100": 1500},
        (R.LEVERAGE_ABOVE_LANE,),
    ),
    (
        "symbol not in lane",
        RIYA_ID,
        "PlaceOrder",
        PEPEUSD.symbol,
        IN_LANE,
        (R.HEDGE_ONLY_PRODUCT, R.SYMBOL_NOT_IN_LANE),  # reasons come back sorted
    ),
    ("perp only to hedge", RIYA_ID, "PlaceOrder", BTCUSD.symbol, IN_LANE, (R.HEDGE_ONLY_PRODUCT,)),
    ("perp hedge that reduces risk", RIYA_ID, "PlaceOrder", BTCUSD.symbol, {**IN_LANE, "risk_reducing": True}, ()),
    (
        "market order not in agent lane",
        AGENT_ID,
        "PlaceOrder",
        BTCUSD.symbol,
        {"size": 1, "order_type": "market_order"},
        (R.ORDER_TYPE_NOT_IN_LANE,),
    ),
    ("outside active hours", RIYA_ID, "PlaceOrder", PUT, {**IN_LANE, "in_lane_hours": False}, (R.HOURS_OUTSIDE_LANE,)),
    (
        "net delta above lane",
        RIYA_ID,
        "PlaceOrder",
        PUT,
        {**IN_LANE, "abs_net_delta_after_milli": 350},
        (R.DELTA_ABOVE_LANE,),
    ),
    ("day loss at the cap", RIYA_ID, "PlaceOrder", PUT, {**IN_LANE, "day_loss_inr": 15_000}, (R.DAY_LOSS_CAP,)),
    (
        "day loss cap lets risk reducing pass",
        RIYA_ID,
        "PlaceOrder",
        PUT,
        {**IN_LANE, "day_loss_inr": 20_000, "risk_reducing": True},
        (),
    ),
    ("throttled", RIYA_ID, "PlaceOrder", PUT, {**IN_LANE, "throttle_exceeded": True}, (R.THROTTLED,)),
    ("close all needs 2fa", RIYA_ID, "CloseAllPositions", "*", {}, (R.CLOSE_ALL_NEEDS_2FA,)),
    ("close all after 2fa", RIYA_ID, "CloseAllPositions", "*", {"owner_2fa_ok": True}, ()),
    ("cancel always allowed", RIYA_ID, "CancelOrder", PUT, {"size": 9999}, ()),
    ("cancel all always allowed", RIYA_ID, "CancelAll", "*", {}, ()),
    ("unknown principal", "nobody", "PlaceOrder", PUT, IN_LANE, (R.UNKNOWN_PRINCIPAL,)),
    (
        "mandate symbol",
        STRATEGY_ID,
        "PlaceOrder",
        PEPEUSD.symbol,
        {"size": 10, "leverage_x100": 200},
        (R.MANDATE_SYMBOL,),
    ),
    (
        "mandate leverage",
        STRATEGY_ID,
        "PlaceOrder",
        BTCUSD.symbol,
        {"size": 10, "leverage_x100": 2000},
        (R.MANDATE_LEVERAGE,),
    ),
    ("mandate size", STRATEGY_ID, "PlaceOrder", BTCUSD.symbol, {"size": 5000, "leverage_x100": 300}, (R.MANDATE_SIZE,)),
    ("strategy in mandate", STRATEGY_ID, "PlaceOrder", BTCUSD.symbol, {"size": 100, "leverage_x100": 300}, ()),
    (
        "price far through the mark",
        RIYA_ID,
        "PlaceOrder",
        PUT,
        {**IN_LANE, "price_dev_bps": 300, "collar_bps": 200},
        (R.PRICE_OUTSIDE_COLLAR,),
    ),
    ("price inside the collar", RIYA_ID, "PlaceOrder", PUT, {**IN_LANE, "price_dev_bps": 200, "collar_bps": 200}, ()),
    ("collar off", RIYA_ID, "PlaceOrder", PUT, {**IN_LANE, "price_dev_bps": 900, "collar_bps": 0}, ()),
    (
        "a reducing order may cross the collar",
        RIYA_ID,
        "PlaceOrder",
        PUT,
        {**IN_LANE, "price_dev_bps": 900, "collar_bps": 200, "risk_reducing": True},
        (),
    ),
    (
        "collar on a strategy",
        STRATEGY_ID,
        "PlaceOrder",
        BTCUSD.symbol,
        {"size": 100, "leverage_x100": 300, "price_dev_bps": 500, "collar_bps": 200},
        (R.PRICE_OUTSIDE_COLLAR,),
    ),
    (
        "several reasons at once",
        AGENT_ID,
        "PlaceOrder",
        PEPEUSD.symbol,
        {"size": 500, "order_type": "market_order", "leverage_x100": 2500},
        (R.LEVERAGE_ABOVE_LANE, R.ORDER_TYPE_NOT_IN_LANE, R.SIZE_ABOVE_LANE, R.SYMBOL_NOT_IN_LANE),
    ),
]


@pytest.mark.parametrize(("name", "principal", "action", "symbol", "ctx", "expected"), CASES, ids=[c[0] for c in CASES])
def test_policy_table(name, principal, action, symbol, ctx, expected):
    decision = decide(principal, action, symbol, **dict(ctx))
    assert decision.reasons == expected, name
    assert decision.allow is (expected == ())
    assert not decision.fail_safe


def test_every_reason_code_except_fail_safe_is_covered():
    covered = {reason for case in CASES for reason in case[5]}
    covered |= {R.NOT_RISK_REDUCING, R.KEY_FROZEN}  # covered by the lane-mode tests below
    assert covered >= R.POLICY_REASONS


@pytest.mark.parametrize("mode", ["L3_RISK_REDUCING", "L4_FLATTEN"])
def test_l3_and_l4_let_only_risk_reducing_orders_pass(mode):
    snapshot = store(lane_mode=mode)
    blocked = decide(RIYA_ID, "PlaceOrder", PUT, _store=snapshot, **IN_LANE)
    hedge = decide(RIYA_ID, "PlaceOrder", BTCUSD.symbol, _store=snapshot, **{**IN_LANE, "risk_reducing": True})
    assert blocked.reasons == (R.NOT_RISK_REDUCING,)
    assert hedge.allow


def test_frozen_key_blocks_new_risk_but_not_cancels_or_closes():
    snapshot = store(lane_mode="FROZEN_2FA")
    assert decide(RIYA_ID, "PlaceOrder", PUT, _store=snapshot, **IN_LANE).reasons == (R.KEY_FROZEN,)
    assert decide(RIYA_ID, "SetLeverage", BTCUSD.symbol, _store=snapshot, leverage_x100=200).reasons == (R.KEY_FROZEN,)
    assert decide(RIYA_ID, "CancelAll", "*", _store=snapshot).allow
    assert decide(RIYA_ID, "PlaceOrder", PUT, _store=snapshot, **{**IN_LANE, "risk_reducing": True}).allow


def test_unapproved_principal_is_refused():
    snapshot = EntityStore([RIYA.model_copy(update={"approved": False})], default_catalog())
    decision = ENGINE.decide(snapshot.snapshot(), RIYA_ID, "PlaceOrder", PUT, OrderContext(**IN_LANE))
    assert decision.reasons == (R.UNKNOWN_PRINCIPAL,)


def test_hold_for_2fa_only_for_close_all():
    assert decide(RIYA_ID, "CloseAllPositions", "*").hold_for_2fa
    assert not decide(RIYA_ID, "PlaceOrder", PUT, **{**IN_LANE, "size": 999}).hold_for_2fa


def test_decision_reports_lane_version_and_mode():
    decision = decide(RIYA_ID, "PlaceOrder", PUT, **IN_LANE)
    assert (decision.lane_version, decision.lane_mode) == (RIYA.lane_version, "NORMAL")


def test_agent_lane_is_narrower_than_riya():
    assert AGENT.lane.max_leverage_x100 < RIYA.lane.max_leverage_x100


@pytest.mark.bench
def test_cedar_p99_is_under_a_millisecond():
    """Micro-benchmark over 10,000 evaluations (threshold can be raised on slow CI with KAVACH_BENCH_P99_US)."""
    snapshot = store().snapshot()
    contexts = [OrderContext(**{**IN_LANE, "size": i % 250, "pace_1m": i % 25}) for i in range(10_000)]
    for ctx in contexts[:500]:  # warm-up
        ENGINE.decide(snapshot, RIYA_ID, "PlaceOrder", PUT, ctx)
    gc.disable()  # a collector pause is not Cedar latency
    try:
        timings = [ENGINE.decide(snapshot, RIYA_ID, "PlaceOrder", PUT, ctx).cedar_us for ctx in contexts]
    finally:
        gc.enable()
    timings.sort()
    p50 = statistics.median(timings)
    p99 = timings[int(len(timings) * 0.99) - 1]
    print(f"cedar_us p50={p50} p99={p99}")
    assert p99 < int(os.environ.get("KAVACH_BENCH_P99_US", "1000"))
