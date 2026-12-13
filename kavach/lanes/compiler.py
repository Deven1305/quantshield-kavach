"""Compile a lane into the gate's entity, and refuse a lane that would make the policies error.

Cedar skips a policy whose evaluation errors, so a malformed lane could silently switch a forbid off. Before a lane is
published to the gate, the compiler builds a one-principal entity store and runs probe decisions through the real
policies; any evaluation error rejects the lane instead of weakening the gate.
"""

from __future__ import annotations

from decimal import Decimal

from kavach.delta.models import PERPETUAL, Product
from kavach.gateway.decision import DecisionEngine, OrderContext
from kavach.gateway.entities import EntityStore, Lane, PrincipalRecord

_PROBE_PRODUCT = Product(
    id=1,
    symbol="PROBEUSD",
    contract_type=PERPETUAL,
    contract_value=Decimal("0.001"),
    tick_size=Decimal("0.5"),
    underlying="BTC",
)
_PROBES = (
    ("PlaceOrder", _PROBE_PRODUCT.symbol, OrderContext(size=1, side="buy")),
    ("SetLeverage", _PROBE_PRODUCT.symbol, OrderContext(leverage_x100=100)),
    ("CancelAll", "*", OrderContext(risk_reducing=True)),
    ("CloseAllPositions", "*", OrderContext()),
)


class LaneCompileError(ValueError):
    """The lane cannot be enforced safely; the previous lane stays in force."""


def validate_record(record: PrincipalRecord, engine: DecisionEngine | None = None) -> None:
    engine = engine or DecisionEngine()
    snapshot = EntityStore([record], [_PROBE_PRODUCT]).snapshot()
    for action, symbol, ctx in _PROBES:
        if engine.decide(snapshot, record.id, action, symbol, ctx).fail_safe:
            raise LaneCompileError(f"lane for {record.id} makes the {action} policies error; not published")


def compile_lane(
    base: PrincipalRecord, lane: Lane, *, version: int, engine: DecisionEngine | None = None
) -> PrincipalRecord:
    """The principal with ``lane`` as an approved lane at ``version``, validated against the real policies."""
    record = base.model_copy(update={"lane": lane, "lane_version": version, "approved": True})
    validate_record(record, engine)
    return record
