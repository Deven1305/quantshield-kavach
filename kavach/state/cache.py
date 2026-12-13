"""Risk state per principal, kept beside the order stream so the gate never polls REST.

Fed by Delta's private WebSocket (fills, orders) and public marks and tickers, or by the replay venue. The gate reads
one frozen ``StateSnapshot`` per decision: positions with marks and BTC delta, P&L in rupees, net delta, pace, cancel
and error rates, and whether the feed is stale. Pace counts every order a principal *sends*, allowed or denied,
because the lane limit describes the bot's behaviour: counting only allowed orders would let a runaway bot through
between denials.
"""

from __future__ import annotations

import math
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import MappingProxyType
from typing import Any

from kavach.delta.models import Product
from kavach.state.market import MarketView

PACE_WINDOW_SECONDS = 60.0
RATE_WINDOW_SECONDS = 300.0
STALE_AFTER_SECONDS = 3.0
IST = timezone(timedelta(hours=5, minutes=30))


@dataclass(frozen=True)
class PositionView:
    size: int
    entry_price: Decimal
    mark_price: Decimal | None = None
    delta_btc: Decimal | None = None
    unrealized_usd: Decimal = Decimal(0)


@dataclass(frozen=True)
class StateSnapshot:
    principal: str
    positions: Mapping[str, PositionView]
    leverage_x100: Mapping[str, int]
    pace_1m: int
    day_pnl_inr: int
    updated_at: float
    realized_usd: Decimal = Decimal(0)
    unrealized_usd: Decimal = Decimal(0)
    net_delta_btc: Decimal = Decimal(0)
    delta_complete: bool = True  # False when some position's delta could not be computed
    cancel_ratio: float = 0.0
    error_rate: float = 0.0
    open_orders: int = 0
    stale: bool = False
    strict: bool = False  # live or replay feed: unknown risk must fail safe
    market: MarketView = field(default_factory=lambda: MarketView(now=0.0))

    def summary(self) -> dict[str, Any]:
        return {
            "principal": self.principal,
            "positions": {
                s: {"size": p.size, "entry": str(p.entry_price), "mark": str(p.mark_price)}
                for s, p in self.positions.items()
            },
            "net_delta_btc": str(self.net_delta_btc),
            "net_delta_milli": int(self.net_delta_btc * 1000),
            "day_pnl_inr": self.day_pnl_inr,
            "pace_1m": self.pace_1m,
            "cancel_ratio": round(self.cancel_ratio, 4),
            "error_rate": round(self.error_rate, 4),
            "open_orders": self.open_orders,
            "stale": self.stale,
        }


@dataclass
class _Position:
    size: int = 0
    entry: Decimal = Decimal(0)


@dataclass
class _Principal:
    positions: dict[str, _Position] = field(default_factory=dict)
    leverage: dict[str, int] = field(default_factory=dict)
    sent: deque[float] = field(default_factory=deque)
    sent_5m: deque[float] = field(default_factory=deque)
    cancels: deque[float] = field(default_factory=deque)
    errors: deque[float] = field(default_factory=deque)
    order_ids: set[str] = field(default_factory=set)
    realized_usd: Decimal = Decimal(0)
    day: date | None = None
    updated_at: float = 0.0


def _trim(window: deque[float], now: float, seconds: float) -> int:
    while window and window[0] <= now - seconds:
        window.popleft()
    return len(window)


