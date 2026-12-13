"""The actions engine: applies a ladder transition to the gate, then runs the level's side effects.

The mode goes into the gate first, as one atomic swap of the principal's entity, so the very next order is checked
under it; side effects run after, as tasks, and never block the order path:
- L2_THROTTLE: a token bucket at the lane's pace (removed when the key leaves L2);
- L3_RISK_REDUCING and FROZEN_2FA: cancel the key's open orders that are not reduce_only (they can only add risk);
- L4_FLATTEN: flatten (cancel everything, then banded, sliced reduce_only closes).
Applying the mode a key already has does nothing, so a repeated transition never repeats a side effect. Every
transition and action is logged with its numbers and published (topics ``ladder`` and ``action``) for alerts.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from typing import Any

from kavach.actions.flatten import Flattener
from kavach.actions.log import ActionLog
from kavach.actions.throttle import ThrottleBook
from kavach.gateway.entities import PrincipalRecord
from kavach.gateway.service import GatewayService
from kavach.watch.ladder import FROZEN, L2, L3, L4, Transition

log = logging.getLogger("kavach.actions")


class ActionEngine:
    def __init__(
        self,
        gateway: GatewayService,
        *,
        throttles: ThrottleBook,
        flattener: Flattener,
        action_log: ActionLog | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._gateway = gateway
        self.throttles = throttles
        self._flattener = flattener
        self._log = action_log
        self._clock = clock
        self._tasks: set[asyncio.Task[None]] = set()

    def apply(self, transition: Transition) -> PrincipalRecord | None:
        key, mode = transition.key, transition.to_mode
        principal = self._gateway.store.principal(key)
        if principal is None:
            log.warning("ladder transition for unknown key %s ignored", key)
            return None
        if principal.lane_mode == mode:
            return principal  # already applied: no repeated side effects
        record = self._gateway.store.update_principal(key, lane_mode=mode)
        row = transition.as_dict() | {"applied_mode": mode, "lane_version": record.lane_version}
        self._gateway.bus.publish("ladder", row)
        if self._log is not None:
            self._log.transition(row)
        if principal.lane_mode == L2 and mode != L2:
            self.throttles.remove(key)
            self._record(key, "throttle_off", {"from": L2}, {"ok": True})
        if mode == L2:
            self.throttles.configure(key, record.lane.max_pace_1m)
            self._record(key, "throttle_on", {"per_minute": record.lane.max_pace_1m}, {"ok": True})
        if mode in (L3, FROZEN):
            self._spawn(self._cancel_risk_increasing(key, record))
        if mode == L4:
            self._spawn(self._flatten(key))
        return record

    def _record(self, key: str, kind: str, detail: dict[str, Any], result: dict[str, Any]) -> None:
        row = {"ts": self._clock(), "key": key, "kind": kind, "detail": detail, "result": result}
        self._gateway.bus.publish("action", row)
        if self._log is not None:
            self._log.action(row)

    def _spawn(self, coroutine: Any) -> None:
        task = asyncio.get_running_loop().create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def idle(self) -> None:
        """Wait for the side effects in flight (tests, and shutdown)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    async def _cancel_risk_increasing(self, key: str, record: PrincipalRecord) -> None:
        body = {
            "contract_types": ",".join(record.lane.allowed_kinds),
            "cancel_limit_orders": True,
            "cancel_stop_orders": True,
            "cancel_reduce_only_orders": False,  # reduce_only orders can only shrink positions: keep them
        }
        try:
            result = await self._gateway.cancel_all(key, body)
            outcome = {"status": result.status_code, "ok": 200 <= result.status_code < 300}
        except Exception as exc:  # report it; the gate already refuses new risk in this mode
            outcome = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        self._record(key, "cancel_risk_increasing", body, outcome)

    async def _flatten(self, key: str) -> None:
        try:
            report = (await self._flattener.run(key)).as_dict()
            outcome = {"ok": report["flat"], "orders": len(report["orders"]), "residual": report["residual"]}
        except Exception as exc:  # report it; the gate already refuses new risk in L4
            report, outcome = {}, {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        self._record(key, "flatten", report, outcome)
