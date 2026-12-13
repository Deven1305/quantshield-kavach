"""Mandates learned from the creator's history, breaches per field, and the copy engine's pause, follow and exit."""

from decimal import Decimal

import pyotp
import pytest

from kavach.gateway.approvals import ApprovalBook
from kavach.gateway.bus import EventBus
from kavach.gateway.decision import DecisionEngine
from kavach.gateway.decision_log import DecisionLog
from kavach.gateway.entities import EntityStore
from kavach.gateway.metrics import GatewayMetrics
from kavach.gateway.service import GatewayService
from kavach.marketplace.copy_engine import EXITED, FOLLOWING, PAUSED, CopyEngine, Subscriber
from kavach.marketplace.mandate import compile_mandate, learn_mandate, mandate_diff
from kavach.sims.catalog import default_catalog
from kavach.sims.data.shadow_week import creator_history
from kavach.sims.principals import BTC_3X_TREND, STRATEGY_ID
from kavach.state.cache import StateCache
from kavach.venue.dryrun import DryRunVenue

SECRET = pyotp.random_base32()
BTC = {"product_symbol": "BTCUSD", "side": "buy", "size": 400, "order_type": "market_order"}


def test_the_mandate_is_learned_from_the_creators_history():
    mandate = learn_mandate(STRATEGY_ID, creator_history())
    assert mandate.underlyings == ("BTC",) and mandate.max_leverage_x100 == 300  # the creator never went above 3x
    assert mandate.max_size == 625  # the 99th percentile (500) times 1.25
    low, high = mandate.hold_hours
    assert 2 <= low < high <= 8 and 1.5 < mandate.trades_per_day < 3.5
    record = compile_mandate(BTC_3X_TREND, mandate)
    assert record.kind == "Strategy" and record.lane.max_leverage_x100 == 300
    with pytest.raises(ValueError):
        learn_mandate(STRATEGY_ID, [])


def test_the_diff_names_each_field_that_moved():
    mandate = learn_mandate(STRATEGY_ID, creator_history())
    assert mandate_diff(mandate, BTC, 300) == {}
    assert set(mandate_diff(mandate, {**BTC, "product_symbol": "PEPEUSD"}, 300)) == {"underlying"}
    assert mandate_diff(mandate, BTC, 2000)["leverage"] == {"mandate": "3x", "order": "20x"}
    assert mandate_diff(mandate, {**BTC, "size": 900}, 300)["size"] == {"mandate": 625, "order": 900}


@pytest.fixture
def engine():
    products = default_catalog()
    mandate = learn_mandate(STRATEGY_ID, creator_history())
    store = EntityStore([compile_mandate(BTC_3X_TREND, mandate)], products)
    gateway = GatewayService(
        store=store, engine=DecisionEngine(), state=StateCache(product_lookup=store.product),
        venue=DryRunVenue(products, marks={"BTCUSD": Decimal("100000")}), bus=EventBus(), decision_log=DecisionLog(),
        metrics=GatewayMetrics(), approvals=ApprovalBook(), tokens={}, totp_secret=SECRET,
    )  # fmt: skip
    subs = [Subscriber("s1", 1_000), Subscriber("s2", 4_000)]
    return CopyEngine(gateway, STRATEGY_ID, mandate, subs, creator_capital_usd=20_000)


@pytest.mark.parametrize(
    ("order", "leverage", "reason"),
    [
        ({**BTC, "product_symbol": "PEPEUSD"}, 300, "MANDATE_SYMBOL"),
        (BTC, 2000, "MANDATE_LEVERAGE"),
        ({**BTC, "size": 900}, 300, "MANDATE_SIZE"),
    ],
)
async def test_each_kind_of_breach_pauses_new_copies(engine, order, leverage, reason):
    outcome = await engine.on_creator_order(order, leverage_x100=leverage)
    assert outcome["decision"] == "paused" and reason in outcome["reasons"]
    assert all(s.status == PAUSED for s in engine.subscribers.values()) and outcome["pause_ms"] < 1000


async def test_a_pause_keeps_open_copies_and_the_choices_follow_or_exit(engine):
    assert (await engine.on_creator_order(BTC, leverage_x100=300))["copies"] == 2
    assert engine.subscribers["s1"].positions == {"BTCUSD": 20} and engine.subscribers["s2"].positions == {"BTCUSD": 80}
    await engine.on_creator_order({**BTC, "product_symbol": "PEPEUSD"}, leverage_x100=2000)
    assert engine.subscribers["s1"].positions == {"BTCUSD": 20}  # the open copy stays (its trailing stop still applies)
    with pytest.raises(PermissionError):
        engine.choose("s2", "follow", code="000000" if pyotp.TOTP(SECRET).now() != "000000" else "111111")
    assert engine.choose("s2", "follow", code=pyotp.TOTP(SECRET).now())["status"] == FOLLOWING
    exit_ = engine.choose("s1", "exit")
    assert exit_["status"] == EXITED and exit_["closed"] == [
        {"product_symbol": "BTCUSD", "size": 20, "side": "sell", "reduce_only": True}
    ]
    await engine.on_creator_order({**BTC, "product_symbol": "PEPEUSD", "side": "sell", "size": 200}, leverage_x100=2000)
    assert engine.subscribers["s2"].positions["PEPEUSD"] == -40 and "PEPEUSD" not in engine.subscribers["s1"].positions
    kinds = [e.data.get("kind") for e in engine._gateway.bus.recent("mandate", limit=100)]
    assert "breach" in kinds and "copy" in kinds
    with pytest.raises(ValueError):
        engine.choose("s2", "panic")
