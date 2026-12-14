"""The gate with real risk state: net-delta limit, day-loss cap, stale or unknown state, cancel and error counts."""

from decimal import Decimal

import pytest

from kavach.gateway import reasons as R
from kavach.gateway.approvals import ApprovalBook
from kavach.gateway.bus import EventBus
from kavach.gateway.decision import DecisionEngine
from kavach.gateway.decision_log import DecisionLog
from kavach.gateway.entities import EntityStore
from kavach.gateway.metrics import GatewayMetrics
from kavach.gateway.service import GatewayService
from kavach.sims.catalog import BTCUSD, default_catalog
from kavach.sims.principals import DEMO_PRINCIPALS, RIYA_ID
from kavach.state.cache import StateCache
from kavach.venue.dryrun import DryRunVenue

PUT = "P-BTC-112000-171025"
SHORT_PUT = {"product_symbol": PUT, "size": 100, "side": "sell", "order_type": "limit_order", "limit_price": "900"}


class Clock:
    def __init__(self) -> None:
        self.now = 1_760_130_000.0  # 10 Oct 2025, 21:00 UTC

    def __call__(self) -> float:
        return self.now


def make(*, require_feed=False, marks=True):
    clock = Clock()
    store = EntityStore(DEMO_PRINCIPALS, default_catalog())
    state = StateCache(clock=clock, product_lookup=store.product, require_feed=require_feed)
    if marks:
        state.set_mark("BTCUSD", Decimal("120000"))
        state.set_option_greeks(PUT, delta=Decimal("-0.30"))
    service = GatewayService(
        store=store,
        engine=DecisionEngine(),
        state=state,
        venue=DryRunVenue(default_catalog()),
        bus=EventBus(clock=clock),
        decision_log=DecisionLog(),
        metrics=GatewayMetrics(),
        approvals=ApprovalBook(clock=clock),
        tokens={},
        clock=clock,
    )
    return service, clock


def reasons(result):
    return result.payload["error"]["reasons"] if result.status_code == 403 else []


async def test_net_delta_limit_uses_real_option_deltas():
    service, _ = make()
    service.state.apply_fill(RIYA_ID, PUT, "sell", 900, Decimal("900"))  # +0.27 BTC of delta
    assert reasons(await service.place_order(RIYA_ID, SHORT_PUT)) == []  # +0.03 -> 0.30, at the cap
    blocked = await service.place_order(RIYA_ID, {**SHORT_PUT, "size": 200})  # 0.30 + 0.06 > 0.30
    assert reasons(blocked) == [R.DELTA_ABOVE_LANE]
    hedge = {"product_symbol": "BTCUSD", "size": 100, "side": "sell", "order_type": "market_order"}
    assert (await service.place_order(RIYA_ID, hedge)).decision.allow  # a perp hedge that cuts delta passes


async def test_day_loss_cap_comes_from_real_pnl_and_lets_a_close_through():
    service, _ = make()
    service.state.apply_fill(RIYA_ID, "BTCUSD", "sell", 100, Decimal("120000"))
    service.state.set_mark("BTCUSD", Decimal("121800"))  # -100 * 0.001 * 1800 = -180 USD = -15,300 INR
    assert service.state.snapshot(RIYA_ID).day_pnl_inr == -15300
    assert reasons(await service.place_order(RIYA_ID, SHORT_PUT)) == [R.DAY_LOSS_CAP]
    close = {"product_symbol": "BTCUSD", "size": 100, "side": "buy", "order_type": "market_order", "reduce_only": True}
    assert (await service.place_order(RIYA_ID, close)).decision.allow


async def test_a_stale_feed_fails_safe_for_new_risk_only():
    service, clock = make(require_feed=True)
    service.state.apply_fill(RIYA_ID, "BTCUSD", "sell", 100, Decimal("120000"))
    clock.now += 10  # no market data for 10 s
    blocked = await service.place_order(RIYA_ID, SHORT_PUT)
    assert reasons(blocked) == [R.CHECK_ERROR_FAIL_SAFE]
    assert blocked.decision.fail_safe
    close = {"product_symbol": "BTCUSD", "size": 100, "side": "buy", "reduce_only": True, "order_type": "market_order"}
    assert (await service.place_order(RIYA_ID, close)).decision.allow
    held = await service.close_all(RIYA_ID, {})
    assert held.status_code == 202  # close-all keeps its 2FA hold and does not depend on state


async def test_unknown_delta_with_a_live_feed_fails_safe():
    service, _ = make(require_feed=True, marks=False)
    service.state.mark_feed_alive()  # fresh, but no BTC mark: the put's delta cannot be computed
    assert reasons(await service.place_order(RIYA_ID, SHORT_PUT)) == [R.CHECK_ERROR_FAIL_SAFE]


