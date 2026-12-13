"""Fail-safe: when Cedar cannot decide, risk-increasing actions are refused and risk-reducing ones pass."""

from decimal import Decimal

import pytest

from kavach.gateway.cedar import load_schema_text
from kavach.gateway.decision import DecisionEngine, OrderContext, PolicyError, fail_safe_decision
from kavach.gateway.entities import EntityStore
from kavach.gateway.reasons import CHECK_ERROR_FAIL_SAFE
from kavach.sims.catalog import default_catalog
from kavach.sims.principals import DEMO_PRINCIPALS, RIYA_ID

PUT = "P-BTC-112000-171025"
# A forbid whose evaluation overflows a 64-bit Long for any size above 1: Cedar skips it and reports an error.
OVERFLOWING_POLICIES = """
@id("BASE_PERMIT") permit (principal, action, resource) when { principal.approved };
@id("SIZE_ABOVE_LANE") forbid (principal, action, resource) when { context.size * 9223372036854775807 > 0 };
"""


@pytest.fixture
def snapshot():
    return EntityStore(DEMO_PRINCIPALS, default_catalog()).snapshot()


def test_an_erroring_forbid_does_not_fail_open(snapshot):
    engine = DecisionEngine(OVERFLOWING_POLICIES, load_schema_text())
    decision = engine.decide(snapshot, RIYA_ID, "PlaceOrder", PUT, OrderContext(size=2))
    assert decision.fail_safe
    assert not decision.allow
    assert decision.reasons == (CHECK_ERROR_FAIL_SAFE,)


def test_risk_reducing_orders_pass_under_fail_safe(snapshot):
    engine = DecisionEngine(OVERFLOWING_POLICIES, load_schema_text())
    decision = engine.decide(snapshot, RIYA_ID, "PlaceOrder", PUT, OrderContext(size=2, risk_reducing=True))
    assert decision.fail_safe
    assert decision.allow


def test_unknown_product_or_action_fails_safe(snapshot):
    engine = DecisionEngine()
    assert engine.decide(snapshot, RIYA_ID, "PlaceOrder", "NOPEUSD", OrderContext(size=1)).fail_safe
    assert engine.decide(snapshot, RIYA_ID, "Teleport", PUT, OrderContext(size=1)).fail_safe


@pytest.mark.parametrize("bad", [{"size": 1.5}, {"size": Decimal(1)}, {"risk_reducing": 1}, {"size": True}])
def test_context_refuses_anything_but_exact_cedar_types(bad):
    with pytest.raises(TypeError):
        OrderContext(**bad).as_cedar()


def test_policies_that_do_not_validate_stop_the_engine():
    with pytest.raises(PolicyError):
        DecisionEngine('@id("X") forbid (principal, action, resource) when { context.nope > 1 };', load_schema_text())


def test_fail_safe_decision_mirrors_risk_reducing():
    assert fail_safe_decision(OrderContext(risk_reducing=True)).allow
    assert not fail_safe_decision(OrderContext()).allow
