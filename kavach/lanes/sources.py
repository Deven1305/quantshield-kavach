"""Where each demo key's history comes from: modelled shadow weeks (seeded, so every run learns the same lane).

Keys without a week here (the agent, the Marketplace strategy) are quiet: they get their archetype template.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from kavach.lanes.records import OrderRecord
from kavach.sims.data.shadow_week import fleet_shadow_week, riya_shadow_week
from kavach.sims.principals import FLEET_ID, RIYA_ID


def _fleet_representative() -> list[OrderRecord]:
    """The fleet principal learns from one typical fleet bot; the herd radar uses all fifty."""
    return fleet_shadow_week()["fleet-01"]


SHADOW_WEEKS: dict[str, Callable[[], Sequence[OrderRecord]]] = {
    RIYA_ID: riya_shadow_week,
    FLEET_ID: _fleet_representative,
}
