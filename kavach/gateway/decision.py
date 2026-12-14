"""The decision: an integer-only Cedar request for one action, evaluated against pre-parsed policies.

Python computes everything arithmetic (risk-reducing, pace, projected delta, day loss) and passes it in the context;
Cedar only compares. If Cedar cannot decide (NoDecision, or any evaluation error) the result is CHECK_ERROR_FAIL_SAFE:
risk-increasing actions are refused and risk-reducing ones pass. Cedar skips a policy whose evaluation errors, so
trusting a partial answer could let a broken forbid fail open.
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, fields

import cedarpy

from kavach.gateway.cedar import load_policies_text, load_schema_text
from kavach.gateway.entities import StoreSnapshot
from kavach.gateway.reasons import BASE_PERMIT, CHECK_ERROR_FAIL_SAFE, CLOSE_ALL_NEEDS_2FA, UNKNOWN_PRINCIPAL

ACTIONS = ("PlaceOrder", "EditOrder", "SetLeverage", "CloseAllPositions", "CancelOrder", "CancelAll")
RISK_REDUCING_ACTIONS = frozenset({"CancelOrder", "CancelAll"})


class PolicyError(RuntimeError):
    """The policy set does not validate against the schema; the gateway must not start."""


@dataclass(frozen=True)
class OrderContext:
    """The Cedar context. Integers and booleans only: contracts, leverage x100, milli-BTC, rupees, orders/min,
    basis points."""

    size: int = 0
    leverage_x100: int = 100
    side: str = ""
    order_type: str = "limit_order"
    reduce_only: bool = False
    risk_reducing: bool = False
    in_lane_hours: bool = True
    pace_1m: int = 0
    throttle_exceeded: bool = False
    abs_net_delta_after_milli: int = 0
    day_loss_inr: int = 0
    owner_2fa_ok: bool = False
    price_dev_bps: int = 0
    collar_bps: int = 0

    def as_cedar(self) -> dict[str, object]:
        """Check every field has the exact Cedar type; a float or Decimal here would make Cedar answer NoDecision."""
        for spec in fields(self):
            value = getattr(self, spec.name)
            expected = {"int": int, "str": str, "bool": bool}[str(spec.type)]
            if type(value) is not expected:
                raise TypeError(f"context field {spec.name} must be {expected.__name__}, got {type(value).__name__}")
        return asdict(self)


@dataclass(frozen=True)
class Decision:
    allow: bool
    reasons: tuple[str, ...] = ()
    hold_for_2fa: bool = False
    cedar_us: int = 0
    fail_safe: bool = False
    lane_version: int = 0
    lane_mode: str = ""


def fail_safe_decision(ctx: OrderContext, *, cedar_us: int = 0, lane_version: int = 0, lane_mode: str = "") -> Decision:
    """When the gate cannot decide: refuse risk-increasing actions, let risk-reducing ones pass. Never fail open."""
    return Decision(
        allow=ctx.risk_reducing,
        reasons=(CHECK_ERROR_FAIL_SAFE,),
        cedar_us=cedar_us,
        fail_safe=True,
        lane_version=lane_version,
        lane_mode=lane_mode,
    )


class DecisionEngine:
    """Validates and parses the policy set once; ``decide`` is the only call on the hot path."""

    def __init__(self, policies_text: str | None = None, schema_text: str | None = None) -> None:
        policies = policies_text if policies_text is not None else load_policies_text()
        schema = schema_text if schema_text is not None else load_schema_text()
        validation = cedarpy.validate_policies(policies, schema)
        if not validation.validation_passed:
            details = "; ".join(str(error) for error in validation.errors)
            raise PolicyError(f"Cedar policies do not validate against the schema: {details}")
        self._policies = cedarpy.PolicySet.from_str(policies)
        self._schema = cedarpy.Schema.from_str(schema)

    def decide(
        self, snapshot: StoreSnapshot, principal_id: str, action: str, product_symbol: str, ctx: OrderContext
    ) -> Decision:
        principal = snapshot.principals.get(principal_id)
        if principal is None:
            return Decision(allow=False, reasons=(UNKNOWN_PRINCIPAL,))
        if action not in ACTIONS or product_symbol not in snapshot.products:
            return fail_safe_decision(ctx, lane_version=principal.lane_version, lane_mode=principal.lane_mode)
        request = {
            "principal": principal.cedar_uid(),
            "action": f'Kavach::Action::"{action}"',
            "resource": f'Kavach::Product::"{product_symbol}"',
            "context": ctx.as_cedar(),
        }
        start = time.perf_counter_ns()
        result = cedarpy.is_authorized(request, self._policies, snapshot.entities, self._schema)
        cedar_us = (time.perf_counter_ns() - start) // 1000
        if result.decision == cedarpy.Decision.NoDecision or result.diagnostics.errors:
            return fail_safe_decision(
                ctx, cedar_us=cedar_us, lane_version=principal.lane_version, lane_mode=principal.lane_mode
            )
        annotations = result.diagnostics.id_annotations_by_reason
        reasons = sorted({annotations.get(r, r) for r in result.diagnostics.reasons} - {BASE_PERMIT})
        if result.allowed:
            return Decision(
                allow=True, cedar_us=cedar_us, lane_version=principal.lane_version, lane_mode=principal.lane_mode
            )
        if not reasons:  # denied with no forbid: no permit matched (an unapproved principal)
            reasons = [UNKNOWN_PRINCIPAL]
        return Decision(
            allow=False,
            reasons=tuple(reasons),
            hold_for_2fa=reasons == [CLOSE_ALL_NEEDS_2FA],
            cedar_us=cedar_us,
            lane_version=principal.lane_version,
            lane_mode=principal.lane_mode,
        )
