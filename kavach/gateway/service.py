"""The gateway's order path, independent of HTTP: authenticate, build the Cedar context, decide, forward or refuse.

- KAVACH overhead is the time from handling a request to the response, minus the upstream call to the venue.
- Fail-safe: an exception while building the context or deciding, or a decision slower than the budget (50 ms),
  gives CHECK_ERROR_FAIL_SAFE: risk-increasing actions are refused, risk-reducing ones pass.
- Every decision is appended to the decision log, published on the bus and counted in the metrics.
- No model or watcher code is imported here: models only write flags and lane modes that the gate reads.
"""

from __future__ import annotations

import hmac
import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from kavach.delta.models import FUTURES, PERPETUAL, Product
from kavach.gateway import reasons as R
from kavach.gateway.approvals import ApprovalBook, verify_totp
from kavach.gateway.bus import EventBus
from kavach.gateway.decision import RISK_REDUCING_ACTIONS, Decision, DecisionEngine, OrderContext, fail_safe_decision
from kavach.gateway.decision_log import DecisionLog
from kavach.gateway.entities import ACCOUNT_RESOURCE, EntityStore, PrincipalRecord
from kavach.gateway.metrics import GatewayMetrics
from kavach.state import risk
from kavach.state.cache import StateCache, StateSnapshot
from kavach.venue.base import Venue, VenueReply

log = logging.getLogger("kavach.gateway")

IST = timezone(timedelta(hours=5, minutes=30))
DEFAULT_LEVERAGE_X100 = 100
DECISION_BUDGET_MS = 50.0
MAX_BATCH = 50
ORDER_ACTIONS = frozenset({"PlaceOrder", "EditOrder"})
# The price collar: a limit at most 2% through the mark. Delta's own band is about 5% each side of the mark (from
# the ticker's price_band), so this catches a typo'd price Delta would still accept. Options are not collared.
DEFAULT_COLLAR_BPS = 200
COLLARED_KINDS = frozenset({PERPETUAL, FUTURES})


class BadRequest(ValueError):
    """The request is malformed (not a policy decision): answered with HTTP 400."""


@dataclass(frozen=True)
class GatewayResult:
    status_code: int
    payload: Any
    decision: Decision | None = None


def blocked_payload(decision: Decision) -> dict[str, Any]:
    return {
        "success": False,
        "error": {"code": "KAVACH_BLOCKED", "reasons": list(decision.reasons), "lane_version": decision.lane_version},
    }


def _truthy(value: Any) -> bool:
    return value is True or str(value).lower() == "true"


def whole_number(body: Mapping[str, Any], name: str, default: int = 0) -> int:
    """Contracts and ids are whole numbers; reject anything else before it can reach Cedar or Delta."""
    value = body.get(name, default)
    if isinstance(value, bool):
        raise BadRequest(f"{name} must be a whole number")
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise BadRequest(f"{name} must be a whole number") from exc
    if number != number.to_integral_value() or number < 0:
        raise BadRequest(f"{name} must be a non-negative whole number")
    return int(number)


def price_through_mark_bps(side: str, order: Mapping[str, Any], mark: Decimal | None) -> int:
    """How far a limit price sits through the mark, in basis points: a buy above it or a sell below it. 0 for a
    passive price, a market order, an unknown mark, or a price that is not a number (Delta rejects those itself)."""
    if mark is None or mark <= 0 or order.get("order_type") == "market_order" or order.get("limit_price") is None:
        return 0
    try:
        price = Decimal(str(order["limit_price"]))
    except (InvalidOperation, ValueError):
        return 0
    through = price - mark if side == "buy" else mark - price if side == "sell" else Decimal(0)
    return max(0, int(through * 10_000 / mark))


def leverage_x100(value: Any) -> int:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise BadRequest("leverage must be a number") from exc
    if number <= 0:
        raise BadRequest("leverage must be positive")
    return int((number * 100).to_integral_value())


ThrottleCheck = Callable[[str], bool]


