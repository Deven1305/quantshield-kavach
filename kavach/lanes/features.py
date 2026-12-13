"""Per-key behaviour features from a shadow week of order events.

What a key trades (underlyings, product kinds, order types), how much (size per order, leverage), how fast (orders per
minute, rolling 60 s, counting every order placed), when (active hours in IST), how it manages risk (net delta held,
whether perps only ever shrank the delta) and how it behaves (cancel ratio, holding time). The fitter turns these
into a lane; the numeric arrays are kept whole so the fitter can choose its quantile.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from statistics import median

import numpy as np

from kavach.delta.models import CALL, PERPETUAL, PUT
from kavach.lanes.records import OrderRecord

IST = timezone(timedelta(hours=5, minutes=30))
PACE_WINDOW_SECONDS = 60.0


@dataclass(frozen=True)
class KeyFeatures:
    key: str
    orders: int
    days: float
    underlyings: frozenset[str]
    kinds: frozenset[str]
    order_types: frozenset[str]
    sizes: np.ndarray = field(repr=False)
    leverage_x100: np.ndarray = field(repr=False)
    pace_1m: np.ndarray = field(repr=False)
    abs_net_delta_milli: np.ndarray = field(repr=False)
    holding_seconds: np.ndarray = field(repr=False)
    active_hours_ist: frozenset[int]
    cancel_ratio: float
    perps_only_reduced_delta: bool
    lot: int
    median_days_to_expiry: float | None


def _rolling_pace(times: np.ndarray) -> np.ndarray:
    """For each order, how many orders the key placed in the 60 s up to and including it."""
    if times.size == 0:
        return np.zeros(0, dtype=int)
    start = np.searchsorted(times, times - PACE_WINDOW_SECONDS, side="right")
    return np.arange(1, times.size + 1) - start


def _holding_times(places: Sequence[OrderRecord]) -> np.ndarray:
    """How long each position stayed open, per symbol, from the signed sizes of the orders (assumed filled)."""
    open_since: dict[str, float] = {}
    position: Counter[str] = Counter()
    holds: list[float] = []
    for record in places:
        before = position[record.symbol]
        position[record.symbol] += record.size if record.side == "buy" else -record.size
        after = position[record.symbol]
        if before == 0 and after != 0:
            open_since[record.symbol] = record.ts
        elif after == 0 or (before > 0) != (after > 0):
            holds.append(record.ts - open_since.pop(record.symbol, record.ts))
            if after != 0:
                open_since[record.symbol] = record.ts
    return np.array(holds, dtype=float)


def _lot(sizes: np.ndarray) -> int:
    """The natural size unit: the largest of 100, 10 or 1 contracts that at least 90% of orders are multiples of
    (odd-sized hedges must not hide the lot the strategy actually trades in)."""
    for unit in (100, 10):
        if sizes.size and float(np.mean(sizes % unit == 0)) >= 0.9:
            return unit
    return 1


def compute_features(records: Sequence[OrderRecord]) -> KeyFeatures:
    if not records:
        raise ValueError("no order events to learn from")
    ordered = sorted(records, key=lambda r: r.ts)
    places = [r for r in ordered if r.event == "place"]
    cancels = sum(1 for r in ordered if r.event == "cancel")
    times = np.array([r.ts for r in places], dtype=float)
    sizes = np.array([r.size for r in places], dtype=int)
    perps = [r for r in places if r.kind == PERPETUAL]
    expiries = [r.days_to_expiry for r in places if r.kind in (CALL, PUT) and r.days_to_expiry is not None]
    return KeyFeatures(
        key=ordered[0].key,
        orders=len(places),
        days=(ordered[-1].ts - ordered[0].ts) / 86_400 if len(ordered) > 1 else 0.0,
        underlyings=frozenset(r.underlying for r in places),
        kinds=frozenset(r.kind for r in places),
        order_types=frozenset(r.order_type for r in places),
        sizes=sizes,
        leverage_x100=np.array([r.leverage_x100 for r in places], dtype=int),
        pace_1m=_rolling_pace(times),
        abs_net_delta_milli=np.array([abs(r.delta_after_milli) for r in ordered], dtype=int),
        holding_seconds=_holding_times(places),
        active_hours_ist=frozenset(datetime.fromtimestamp(r.ts, IST).hour for r in places),
        cancel_ratio=cancels / max(1, len(places)),
        perps_only_reduced_delta=all(abs(r.delta_after_milli) < abs(r.delta_before_milli) for r in perps),
        lot=_lot(sizes),
        median_days_to_expiry=median(expiries) if expiries else None,
    )
