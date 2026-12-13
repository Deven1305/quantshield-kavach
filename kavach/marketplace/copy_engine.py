"""Delta's copy engine, simulated, with KAVACH checking every creator order against the strategy's mandate first.

For each creator order the gate decides with principal = the Strategy (no subscriber key is involved on Delta's
Marketplace, so the strategy is where a check can live). Allowed: each copying subscriber gets the order scaled to their
capital. Out of mandate: new copies pause for the strategy at once, open copies stay (their trailing stops still
apply), and a ``mandate`` event carries the diff. Each subscriber then chooses: follow (accept the new style; needs
their 2FA) or exit (their copied positions close with reduce_only orders). Every step goes to the copy log.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from kavach.gateway.service import GatewayService
from kavach.marketplace.mandate import Mandate, mandate_diff

COPYING, PAUSED, FOLLOWING, EXITED = "copying", "paused", "following", "exited"


@dataclass
class Subscriber:
    id: str
    capital_usd: float
    status: str = COPYING
    positions: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class CopyLogRow:
    ts: float
    strategy: str
    subscriber: str
    creator_order: dict[str, Any]
    mirrored_order: dict[str, Any] | None
    decision: str
    reasons: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "ts": self.ts,
            "strategy": self.strategy,
            "subscriber": self.subscriber,
            "creator_order": self.creator_order,
            "mirrored_order": self.mirrored_order,
            "decision": self.decision,
            "reasons": list(self.reasons),
        }


class CopyEngine:
    def __init__(
        self,
        gateway: GatewayService,
        strategy: str,
        mandate: Mandate,
        subscribers: list[Subscriber],
        *,
        creator_capital_usd: float,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._gateway = gateway
        self.strategy = strategy
        self.mandate = mandate
        self.subscribers = {s.id: s for s in subscribers}
        self._creator_capital = creator_capital_usd
        self._clock = clock
        self.log: list[CopyLogRow] = []
        self.breaches: list[dict[str, Any]] = []

    def _row(self, sub: str, order: dict[str, Any], mirrored: dict[str, Any] | None, decision: str, reasons=()) -> None:
        row = CopyLogRow(self._clock(), self.strategy, sub, dict(order), mirrored, decision, tuple(reasons))
        self.log.append(row)
        self._gateway.bus.publish("mandate", {"kind": "copy", **row.as_dict()})

    def _mirror(self, sub: Subscriber, order: dict[str, Any]) -> dict[str, Any]:
        size = max(1, round(int(order["size"]) * sub.capital_usd / self._creator_capital))
        mirrored = {**order, "size": size}
        signed = size if order["side"] == "buy" else -size
        symbol = order["product_symbol"]
        sub.positions[symbol] = sub.positions.get(symbol, 0) + signed
        return mirrored

    async def on_creator_order(self, order: dict[str, Any], *, leverage_x100: int) -> dict[str, Any]:
        """Check the creator's order (with the leverage it uses) through the gate, then copy or pause."""
        started = time.perf_counter()
        product = self._gateway.product_for(order)
        reasons: list[str] = []
        # On Delta the creator's own order runs on the creator's account whatever happens here; KAVACH decides what
        # gets copied. Both the leverage change and the order are checked, so the breach lists every reason.
        if product is not None:
            lev = await self._gateway.set_leverage(self.strategy, product.id, {"leverage": str(leverage_x100 / 100)})
            if lev.decision is not None and not lev.decision.allow:
                reasons += list(lev.decision.reasons)
        result = await self._gateway.place_order(self.strategy, order)
        if result.decision is not None and not result.decision.allow:
            reasons += list(result.decision.reasons)
        if reasons:
            return self._breach(order, leverage_x100, sorted(set(reasons)), started)
        for sub in self.subscribers.values():
            if sub.status in (COPYING, FOLLOWING):
                self._row(sub.id, order, self._mirror(sub, order), "copied")
        return {
            "decision": "copied",
            "copies": sum(1 for s in self.subscribers.values() if s.status in (COPYING, FOLLOWING)),
        }

    def _breach(self, order: dict[str, Any], leverage_x100: int, reasons: list[str], started: float) -> dict[str, Any]:
        paused = []
        for sub in self.subscribers.values():
            if sub.status == COPYING:
                sub.status = PAUSED
                paused.append(sub.id)
            if sub.status == FOLLOWING:
                self._row(sub.id, order, self._mirror(sub, order), "copied (follows the new style)", reasons)
            else:
                self._row(sub.id, order, None, "paused" if sub.status == PAUSED else sub.status, reasons)
        pause_ms = (time.perf_counter() - started) * 1000
        breach = {
            "kind": "breach",
            "ts": self._clock(),
            "strategy": self.strategy,
            "reasons": reasons,
            "diff": mandate_diff(self.mandate, order, leverage_x100),
            "paused": paused,
            "pause_ms": round(pause_ms, 2),
            "open_copies_kept": {s.id: dict(s.positions) for s in self.subscribers.values() if s.positions},
        }
        self.breaches.append(breach)
        self._gateway.bus.publish("mandate", breach)
        return {"decision": "paused", **breach}

    def choose(self, subscriber: str, choice: str, *, code: str | None = None) -> dict[str, Any]:
        """A subscriber's answer to a breach: ``follow`` (needs their 2FA) or ``exit``."""
        sub = self.subscribers[subscriber]
        if choice == "follow":
            if not self._gateway.verify_owner_code(code):
                raise PermissionError("following a new style needs the subscriber's 2FA code")
            sub.status = FOLLOWING
            self._row(sub.id, {}, None, "chose to follow the new style")
            return {"subscriber": sub.id, "status": sub.status}
        if choice == "exit":
            closes = [
                {"product_symbol": s, "size": abs(n), "side": "sell" if n > 0 else "buy", "reduce_only": True}
                for s, n in sub.positions.items()
                if n
            ]
            sub.positions = {}
            sub.status = EXITED
            for close in closes:
                self._row(sub.id, {}, close, "exit: closed with reduce_only")
            return {"subscriber": sub.id, "status": sub.status, "closed": closes}
        raise ValueError("choice must be follow or exit")