@dataclass(frozen=True)
class OrderCheck:
    """The gate's answer for an order that was only checked, with what it was judged on."""

    decision: Decision
    context: OrderContext
    product: Product
    principal: PrincipalRecord
    state: StateSnapshot


class GatewayService:
    def __init__(
        self,
        *,
        store: EntityStore,
        engine: DecisionEngine,
        state: StateCache,
        venue: Venue,
        bus: EventBus,
        decision_log: DecisionLog,
        metrics: GatewayMetrics,
        approvals: ApprovalBook,
        tokens: Mapping[str, str],
        totp_secret: str | None = None,
        collar_bps: int = DEFAULT_COLLAR_BPS,
        budget_ms: float = DECISION_BUDGET_MS,
        throttle: ThrottleCheck | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.store = store
        self.engine = engine
        self.state = state
        self.venue = venue
        self.bus = bus
        self.decision_log = decision_log
        self.metrics = metrics
        self.approvals = approvals
        self._tokens = dict(tokens)  # token -> principal
        self._totp_secret = totp_secret
        self.collar_bps = collar_bps
        self._budget_ms = budget_ms
        self.throttle = throttle
        self._clock = clock

    # ------------------------------------------------------------------ helpers

    def principal_for_token(self, token: str | None) -> str | None:
        if not token:
            return None
        for known, principal in self._tokens.items():
            if hmac.compare_digest(known.encode(), token.encode()):
                return principal
        return None

    def product_for(self, body: Mapping[str, Any]) -> Product | None:
        """The product an action targets. If both product_symbol and product_id are sent they must agree: otherwise
        KAVACH would check one product while Delta might trade the other."""
        by_symbol = self.store.product(str(body["product_symbol"])) if body.get("product_symbol") else None
        by_id = (
            self.store.product_by_id(whole_number(body, "product_id")) if body.get("product_id") is not None else None
        )
        if body.get("product_symbol") and body.get("product_id") is not None and by_symbol != by_id:
            raise BadRequest("product_symbol and product_id name different products")
        return by_symbol or by_id

    def build_context(
        self,
        principal: PrincipalRecord,
        product: Product,
        action: str,
        order: Mapping[str, Any],
        state: StateSnapshot,
        *,
        owner_2fa_ok: bool = False,
        extra_pace: int = 0,
        dry: bool = False,
    ) -> OrderContext:
        lane = principal.lane
        size = whole_number(order, "size") if action in ORDER_ACTIONS else 0
        side = str(order.get("side") or "")
        if action in RISK_REDUCING_ACTIONS:
            risk_reducing = True
        elif action in ORDER_ACTIONS:
            risk_reducing = risk.is_risk_reducing(product=product, side=side, size=size, state=state)
        else:
            risk_reducing = False
        projected = (
            risk.projected_abs_net_delta_milli(product=product, side=side, size=size, state=state)
            if action in ORDER_ACTIONS
            else 0
        )
        if action == "SetLeverage":
            lev = leverage_x100(order.get("leverage"))
        else:
            lev = state.leverage_x100.get(product.symbol, DEFAULT_LEVERAGE_X100)
        collar = self.collar_bps if action in ORDER_ACTIONS and product.contract_type in COLLARED_KINDS else 0
        hour = datetime.fromtimestamp(self._clock(), IST).hour
        throttled = bool(
            not dry  # a check must not spend the key's throttle tokens
            and self.throttle
            and action in ORDER_ACTIONS
            and principal.lane_mode == "L2_THROTTLE"
            and not risk_reducing
            and self.throttle(principal.id)
        )
        return OrderContext(
            size=size,
            leverage_x100=lev,
            side=side,
            order_type=str(order.get("order_type") or "limit_order"),
            reduce_only=_truthy(order.get("reduce_only")),
            risk_reducing=risk_reducing,
            in_lane_hours=not lane.active_hours_ist or hour in lane.active_hours_ist,
            pace_1m=state.pace_1m + extra_pace + (1 if action in ORDER_ACTIONS else 0),
            throttle_exceeded=throttled,
            # Unknown delta counts as 0 here only off-line (dry run); with a live or replay feed the
            # caller fails safe instead (see unassessable()).
            abs_net_delta_after_milli=projected if projected is not None else 0,
            day_loss_inr=max(0, -state.day_pnl_inr),
            owner_2fa_ok=owner_2fa_ok,
            price_dev_bps=price_through_mark_bps(side, order, state.market.mark(product.symbol)) if collar else 0,
            collar_bps=collar,
        )

    @staticmethod
    def unassessable(action: str, product: Product, state: StateSnapshot) -> bool:
        """True when the gate cannot judge the risk of a risk-increasing action: the feed is stale, or (with a live
        or replay feed) the delta of the portfolio or of this product is unknown. Close-all does not depend on state
        and keeps its own 2FA hold, so it is not affected."""
        if action not in (*ORDER_ACTIONS, "SetLeverage"):
            return False
        if state.stale:
            return True
        return state.strict and action in ORDER_ACTIONS and not risk.can_assess(product=product, state=state)

    def _decide(
        self,
        principal: PrincipalRecord,
        action: str,
        product: Product,
        build: Callable[[], OrderContext],
        *,
        unassessable: bool = False,
    ) -> tuple[Decision, OrderContext]:
        start = time.perf_counter()
        ctx = OrderContext(risk_reducing=action in RISK_REDUCING_ACTIONS)
        try:
            ctx = build()
            if unassessable and not ctx.risk_reducing:
                return fail_safe_decision(ctx, lane_version=principal.lane_version, lane_mode=principal.lane_mode), ctx
            decision = self.engine.decide(self.store.snapshot(), principal.id, action, product.symbol, ctx)
        except BadRequest:
            raise
        except Exception:
            log.exception("decision failed for %s %s on %s; failing safe", principal.id, action, product.symbol)
            decision = fail_safe_decision(ctx, lane_version=principal.lane_version, lane_mode=principal.lane_mode)
        if (time.perf_counter() - start) * 1000 > self._budget_ms and not decision.fail_safe:
            decision = fail_safe_decision(
                ctx, cedar_us=decision.cedar_us, lane_version=decision.lane_version, lane_mode=decision.lane_mode
            )
        return decision, ctx

    def _record(
        self,
        principal_id: str,
        action: str,
        product: Product,
        ctx: OrderContext,
        decision: Decision,
        order: Mapping[str, Any],
        *,
        overhead_us: int,
        upstream_ms: float | None,
        reply: VenueReply | None,
    ) -> dict[str, Any]:
        outcome = "allow" if decision.allow else "hold" if decision.hold_for_2fa else "deny"
        result = reply.result if reply is not None and reply.ok else None
        row = {
            "ts": self._clock(),
            "principal": principal_id,
            "action": action,
            "symbol": product.symbol,
            "side": ctx.side,
            "size": ctx.size,
            "leverage_x100": ctx.leverage_x100,
            "decision": outcome,
            "reasons": list(decision.reasons),
            "lane_version": decision.lane_version,
            "lane_mode": decision.lane_mode,
            "cedar_us": decision.cedar_us,
            "kavach_overhead_us": max(0, overhead_us),
            "upstream_ms": None if upstream_ms is None else round(upstream_ms, 3),
            "delta_order_id": str(result["id"]) if isinstance(result, dict) and "id" in result else None,
            "client_order_id": order.get("client_order_id"),
            "fail_safe": decision.fail_safe,
            "venue": self.venue.name,
            "upstream_status": reply.status_code if reply is not None else None,
            "risk_reducing": ctx.risk_reducing,
            # for the dashboard's explanation of a collar refusal (the decision log keeps its own columns)
            "limit_price": order.get("limit_price"),
            "price_dev_bps": ctx.price_dev_bps,
            "collar_bps": ctx.collar_bps,
        }
        self.decision_log.record(row)
        self.bus.publish("decision", row)
        self.metrics.record(
            outcome={"allow": "allowed", "hold": "held", "deny": "denied"}[outcome],
            reasons=decision.reasons,
            cedar_us=decision.cedar_us,
            overhead_us=row["kavach_overhead_us"],
            upstream_ms=upstream_ms,
            fail_safe=decision.fail_safe,
        )
        return row

    def _after_upstream(
        self,
        principal_id: str,
        action: str,
        product: Product,
        ctx: OrderContext,
        reply: VenueReply,
        order: Mapping[str, Any],
    ) -> None:
        if not reply.ok:
            self.state.record_error(principal_id)  # feeds the error-rate telemetry
            return
        result = reply.result
        if action == "PlaceOrder" and isinstance(result, dict) and "id" in result:
            self.state.record_accepted(principal_id, str(result["id"]))
        elif action == "SetLeverage":
            self.state.set_leverage(principal_id, product.symbol, ctx.leverage_x100)
        elif action == "CancelOrder":
            self.state.record_cancel(principal_id)
            if order.get("id") is not None:
                self.state.record_closed(str(order["id"]))
        elif action == "CancelAll":
            self.state.record_cancel(principal_id)
            self.state.close_all_orders(principal_id)

    # ------------------------------------------------------------------ order-path actions

    async def _check_and_forward(
        self,
        principal_id: str,
        action: str,
        product: Product | None,
        order: Mapping[str, Any],
        *,
        method: str,
        path: str,
        owner_2fa_ok: bool = False,
    ) -> GatewayResult:
        started = time.perf_counter_ns()
        if product is None:
            return GatewayResult(400, {"success": False, "error": {"code": "unknown_product"}})
        principal = self.store.principal(principal_id)
        if principal is None:
            decision = Decision(allow=False, reasons=(R.UNKNOWN_PRINCIPAL,))
            self._record(
                principal_id,
                action,
                product,
                OrderContext(),
                decision,
                order,
                overhead_us=0,
                upstream_ms=None,
                reply=None,
            )
            return GatewayResult(403, blocked_payload(decision), decision)
        snapshot = self.state.snapshot(principal_id)
        decision, ctx = self._decide(
            principal,
            action,
            product,
            lambda: self.build_context(principal, product, action, order, snapshot, owner_2fa_ok=owner_2fa_ok),
            unassessable=self.unassessable(action, product, snapshot),
        )
        if action in ORDER_ACTIONS:
            self.state.record_sent(principal_id)
        reply: VenueReply | None = None
        upstream_ms: float | None = None
        if decision.allow:
            upstream_started = time.perf_counter()
            reply = await self.venue.forward(method, path, body=dict(order))
            upstream_ms = (time.perf_counter() - upstream_started) * 1000
            self._after_upstream(principal_id, action, product, ctx, reply, order)
            result = GatewayResult(reply.status_code, reply.payload, decision)
        elif decision.hold_for_2fa:
            approval = self.approvals.create(principal_id, action, product.symbol, dict(order))
            self.bus.publish("approval", {**approval.as_dict(), "reasons": list(decision.reasons)})
            payload = {
                "success": False,
                "status": "held_for_2fa",
                "approval_id": approval.id,
                "reasons": list(decision.reasons),
            }
            result = GatewayResult(202, payload, decision)
        else:
            result = GatewayResult(403, blocked_payload(decision), decision)
        overhead_us = (time.perf_counter_ns() - started) // 1000 - int((upstream_ms or 0.0) * 1000)
        self._record(
            principal_id,
            action,
            product,
            ctx,
            decision,
            order,
            overhead_us=overhead_us,
            upstream_ms=upstream_ms,
            reply=reply,
        )
        return result

    def check_order(
        self, principal_id: str, order: Mapping[str, Any], *, state: StateSnapshot | None = None
    ) -> OrderCheck | None:
        """The gate's decision for an order without sending it. Nothing is recorded, forwarded, counted or published,
        and no throttle token is spent, so an owner can try an order, or a what-if ``state``, before a bot sends it.
        None when the product or the key is unknown."""
        product = self.product_for(order)
        principal = self.store.principal(principal_id)
        if product is None or principal is None:
            return None
        snapshot = state if state is not None else self.state.snapshot(principal_id)
        decision, ctx = self._decide(
            principal,
            "PlaceOrder",
            product,
            lambda: self.build_context(principal, product, "PlaceOrder", order, snapshot, dry=True),
            unassessable=self.unassessable("PlaceOrder", product, snapshot),
        )
        return OrderCheck(decision=decision, context=ctx, product=product, principal=principal, state=snapshot)

    async def place_order(self, principal_id: str, body: Mapping[str, Any]) -> GatewayResult:
        return await self._check_and_forward(
            principal_id, "PlaceOrder", self.product_for(body), body, method="POST", path="/v2/orders"
        )

    async def edit_order(self, principal_id: str, body: Mapping[str, Any]) -> GatewayResult:
        return await self._check_and_forward(
            principal_id, "EditOrder", self.product_for(body), body, method="PUT", path="/v2/orders"
        )

    async def cancel_order(self, principal_id: str, body: Mapping[str, Any]) -> GatewayResult:
        product = self.product_for(body) or self.store.product(ACCOUNT_RESOURCE)
        return await self._check_and_forward(
            principal_id, "CancelOrder", product, body, method="DELETE", path="/v2/orders"
        )

    async def cancel_all(self, principal_id: str, body: Mapping[str, Any]) -> GatewayResult:
        product = self.product_for(body) or self.store.product(ACCOUNT_RESOURCE)
        return await self._check_and_forward(
            principal_id, "CancelAll", product, body, method="DELETE", path="/v2/orders/all"
        )

    async def set_leverage(self, principal_id: str, product_id: int, body: Mapping[str, Any]) -> GatewayResult:
        product = self.store.product_by_id(product_id)
        path = f"/v2/products/{product_id}/orders/leverage"
        return await self._check_and_forward(principal_id, "SetLeverage", product, body, method="POST", path=path)

    async def close_all(self, principal_id: str, body: Mapping[str, Any]) -> GatewayResult:
        product = self.store.product(ACCOUNT_RESOURCE)
        return await self._check_and_forward(
            principal_id, "CloseAllPositions", product, body, method="POST", path="/v2/positions/close_all"
        )

    async def batch_orders(self, principal_id: str, body: Mapping[str, Any]) -> GatewayResult:
        """Check every order; if any is denied, reject the whole batch and list which orders failed and why."""
        started = time.perf_counter_ns()
        product = self.product_for(body)
        orders = body.get("orders")
        if product is None:
            return GatewayResult(400, {"success": False, "error": {"code": "unknown_product"}})
        if not isinstance(orders, list) or not orders or len(orders) > MAX_BATCH:
            raise BadRequest(f"orders must be a list of 1 to {MAX_BATCH} orders")
        principal = self.store.principal(principal_id)
        if principal is None:
            decision = Decision(allow=False, reasons=(R.UNKNOWN_PRINCIPAL,))
            return GatewayResult(403, blocked_payload(decision), decision)
        snapshot = self.state.snapshot(principal_id)
        checked: list[tuple[Decision, OrderContext, Mapping[str, Any]]] = []
        for index, raw in enumerate(orders):
            if not isinstance(raw, Mapping):
                raise BadRequest(f"order {index} must be a JSON object")
            if (raw.get("product_symbol") or raw.get("product_id") is not None) and self.product_for(raw) != product:
                raise BadRequest(f"order {index} names a different product than the batch")
            order = {**raw, "product_symbol": product.symbol}
            decision, ctx = self._decide(
                principal,
                "PlaceOrder",
                product,
                lambda order=order, index=index: self.build_context(
                    principal, product, "PlaceOrder", order, snapshot, extra_pace=index
                ),
                unassessable=self.unassessable("PlaceOrder", product, snapshot),
            )
            checked.append((decision, ctx, order))
            self.state.record_sent(principal_id)
        failed = [{"index": i, "reasons": list(d.reasons)} for i, (d, _, _) in enumerate(checked) if not d.allow]
        reply: VenueReply | None = None
        upstream_ms: float | None = None
        if failed:
            payload = {
                "success": False,
                "error": {"code": "KAVACH_BLOCKED", "failed": failed, "lane_version": principal.lane_version},
            }
            result = GatewayResult(403, payload)
        else:
            upstream_started = time.perf_counter()
            reply = await self.venue.forward("POST", "/v2/orders/batch", body=dict(body))
            upstream_ms = (time.perf_counter() - upstream_started) * 1000
            if reply.ok and isinstance(reply.result, list):
                for item in reply.result:
                    if isinstance(item, dict) and "id" in item:
                        self.state.record_accepted(principal_id, str(item["id"]))
            result = GatewayResult(reply.status_code, reply.payload)
        overhead_us = (time.perf_counter_ns() - started) // 1000 - int((upstream_ms or 0.0) * 1000)
        for decision, ctx, order in checked:
            self._record(
                principal_id,
                "PlaceOrder",
                product,
                ctx,
                decision,
                order,
                overhead_us=overhead_us // len(checked),
                upstream_ms=upstream_ms,
                reply=None,
            )
        return result

    async def read(self, principal_id: str, path: str, query: Mapping[str, Any] | None = None) -> GatewayResult:
        """Read-only pass-through (orders, positions, products, tickers); no Cedar check, still authenticated."""
        if self.store.principal(principal_id) is None:
            return GatewayResult(403, blocked_payload(Decision(allow=False, reasons=(R.UNKNOWN_PRINCIPAL,))))
        reply = await self.venue.forward("GET", path, query=query)
        return GatewayResult(reply.status_code, reply.payload)

    # ------------------------------------------------------------------ owner approvals

    def verify_owner_code(self, code: str | None) -> bool:
        """The owner's TOTP check, shared by every owner action (close-all, lane approval, resume)."""
        return verify_totp(self._totp_secret, code)

    async def decide_approval(self, approval_id: str, *, code: str | None, approve: bool = True) -> GatewayResult:
        approval = self.approvals.get(approval_id)
        if approval is None:
            return GatewayResult(404, {"success": False, "error": {"code": "unknown_approval"}})
        if approval.status != "pending":
            return GatewayResult(409, {"success": False, "error": {"code": f"approval_{approval.status}"}})
        if not approve:
            self.approvals.resolve(approval_id, "rejected")
            self.bus.publish("approval", approval.as_dict())
            return GatewayResult(200, {"success": True, "result": approval.as_dict()})
        if not self.verify_owner_code(code):
            return GatewayResult(403, {"success": False, "error": {"code": "INVALID_TOTP"}})
        if approval.action != "CloseAllPositions":
            return GatewayResult(400, {"success": False, "error": {"code": "unsupported_approval"}})
        result = await self._check_and_forward(
            approval.principal,
            approval.action,
            self.store.product(ACCOUNT_RESOURCE),
            approval.body,
            method="POST",
            path="/v2/positions/close_all",
            owner_2fa_ok=True,
        )
        status = "approved" if result.decision is not None and result.decision.allow else "rejected"
        self.approvals.resolve(approval_id, status, {"upstream_status": result.status_code})
        self.bus.publish("approval", approval.as_dict())
        return result

    # ------------------------------------------------------------------ views for the dashboard

    def keys(self) -> list[dict[str, Any]]:
        views = []
        for principal in self.store.snapshot().principals.values():
            state = self.state.snapshot(principal.id)
            views.append(
                {
                    "id": principal.id,
                    "kind": principal.kind,
                    "label": principal.label,
                    "archetype": principal.archetype,
                    "approved": principal.approved,
                    "lane_mode": principal.lane_mode,
                    "lane_version": principal.lane_version,
                    "l4_enabled": principal.l4_enabled,
                    "lane": principal.lane.model_dump(mode="json"),
                    "pace_1m": state.pace_1m,
                    "positions": {s: p.size for s, p in state.positions.items()},
                }
            )
        return views