class StateCache:
    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.time,
        product_lookup: Callable[[str], Product | None] | None = None,
        inr_per_usd: Decimal | float | str = Decimal(85),
        stale_after: float = STALE_AFTER_SECONDS,
        require_feed: bool = False,
    ) -> None:
        self._clock = clock
        self._lookup = product_lookup or (lambda _symbol: None)
        self._inr = Decimal(str(inr_per_usd))
        self._stale_after = stale_after
        self.require_feed = require_feed
        self._principals: dict[str, _Principal] = {}
        self._order_owner: dict[str, str] = {}
        self._marks: dict[str, Decimal] = {}
        self._option_deltas: dict[str, Decimal] = {}
        self._mark_ivs: dict[str, Decimal] = {}
        self._feed_seen = 0.0

    # ------------------------------------------------------------------ internals

    def _state(self, principal: str) -> _Principal:
        state = self._principals.setdefault(principal, _Principal())
        today = datetime.fromtimestamp(self._clock(), IST).date()
        if state.day != today:  # a new trading day (IST): realized P&L starts again, positions stay
            state.day = today
            state.realized_usd = Decimal(0)
        return state

    def _touch(self, state: _Principal) -> None:
        state.updated_at = self._clock()

    # ------------------------------------------------------------------ order flow (from the gateway)

    def record_sent(self, principal: str) -> None:
        """One order (or batch member) sent by the principal, whatever the decision."""
        now = self._clock()
        state = self._state(principal)
        state.sent.append(now)
        state.sent_5m.append(now)
        self._touch(state)

    def record_accepted(self, principal: str, order_id: str | None) -> None:
        if order_id:
            self._state(principal).order_ids.add(order_id)
            self._order_owner[order_id] = principal

    def owner_of(self, order_id: str) -> str | None:
        return self._order_owner.get(order_id)

    def record_closed(self, order_id: str) -> None:
        """An order left the book (filled or cancelled): it no longer counts as open."""
        owner = self._order_owner.get(order_id)
        if owner is not None:
            self._state(owner).order_ids.discard(order_id)

    def close_all_orders(self, principal: str) -> None:
        """After a cancel-all: none of the principal's orders are open any more."""
        self._state(principal).order_ids.clear()

    def record_cancel(self, principal: str) -> None:
        state = self._state(principal)
        state.cancels.append(self._clock())
        self._touch(state)

    def record_error(self, principal: str) -> None:
        state = self._state(principal)
        state.errors.append(self._clock())
        self._touch(state)

    def set_leverage(self, principal: str, symbol: str, leverage_x100: int) -> None:
        state = self._state(principal)
        state.leverage[symbol] = leverage_x100
        self._touch(state)

    # ------------------------------------------------------------------ positions and P&L

    def _contract_value(self, symbol: str) -> Decimal:
        product = self._lookup(symbol)
        return product.contract_value if product is not None else Decimal(1)

    def apply_fill(
        self, principal: str, symbol: str, side: str, size: int, price: Decimal, *, fee_usd: Decimal = Decimal(0)
    ) -> Decimal:
        """Move a position by a fill and book realized P&L on the closed part. Returns the realized USD of this fill."""
        state = self._state(principal)
        signed = size if side == "buy" else -size
        current = state.positions.get(symbol, _Position())
        realized = Decimal(0)
        if current.size != 0 and (current.size > 0) != (signed > 0):
            closed = min(abs(signed), abs(current.size))
            direction = 1 if current.size > 0 else -1
            realized = closed * self._contract_value(symbol) * (price - current.entry) * direction
        new_size = current.size + signed
        if new_size == 0:
            state.positions.pop(symbol, None)
        elif current.size == 0 or (current.size > 0) != (new_size > 0):
            state.positions[symbol] = _Position(new_size, price)  # opened, or flipped through zero
        elif abs(new_size) > abs(current.size):
            weighted = current.entry * abs(current.size) + price * size
            state.positions[symbol] = _Position(new_size, weighted / abs(new_size))
        else:
            state.positions[symbol] = _Position(new_size, current.entry)
        state.realized_usd += realized - fee_usd
        self._touch(state)
        return realized - fee_usd

    def set_position(self, principal: str, symbol: str, size: int, entry: Decimal) -> None:
        """Seed a position (start-up from REST); no realized P&L is booked."""
        state = self._state(principal)
        if size == 0:
            state.positions.pop(symbol, None)
        else:
            state.positions[symbol] = _Position(size, entry)
        self._touch(state)

    def reset(self, principal: str) -> None:
        """Forget a principal entirely (a new scenario run)."""
        self._principals.pop(principal, None)
        self._order_owner = {k: v for k, v in self._order_owner.items() if v != principal}

    # ------------------------------------------------------------------ market data

    def set_mark(self, symbol: str, price: Decimal) -> None:
        if price > 0:
            self._marks[symbol] = price
            self._feed_seen = self._clock()

    def set_option_greeks(self, symbol: str, *, delta: Decimal | None = None, mark_iv: Decimal | None = None) -> None:
        if delta is not None:
            self._option_deltas[symbol] = delta
        if mark_iv is not None and mark_iv > 0:
            self._mark_ivs[symbol] = mark_iv
        self._feed_seen = self._clock()

    def mark_feed_alive(self) -> None:
        self._feed_seen = self._clock()

    def is_stale(self) -> bool:
        return self.require_feed and self._clock() - self._feed_seen > self._stale_after

    def market_view(self) -> MarketView:
        return MarketView(
            now=self._clock(),
            marks=MappingProxyType(dict(self._marks)),
            option_deltas=MappingProxyType(dict(self._option_deltas)),
            mark_ivs=MappingProxyType(dict(self._mark_ivs)),
        )

    # ------------------------------------------------------------------ views

    def principals(self) -> list[str]:
        return list(self._principals)

    def snapshot(self, principal: str) -> StateSnapshot:
        now = self._clock()
        state = self._state(principal)
        market = self.market_view()
        positions: dict[str, PositionView] = {}
        unrealized = Decimal(0)
        net_delta = Decimal(0)
        complete = True
        for symbol, position in state.positions.items():
            mark = market.mark(symbol)
            product = self._lookup(symbol)
            cv = product.contract_value if product is not None else Decimal(1)
            pnl = position.size * cv * (mark - position.entry) if mark is not None else Decimal(0)
            unit = market.unit_delta_btc(product) if product is not None else None
            delta = unit * position.size if unit is not None else None
            if delta is None:
                complete = False
            else:
                net_delta += delta
            unrealized += pnl
            positions[symbol] = PositionView(position.size, position.entry, mark, delta, pnl)
        sends_5m = _trim(state.sent_5m, now, RATE_WINDOW_SECONDS)
        cancels = _trim(state.cancels, now, RATE_WINDOW_SECONDS)
        errors = _trim(state.errors, now, RATE_WINDOW_SECONDS)
        total_inr = (state.realized_usd + unrealized) * self._inr
        return StateSnapshot(
            principal=principal,
            positions=MappingProxyType(positions),
            leverage_x100=MappingProxyType(dict(state.leverage)),
            pace_1m=_trim(state.sent, now, PACE_WINDOW_SECONDS),
            day_pnl_inr=math.floor(total_inr),  # floor: a loss is never rounded towards zero
            updated_at=state.updated_at,
            realized_usd=state.realized_usd,
            unrealized_usd=unrealized,
            net_delta_btc=net_delta,
            delta_complete=complete,
            cancel_ratio=cancels / max(1, sends_5m),
            error_rate=errors / max(1, sends_5m),
            open_orders=len(state.order_ids),
            stale=self.is_stale(),
            strict=self.require_feed,
            market=market,
        )
