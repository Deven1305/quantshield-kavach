"""A Marketplace strategy's mandate, learned from its creator's history with the lane fitter.

A mandate is what subscribers signed up for: the underlyings and products the creator trades, the leverage and size,
and (shown, not enforced by the gate) the holding times and trades per day. It compiles to a ``Strategy`` principal,
whose lane the gate's MANDATE_* policies check for every creator order before any subscriber copy is placed.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from kavach.delta.models import PERPETUAL
from kavach.gateway.entities import Lane, PrincipalRecord
from kavach.sims.data.shadow_week import CreatorTrade

QUANTILE, MARGIN = 0.99, 1.25  # the lane fitter's defaults


@dataclass(frozen=True)
class Mandate:
    strategy: str
    underlyings: tuple[str, ...]
    max_leverage_x100: int
    max_size: int
    hold_hours: tuple[float, float]
    trades_per_day: float
    trades: int

    def card(self) -> dict[str, Any]:
        low, high = self.hold_hours
        return {
            "strategy": self.strategy,
            "underlyings": list(self.underlyings),
            "max_leverage": f"{self.max_leverage_x100 / 100:g}x",
            "max_size": self.max_size,
            "hold_hours": f"{low:.0f} to {high:.0f} hours",
            "trades_per_day": round(self.trades_per_day, 1),
            "learned_from": f"{self.trades} trades",
        }


def _underlying(symbol: str) -> str:
    return symbol.removesuffix("USD")


def learn_mandate(strategy: str, history: Sequence[CreatorTrade]) -> Mandate:
    if not history:
        raise ValueError("a mandate needs the creator's history")
    leverage = np.array([t.leverage_x100 for t in history], dtype=float)
    sizes = np.array([t.size for t in history], dtype=float)
    holds = np.array([(t.closed - t.opened) / 3600 for t in history])
    days = max((max(t.closed for t in history) - min(t.opened for t in history)) / 86_400, 1.0)
    return Mandate(
        strategy=strategy,
        underlyings=tuple(sorted({_underlying(t.symbol) for t in history})),
        # Leverage is a promise: the highest the creator used, rounded up to a whole 0.25x, not quantile times margin.
        max_leverage_x100=math.ceil(leverage.max() / 25) * 25,
        max_size=math.floor(np.quantile(sizes, QUANTILE) * MARGIN),
        hold_hours=(float(holds.min()), float(holds.max())),
        trades_per_day=len(history) / days,
        trades=len(history),
    )


def compile_mandate(base: PrincipalRecord, mandate: Mandate) -> PrincipalRecord:
    """The Strategy principal with the mandate as its lane (the owner's loss cap and pace carry over)."""
    lane = Lane(
        allowed_underlyings=mandate.underlyings,
        allowed_kinds=(PERPETUAL,),
        allowed_order_types=base.lane.allowed_order_types,
        max_size=mandate.max_size,
        max_leverage_x100=mandate.max_leverage_x100,
        max_pace_1m=base.lane.max_pace_1m,
        max_net_delta_milli=base.lane.max_net_delta_milli,
        day_loss_cap_inr=base.lane.day_loss_cap_inr,
    )
    return base.model_copy(update={"lane": lane, "lane_version": base.lane_version + 1})


def mandate_diff(mandate: Mandate, order: dict[str, Any], leverage_x100: int) -> dict[str, dict[str, Any]]:
    """What the creator's order changes against the mandate, in the words a subscriber reads."""
    diff: dict[str, dict[str, Any]] = {}
    underlying = _underlying(str(order.get("product_symbol", "")))
    if underlying not in mandate.underlyings:
        diff["underlying"] = {"mandate": list(mandate.underlyings), "order": underlying}
    if leverage_x100 > mandate.max_leverage_x100:
        diff["leverage"] = {"mandate": f"{mandate.max_leverage_x100 / 100:g}x", "order": f"{leverage_x100 / 100:g}x"}
    if int(order.get("size") or 0) > mandate.max_size:
        diff["size"] = {"mandate": mandate.max_size, "order": int(order["size"])}
    return diff
