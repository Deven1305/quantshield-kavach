"""The order path end to end against the dry-run venue: allow, deny, hold, fail-safe, batch, pace, approvals."""

from decimal import Decimal

import pyotp
import pytest

from kavach.gateway import reasons as R
from kavach.gateway.approvals import ApprovalBook
from kavach.gateway.bus import EventBus
from kavach.gateway.decision import DecisionEngine
from kavach.gateway.decision_log import DecisionLog
from kavach.gateway.entities import EntityStore
from kavach.gateway.metrics import GatewayMetrics
from kavach.gateway.service import BadRequest, GatewayService
from kavach.sims.catalog import BTCUSD, default_catalog
from kavach.sims.principals import AGENT_ID, DEMO_PRINCIPALS, RIYA_ID
from kavach.state.cache import StateCache
from kavach.venue.dryrun import DryRunVenue

PUT = "P-BTC-112000-171025"
TOTP_SECRET = pyotp.random_base32()
SHORT_PUT = {"product_symbol": PUT, "size": 100, "side": "sell", "order_type": "limit_order", "limit_price": "900"}


class Clock:
    def __init__(self) -> None:
        self.now = 1_760_130_000.0  # 10 Oct 2025, 21:00 UTC

    def __call__(self) -> float:
        return self.now


def make_service(**overrides):
    clock = Clock()
    venue = DryRunVenue(default_catalog())
    kwargs = {
        "store": EntityStore(DEMO_PRINCIPALS, default_catalog()),
        "engine": DecisionEngine(),
        "state": StateCache(clock=clock),
        "venue": venue,
        "bus": EventBus(clock=clock),
        "decision_log": DecisionLog(),
        "metrics": GatewayMetrics(),
        "approvals": ApprovalBook(clock=clock),
        "tokens": {"tok-riya": RIYA_ID, "tok-agent": AGENT_ID, "tok-ghost": "ghost"},
        "totp_secret": TOTP_SECRET,
        "clock": clock,
    }
    kwargs.update(overrides)
    return GatewayService(**kwargs), venue


@pytest.fixture
def service_and_venue():
    return make_service()


async def test_in_lane_order_is_forwarded_logged_and_published(service_and_venue):
    service, venue = service_and_venue
    result = await service.place_order(RIYA_ID, SHORT_PUT)
    assert result.status_code == 200 and result.decision.allow
    assert len(venue.order_calls) == 1
    event = service.bus.recent("decision")[-1].data
    assert (event["decision"], event["symbol"], event["size"]) == ("allow", PUT, 100)
    assert event["delta_order_id"] is not None
    assert service.state.owner_of(event["delta_order_id"]) == RIYA_ID
    assert service.metrics.summary()["outcomes"] == {"allowed": 1}
    service.decision_log.flush()
    assert service.decision_log.query("select decision, symbol from decisions") == [("allow", PUT)]


async def test_out_of_lane_order_is_blocked_with_reasons_and_never_forwarded(service_and_venue):
    service, venue = service_and_venue
    result = await service.place_order(RIYA_ID, {**SHORT_PUT, "size": 300})
    assert result.status_code == 403
    assert result.payload == {
        "success": False,
        "error": {"code": "KAVACH_BLOCKED", "reasons": [R.SIZE_ABOVE_LANE], "lane_version": 1},
    }
    assert venue.calls == []


async def test_pace_counts_denied_attempts_too(service_and_venue):
    service, _ = service_and_venue
    for _ in range(20):
        await service.place_order(RIYA_ID, {**SHORT_PUT, "size": 999})  # denied, but still sent by the bot
    result = await service.place_order(RIYA_ID, SHORT_PUT)
    assert R.PACE_ABOVE_LANE in result.payload["error"]["reasons"]


async def test_close_all_is_held_then_released_by_a_valid_totp(service_and_venue):
    service, venue = service_and_venue
    held = await service.close_all(RIYA_ID, {"close_all_portfolio": True, "close_all_isolated": True, "user_id": 1})
    assert held.status_code == 202
    assert held.payload["status"] == "held_for_2fa"
    assert venue.calls == []
    approval_id = held.payload["approval_id"]

    wrong = await service.decide_approval(
        approval_id, code="000000" if pyotp.TOTP(TOTP_SECRET).now() != "000000" else "111111"
    )
    assert wrong.status_code == 403
    assert service.approvals.get(approval_id).status == "pending"

    released = await service.decide_approval(approval_id, code=pyotp.TOTP(TOTP_SECRET).now())
    assert released.status_code == 200
    assert [c.path for c in venue.calls] == ["/v2/positions/close_all"]
    assert service.approvals.get(approval_id).status == "approved"
    again = await service.decide_approval(approval_id, code=pyotp.TOTP(TOTP_SECRET).now())
    assert again.status_code == 409


