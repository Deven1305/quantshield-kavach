"""Risk arithmetic the gate needs: is an order risk-reducing, and what is the absolute net delta after it.

Phase 2 ships the conservative stub from the build plan: an order is risk-reducing only when it is ``reduce_only`` and
shrinks an existing position in the same product. Anything the stub cannot prove is treated as risk-increasing, so the
gate errs on the side of refusing. Phase 3 replaces it with the full rule (net delta in BTC, short-option exposure).
"""

from __future__ import annotations

from kavach.state.cache import StateSnapshot


def is_risk_reducing(*, symbol: str, side: str, size: int, reduce_only: bool, state: StateSnapshot) -> bool:
    position = state.positions.get(symbol)
    if not reduce_only or position is None or size <= 0:
        return False
    closes_long = position.size > 0 and side == "sell"
    closes_short = position.size < 0 and side == "buy"
    return (closes_long or closes_short) and size <= abs(position.size)


def projected_abs_net_delta_milli(*, symbol: str, side: str, size: int, state: StateSnapshot) -> int:
    """Phase 2 placeholder: 0 (no delta limit is enforced until Phase 3 computes delta from positions and greeks)."""
    return 0
