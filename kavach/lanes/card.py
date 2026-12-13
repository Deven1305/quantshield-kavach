"""The owner's lane card: the lane in plain words, the evidence behind it, and what changed since the approved lane.

Every number on the card comes from the stored lane or its evidence, never from free text, so what the owner approves
is exactly what the gate will enforce.
"""

from __future__ import annotations

from typing import Any

from kavach.delta.models import CALL, PERPETUAL, PUT
from kavach.gateway.entities import Lane
from kavach.lanes.store import LaneVersion, lane_diff

LOT = 100


def _hours(hours: tuple[int, ...]) -> str:
    if not hours:
        return "any hour"
    spans, start, previous = [], hours[0], hours[0]
    for hour in (*hours[1:], None):
        if hour is not None and hour == previous + 1:
            previous = hour
            continue
        spans.append(f"{start:02d}:00-{(previous + 1) % 24:02d}:00")
        if hour is not None:
            start = previous = hour
    return ", ".join(spans)


def _products(lane: Lane, evidence: dict[str, Any]) -> str:
    parts = []
    options = {CALL, PUT} & set(lane.allowed_kinds)
    if options:
        tenor = evidence.get("median_days_to_expiry")
        word = "weekly " if tenor is not None and tenor < 8 else ""
        parts.append(f"{word}options" if options == {CALL, PUT} else f"{word}{'calls' if CALL in options else 'puts'}")
    if PERPETUAL in lane.allowed_kinds:
        parts.append("perpetuals only to hedge" if lane.perp_hedge_only else "perpetuals")
    return "; ".join(parts) or "none"


def _size(max_size: int) -> str:
    if max_size and max_size % LOT == 0:
        lots = max_size // LOT
        return f"at most {lots} lot{'s' if lots != 1 else ''} ({max_size} contracts) per order"
    return f"at most {max_size} contracts per order"


def lane_card(version: LaneVersion, *, approved: LaneVersion | None = None) -> dict[str, Any]:
    lane = version.lane
    items = [
        {"label": "Underlyings", "value": ", ".join(lane.allowed_underlyings)},
        {"label": "Products", "value": _products(lane, version.evidence)},
        {"label": "Size", "value": _size(lane.max_size)},
        {"label": "Net delta", "value": f"at most {lane.max_net_delta_milli / 1000:.2f} BTC"},
        {"label": "Pace", "value": f"at most {lane.max_pace_1m} orders a minute"},
        {"label": "Leverage", "value": f"at most {lane.max_leverage_x100 / 100:g}x"},
        {"label": "Order types", "value": ", ".join(t.replace("_order", "") for t in lane.allowed_order_types)},
        {"label": "Active hours (IST)", "value": _hours(lane.active_hours_ist)},
        {"label": "Day-loss cap", "value": f"Rs {lane.day_loss_cap_inr:,} (set by the owner)"},
    ]
    card: dict[str, Any] = {
        "key": version.key,
        "version": version.version,
        "status": version.status,
        "source": version.source,
        "items": items,
        "evidence": version.evidence,
        "lane": lane.model_dump(mode="json"),
    }
    if approved is not None and approved.version != version.version:
        card["approved_version"] = approved.version
        card["changes"] = {
            name: {"from": old, "to": new} for name, (old, new) in lane_diff(approved.lane, lane).items()
        }
    return card