async def test_cancels_pass_even_for_a_frozen_key(service_and_venue):
    service, _ = service_and_venue
    service.store.update_principal(RIYA_ID, lane_mode="FROZEN_2FA")
    cancel = await service.cancel_order(RIYA_ID, {"id": 1, "product_id": BTCUSD.id})
    cancel_all = await service.cancel_all(RIYA_ID, {})
    assert cancel.decision.allow and cancel_all.decision.allow
    blocked = await service.place_order(RIYA_ID, SHORT_PUT)
    assert blocked.payload["error"]["reasons"] == [R.KEY_FROZEN]


async def test_batch_is_rejected_whole_and_lists_the_failures(service_and_venue):
    service, venue = service_and_venue
    orders = [{"size": 100, "side": "sell", "limit_price": "900"}, {"size": 500, "side": "sell", "limit_price": "900"}]
    rejected = await service.batch_orders(RIYA_ID, {"product_symbol": PUT, "orders": orders})
    assert rejected.status_code == 403
    assert rejected.payload["error"]["failed"] == [{"index": 1, "reasons": [R.SIZE_ABOVE_LANE]}]
    assert venue.calls == []
    accepted = await service.batch_orders(RIYA_ID, {"product_symbol": PUT, "orders": orders[:1] * 3})
    assert accepted.status_code == 200
    assert [c.path for c in venue.calls] == ["/v2/orders/batch"]


async def test_an_exception_in_the_gate_fails_safe(service_and_venue, monkeypatch):
    service, venue = service_and_venue

    def explode(*_args, **_kwargs):
        raise RuntimeError("policy engine down")

    monkeypatch.setattr(service.engine, "decide", explode)
    blocked = await service.place_order(RIYA_ID, SHORT_PUT)
    assert blocked.payload["error"]["reasons"] == [R.CHECK_ERROR_FAIL_SAFE]
    service.state.apply_fill(RIYA_ID, BTCUSD.symbol, "sell", 100, Decimal("60000"))
    hedge = {
        "product_symbol": BTCUSD.symbol,
        "size": 100,
        "side": "buy",
        "reduce_only": True,
        "order_type": "market_order",
    }
    allowed = await service.place_order(RIYA_ID, hedge)
    assert allowed.decision.allow and allowed.decision.fail_safe
    assert len(venue.order_calls) == 1


async def test_a_decision_over_budget_fails_safe():
    service, venue = make_service(budget_ms=0.0)
    result = await service.place_order(RIYA_ID, SHORT_PUT)
    assert result.payload["error"]["reasons"] == [R.CHECK_ERROR_FAIL_SAFE]
    assert venue.calls == []


async def test_malformed_and_unknown_inputs(service_and_venue):
    service, _ = service_and_venue
    with pytest.raises(BadRequest):
        await service.place_order(RIYA_ID, {**SHORT_PUT, "size": "1.5"})
    assert (await service.place_order(RIYA_ID, {**SHORT_PUT, "product_symbol": "NOPE"})).status_code == 400
    ghost = await service.place_order("ghost", SHORT_PUT)
    assert ghost.payload["error"]["reasons"] == [R.UNKNOWN_PRINCIPAL]


def test_tokens_map_to_principals(service_and_venue):
    service, _ = service_and_venue
    assert service.principal_for_token("tok-riya") == RIYA_ID
    assert service.principal_for_token("tok-riy") is None
    assert service.principal_for_token(None) is None


async def test_leverage_is_checked_then_remembered(service_and_venue):
    service, _ = service_and_venue
    denied = await service.set_leverage(AGENT_ID, BTCUSD.id, {"leverage": "25"})
    assert denied.payload["error"]["reasons"] == [R.LEVERAGE_ABOVE_LANE]
    allowed = await service.set_leverage(AGENT_ID, BTCUSD.id, {"leverage": "3"})
    assert allowed.decision.allow
    assert service.state.snapshot(AGENT_ID).leverage_x100[BTCUSD.symbol] == 300


def test_keys_view_lists_every_principal_with_its_lane(service_and_venue):
    service, _ = service_and_venue
    keys = {k["id"]: k for k in service.keys()}
    assert keys[RIYA_ID]["lane"]["max_size"] == 200
    assert keys[RIYA_ID]["lane_mode"] == "NORMAL"