@pytest.mark.parametrize("require_feed", [False])
async def test_dry_run_without_marks_still_trades(require_feed):
    service, _ = make(require_feed=require_feed, marks=False)
    assert (await service.place_order(RIYA_ID, SHORT_PUT)).decision.allow


async def test_cancels_and_upstream_errors_are_counted():
    service, _ = make()
    placed = await service.place_order(RIYA_ID, SHORT_PUT)
    order_id = placed.payload["result"]["id"]
    assert service.state.snapshot(RIYA_ID).open_orders == 1
    await service.cancel_order(RIYA_ID, {"id": order_id, "product_id": BTCUSD.id})
    state = service.state.snapshot(RIYA_ID)
    assert state.open_orders == 0 and state.cancel_ratio > 0
    await service.cancel_order(RIYA_ID, {"id": 999999, "product_id": BTCUSD.id})  # the venue answers 400
    assert service.state.snapshot(RIYA_ID).error_rate > 0


@pytest.mark.parametrize(
    ("side", "price", "expected"),
    [
        ("buy", "120000", 0),  # at the mark
        ("buy", "123600", 300),  # 3% above the mark: through it
        ("buy", "110000", 0),  # passive: below the mark
        ("sell", "116400", 300),  # 3% below the mark: through it
        ("sell", "130000", 0),  # passive: above the mark
        ("buy", "not-a-price", 0),
    ],
)
def test_how_far_a_limit_sits_through_the_mark(side, price, expected):
    from kavach.gateway.service import price_through_mark_bps

    order = {"order_type": "limit_order", "limit_price": price}
    assert price_through_mark_bps(side, order, Decimal("120000")) == expected
    assert price_through_mark_bps(side, {"order_type": "market_order"}, Decimal("120000")) == 0
    assert price_through_mark_bps(side, order, None) == 0  # no mark: nothing to measure against


async def test_the_collar_refuses_a_typod_price_on_a_perpetual_only():
    service, _ = make()
    fleet = "fleet"
    typo = {"product_symbol": "BTCUSD", "size": 1, "side": "buy", "order_type": "limit_order", "limit_price": "123600"}
    assert reasons(await service.place_order(fleet, typo)) == [R.PRICE_OUTSIDE_COLLAR]
    row = service.bus.recent("decision", limit=1)[0].data
    assert (row["limit_price"], row["price_dev_bps"], row["collar_bps"]) == ("123600", 300, 200)  # shown on the console
    near = {**typo, "limit_price": "121000"}  # 0.8% through: inside the 2% collar
    assert reasons(await service.place_order(fleet, near)) == []
    far_passive = {**typo, "limit_price": "60000"}  # 50% below a buy: it only rests
    assert reasons(await service.place_order(fleet, far_passive)) == []
    service.collar_bps = 0  # the owner can turn it off
    assert reasons(await service.place_order(fleet, typo)) == []
    option = {**SHORT_PUT, "limit_price": "100"}  # far under the option's mark: options are not collared
    assert reasons(await service.place_order(RIYA_ID, option)) == []


async def test_a_check_decides_like_the_gate_but_changes_nothing():
    service, _ = make()
    typo = {"product_symbol": "BTCUSD", "size": 1, "side": "buy", "order_type": "limit_order", "limit_price": "123600"}
    check = service.check_order("fleet", typo)
    assert check is not None and not check.decision.allow
    assert check.decision.reasons == (R.PRICE_OUTSIDE_COLLAR,) and check.context.price_dev_bps == 300
    assert service.bus.recent("decision") == [] and service.state.snapshot("fleet").pace_1m == 0
    assert service.venue.calls == []  # nothing reached the venue
    fine = service.check_order("fleet", {**typo, "limit_price": "120000"})
    assert fine.decision.allow and service.state.snapshot("fleet").pace_1m == 0
    sent = await service.place_order("fleet", typo)  # the real path agrees with the check
    assert reasons(sent) == [R.PRICE_OUTSIDE_COLLAR]
    assert service.check_order("nobody", typo) is None
    assert service.check_order("fleet", {**typo, "product_symbol": "NOPE"}) is None


async def test_a_check_never_spends_a_throttle_token():
    spent = []
    service, _ = make()
    service.throttle = lambda key: spent.append(key) or True
    service.store.update_principal("fleet", lane_mode="L2_THROTTLE")
    order = {"product_symbol": "BTCUSD", "size": 1, "side": "buy", "order_type": "limit_order", "limit_price": "120000"}
    assert service.check_order("fleet", order).decision.allow and spent == []
    assert reasons(await service.place_order("fleet", order)) == [R.THROTTLED] and spent == ["fleet"]
