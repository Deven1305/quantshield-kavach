"""Turn a shadow week of behaviour into a lane: a high quantile of what the key did, plus a margin.

Numeric limits are ``quantile(q) * margin`` (defaults q = 0.99, margin = 1.25), rounded down to the instrument's
natural unit (whole lots for size, 10 milli-BTC for delta, 0.25x for leverage, whole orders for pace) so a lane never
allows more than the formula says. Sets (underlyings, product kinds, order types) are what the key actually used.
``perp_hedge_only`` is set when perps only ever shrank the delta. The day-loss cap is never learned: it is always the
owner's own number. Keys with fewer than 30 orders start from an archetype template instead, marked "template".
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from kavach.delta.models import CALL, PERPETUAL, PUT
from kavach.gateway.entities import Lane
from kavach.lanes.features import KeyFeatures
from kavach.lanes.templates import TEMPLATES

ALL_HOURS_THRESHOLD = 20  # a key active in 20 or more distinct IST hours gets "any hour"


@dataclass(frozen=True)
class FitParams:
    quantile: float = 0.99
    margin: float = 1.25
    min_orders: int = 30


@dataclass(frozen=True)
class FittedLane:
    lane: Lane
    source: str  # "learned" or "template"
    evidence: dict[str, Any] = field(default_factory=dict)


def _limit(values: np.ndarray, params: FitParams, unit: int) -> int:
    if values.size == 0:
        return 0
    observed = float(np.quantile(values, params.quantile, method="lower"))
    return int(math.floor(observed * params.margin / unit) * unit)


def _hours(active: frozenset[int]) -> tuple[int, ...]:
    if len(active) >= ALL_HOURS_THRESHOLD:
        return ()
    widened = {(h + d) % 24 for h in active for d in (-1, 0, 1)}  # an hour of slack either side
    return tuple(sorted(widened))


def fit_lane(
    features: KeyFeatures,
    *,
    day_loss_cap_inr: int,
    archetype: str = "trend_follower",
    params: FitParams | None = None,
) -> FittedLane:
    params = params or FitParams()
    if day_loss_cap_inr <= 0:
        raise ValueError("the owner must set a positive day-loss cap")
    if features.orders < params.min_orders:
        template = TEMPLATES.get(archetype, TEMPLATES["trend_follower"])
        lane = template.model_copy(update={"day_loss_cap_inr": day_loss_cap_inr})
        return FittedLane(lane, "template", {"orders": features.orders, "archetype": archetype})
    trades_options = bool(features.kinds & {CALL, PUT})
    lane = Lane(
        allowed_underlyings=tuple(sorted(features.underlyings)),
        allowed_kinds=tuple(sorted(features.kinds)),
        perp_hedge_only=trades_options and PERPETUAL in features.kinds and features.perps_only_reduced_delta,
        allowed_order_types=tuple(sorted(features.order_types)),
        max_size=max(features.lot, _limit(features.sizes, params, features.lot)),
        max_leverage_x100=max(100, _limit(features.leverage_x100, params, 25)),
        max_pace_1m=max(1, _limit(features.pace_1m, params, 1)),
        max_net_delta_milli=max(10, _limit(features.abs_net_delta_milli, params, 10)),
        day_loss_cap_inr=day_loss_cap_inr,
        active_hours_ist=_hours(features.active_hours_ist),
    )
    evidence = {
        "orders": features.orders,
        "days": round(features.days, 1),
        "quantile": params.quantile,
        "margin": params.margin,
        "cancel_ratio": round(features.cancel_ratio, 3),
        "median_days_to_expiry": None
        if features.median_days_to_expiry is None
        else round(features.median_days_to_expiry, 1),
        "median_hold_hours": round(float(np.median(features.holding_seconds)) / 3600, 1)
        if features.holding_seconds.size
        else None,
    }
    return FittedLane(lane, "learned", evidence)
