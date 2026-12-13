"""Is an order risk-reducing, and what is the absolute net delta after it (BTC exposure, in milli-BTC).

An order is risk-reducing if either:
1. it shrinks an existing position in the same product (a reduce_only close, or an opposite-side order no larger
   than the position), or
2. it reduces the absolute net portfolio delta in BTC and does not add short option exposure.

So a perp short that hedges the positive delta of short puts is risk-reducing; a duplicate hedge that overshoots and
grows the delta the other way is not; a new short put is not. Anything that cannot be computed counts as
risk-increasing, so the gate errs towards refusing.
"""

from __future__ import annotations

import math
from decimal import Decimal

from kavach.delta.models import Product
from kavach.state.cache import StateSnapshot


def signed_size(side: str, size: int) -> int:
    return size if side == "buy" else -size


def shrinks_position(*, symbol: str, side: str, size: int, state: StateSnapshot) -> bool:
    position = state.positions.get(symbol)
    if position is None or position.size == 0 or size <= 0 or side not in ("buy", "sell"):
        return False
    signed = signed_size(side, size)
    return (position.size > 0) != (signed > 0) and abs(signed) <= abs(position.size)


def adds_short_option(*, product: Product, side: str, size: int, state: StateSnapshot) -> bool:
    """Selling an option beyond what is held long opens or grows a short option position."""
    if not product.is_option or side != "sell":
        return False
    held = state.positions.get(product.symbol)
    long_held = held.size if held is not None and held.size > 0 else 0
    return size > long_held


def order_delta_btc(*, product: Product, side: str, size: int, state: StateSnapshot) -> Decimal | None:
    unit = state.market.unit_delta_btc(product)
    return None if unit is None else unit * signed_size(side, size)


def can_assess(*, product: Product, state: StateSnapshot) -> bool:
    """True when both the portfolio delta and this product's delta are known."""
    return state.delta_complete and state.market.unit_delta_btc(product) is not None


def is_risk_reducing(*, product: Product, side: str, size: int, state: StateSnapshot) -> bool:
    if size <= 0 or side not in ("buy", "sell"):
        return False
    if shrinks_position(symbol=product.symbol, side=side, size=size, state=state):
        return True
    if adds_short_option(product=product, side=side, size=size, state=state):
        return False
    if not state.delta_complete:
        return False
    delta = order_delta_btc(product=product, side=side, size=size, state=state)
    if delta is None:
        return False
    return abs(state.net_delta_btc + delta) < abs(state.net_delta_btc)


def projected_abs_net_delta_milli(*, product: Product, side: str, size: int, state: StateSnapshot) -> int | None:
    """|net delta after the order| in milli-BTC (rounded up), or None when it cannot be computed."""
    delta = order_delta_btc(product=product, side=side, size=size, state=state)
    if delta is None or not state.delta_complete:
        return None
    return math.ceil(abs(state.net_delta_btc + delta) * 1000)
