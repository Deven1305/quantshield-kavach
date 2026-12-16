"""Delta's dead man's switch as KAVACH's own fail-safe: a heartbeat over the demo key's products, acknowledged every
few seconds only while the watcher is ticking. If the watcher hangs or the server dies, the acknowledgements stop and
Delta cancels the open orders itself within the TTL. Delta never closes positions on expiry.

A deliberate stop is not special-cased: switching the heartbeat off on shutdown would leave open orders unprotected
(failing open), so a stopped KAVACH always lets it lapse.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from kavach.delta.rest import DeltaRest

log = logging.getLogger("kavach.actions.heartbeat")


class HeartbeatKeeper:
    def __init__(
        self,
        rest: DeltaRest,
        *,
        heartbeat_id: str = "kavach-watch",
        contract_types: Sequence[str] = ("perpetual_futures", "call_options", "put_options"),
        underlying_assets: Sequence[str] = ("BTC",),
        ttl_ms: int = 15_000,
        every_seconds: float = 5.0,
        healthy: Callable[[], bool] = lambda: True,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._rest = rest
        self.heartbeat_id = heartbeat_id
        self._contract_types = list(contract_types)
        self._underlyings = list(underlying_assets)
        self.ttl_ms = ttl_ms
        self._every = every_seconds
        self._healthy = healthy
        self._clock = clock
        self._sleep = sleep
        self.created = False
        self.last_ack: float | None = None
        self.acks = 0
        self.error: str | None = None
        self.paused_for_watcher = False

    def status(self) -> dict[str, Any]:
        now = self._clock()
        alive = self.last_ack is not None and (now - self.last_ack) * 1000 < self.ttl_ms
        return {
            "heartbeat_id": self.heartbeat_id,
            "ttl_ms": self.ttl_ms,
            "created": self.created,
            "last_ack": self.last_ack,
            "acks": self.acks,
            "alive": alive,
            "watcher_healthy": not self.paused_for_watcher,
            "error": self.error,
        }

    async def beat(self) -> None:
        """One step: create once, then acknowledge if the watcher is healthy (otherwise let the heartbeat lapse)."""
        if not self.created:
            await self._rest.heartbeat_create(
                self.heartbeat_id,
                contract_types=self._contract_types,
                underlying_assets=self._underlyings,
                default_ttl_ms=self.ttl_ms,
            )
            self.created = True
        if not self._healthy():
            self.paused_for_watcher = True
            return
        self.paused_for_watcher = False
        await self._rest.heartbeat_ack(self.heartbeat_id, self.ttl_ms)
        self.last_ack = self._clock()
        self.acks += 1
        self.error = None

    async def run(self) -> None:
        while True:
            try:
                await self.beat()
            except Exception as exc:  # keep trying: Delta cancels the orders anyway if acks stay missing
                error = f"{type(exc).__name__}: {exc}"
                if error != self.error:  # once per new error, not every few seconds while it lasts
                    log.warning("heartbeat step failed: %s", error)
                self.error = error
            await self._sleep(self._every)
