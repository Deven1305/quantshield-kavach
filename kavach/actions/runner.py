"""The ladder at work: it follows the gate's decision events and the watcher's events on the bus, checks each key's
day loss and the cool-downs every second, and hands every transition to the actions engine.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable

from kavach.actions.engine import ActionEngine
from kavach.gateway.bus import Event
from kavach.gateway.service import GatewayService
from kavach.watch.ladder import FROZEN, L1, L3, L4, NORMAL, Ladder, Transition

TRIPS = frozenset({L3, L4, FROZEN})

log = logging.getLogger("kavach.actions.runner")


def build_ladder(service: GatewayService) -> Ladder:
    """The ladder reads principals from the gate and positions from the state (for the leaked-key pattern)."""

    def underlying_of(symbol: str) -> str | None:
        product = service.store.product(symbol)
        return product.underlying if product is not None else None

    def has_position_in(key: str, underlying: str) -> bool:
        positions = service.state.snapshot(key).positions
        return any(p.size and underlying_of(symbol) == underlying for symbol, p in positions.items())

    return Ladder(service.store.principal, underlying_of=underlying_of, has_position_in=has_position_in)


class LadderRunner:
    def __init__(
        self,
        ladder: Ladder,
        engine: ActionEngine,
        gateway: GatewayService,
        *,
        clock: Callable[[], float] = time.time,
        tick_seconds: float = 1.0,
        on_trip: Callable[[Transition], list[tuple[str, str]]] | None = None,
    ) -> None:
        self.ladder = ladder
        self._on_trip = on_trip
        self.engine = engine
        self._gateway = gateway
        self._clock = clock
        self._tick = tick_seconds

    def _apply(self, transition: Transition | None) -> Transition | None:
        if transition is not None:
            self.engine.apply(transition)
            if self._on_trip is not None and transition.to_mode in TRIPS:
                self._warn(transition)
        return transition

    def _warn(self, trip: Transition) -> None:
        """Look-alikes of a tripped key get an L1 early warning: only keys at NORMAL, and never anything above L1."""
        for key, cause in self._on_trip(trip) if self._on_trip else []:
            if self.ladder.mode(key) == NORMAL:
                warning = self.ladder.force(key, L1, self._clock(), cause=cause)
                if warning is not None:
                    self.engine.apply(warning)

    def handle(self, event: Event) -> Transition | None:
        if event.topic == "watch":
            return self._apply(self.ladder.on_watch(event.data))
        if event.topic == "decision":
            return self._apply(self.ladder.on_decision(event.data))
        return None

    def check(self, now: float | None = None) -> list[Transition]:
        now = self._clock() if now is None else now
        found = []
        for key in self._gateway.state.principals():
            if self._gateway.store.principal(key) is None:
                continue
            transition = self.ladder.on_risk(key, now, self._gateway.state.snapshot(key).day_pnl_inr)
            if transition is not None:
                found.append(transition)
        found.extend(self.ladder.on_tick(now))
        for transition in found:
            self._apply(transition)
        return found

    def resume(self, key: str) -> Transition | None:
        """The owner's resume; the caller has checked the TOTP code."""
        return self._apply(self.ladder.resume(key, self._clock()))

    def force(self, key: str, mode: str, *, cause: str = "owner request") -> Transition | None:
        return self._apply(self.ladder.force(key, mode, self._clock(), cause=cause))

    async def _follow(self) -> None:
        async with contextlib.aclosing(self._gateway.bus.subscribe()) as feed:
            async for event in feed:
                if event is None:
                    continue
                try:
                    self.handle(event)
                except Exception:  # one bad event must not stop the ladder
                    log.exception("ladder could not handle a %s event", event.topic)

    async def run(self, *, speed: float = 1.0) -> None:
        follower = asyncio.create_task(self._follow())
        try:
            while True:
                try:
                    self.check()
                except Exception:
                    log.exception("ladder check failed")
                await asyncio.sleep(self._tick / speed)
        finally:
            follower.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await follower
