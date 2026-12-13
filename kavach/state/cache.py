"""Risk state per principal, kept beside the order stream so the gate never polls REST.

The gate reads one immutable ``StateSnapshot`` per decision. Pace counts every order a principal *sends*, allowed or
denied, because the lane limit describes the bot's behaviour: counting only allowed orders would let a runaway bot
through between denials. Phase 3 extends this with fills, marks, P&L in rupees, net delta and a staleness guard.
"""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from types import MappingProxyType

PACE_WINDOW_SECONDS = 60.0


@dataclass(frozen=True)
class PositionView:
    size: int
    entry_price: Decimal


@dataclass(frozen=True)
class StateSnapshot:
    principal: str
    positions: Mapping[str, PositionView]
    leverage_x100: Mapping[str, int]
    pace_1m: int
    day_pnl_inr: int
    updated_at: float


@dataclass
class _PrincipalState:
    positions: dict[str, PositionView] = field(default_factory=dict)
    leverage_x100: dict[str, int] = field(default_factory=dict)
    sent: deque[float] = field(default_factory=deque)
    order_ids: set[str] = field(default_factory=set)
    updated_at: float = 0.0


class StateCache:
    def __init__(self, *, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._principals: dict[str, _PrincipalState] = {}
        self._order_owner: dict[str, str] = {}

    def _state(self, principal: str) -> _PrincipalState:
        return self._principals.setdefault(principal, _PrincipalState())

    def _pace(self, state: _PrincipalState, now: float) -> int:
        while state.sent and state.sent[0] <= now - PACE_WINDOW_SECONDS:
            state.sent.popleft()
        return len(state.sent)

    def snapshot(self, principal: str) -> StateSnapshot:
        now = self._clock()
        state = self._state(principal)
        return StateSnapshot(
            principal=principal,
            positions=MappingProxyType(dict(state.positions)),
            leverage_x100=MappingProxyType(dict(state.leverage_x100)),
            pace_1m=self._pace(state, now),
            day_pnl_inr=0,
            updated_at=state.updated_at,
        )

    def record_sent(self, principal: str) -> None:
        """One order (or batch member) sent by the principal, whatever the decision."""
        now = self._clock()
        state = self._state(principal)
        state.sent.append(now)
        state.updated_at = now

    def record_accepted(self, principal: str, order_id: str | None) -> None:
        if order_id:
            self._state(principal).order_ids.add(order_id)
            self._order_owner[order_id] = principal

    def owner_of(self, order_id: str) -> str | None:
        return self._order_owner.get(order_id)

    def set_leverage(self, principal: str, symbol: str, leverage_x100: int) -> None:
        state = self._state(principal)
        state.leverage_x100[symbol] = leverage_x100
        state.updated_at = self._clock()

    def apply_fill(self, principal: str, symbol: str, side: str, size: int, price: Decimal) -> None:
        """Move a position by a fill; the entry price is the size-weighted average while the position grows."""
        state = self._state(principal)
        signed = size if side == "buy" else -size
        current = state.positions.get(symbol, PositionView(0, Decimal(0)))
        new_size = current.size + signed
        if new_size == 0:
            state.positions.pop(symbol, None)
        elif current.size == 0 or (current.size > 0) != (new_size > 0):
            state.positions[symbol] = PositionView(new_size, price)  # opened, or flipped through zero
        elif abs(new_size) > abs(current.size):
            weighted = current.entry_price * abs(current.size) + price * size
            state.positions[symbol] = PositionView(new_size, weighted / abs(new_size))
        else:
            state.positions[symbol] = PositionView(new_size, current.entry_price)
        state.updated_at = self._clock()
