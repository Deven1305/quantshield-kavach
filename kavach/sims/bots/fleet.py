"""A fleet of 50 synthetic, normal keys for the herd radar in scenario 1: ten short-volatility option sellers
(books like Riya's, smaller and with other strikes), twenty grid traders and twenty trend followers on the perpetual.
Each holds a seeded book in KAVACH's state from the start of the replay; its telemetry then moves with the market, and
the radar compares its pattern with a key that trips. None of them misbehaves: whatever happens to them is the market.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from decimal import Decimal

from kavach.gateway.entities import PrincipalRecord
from kavach.lanes.templates import TEMPLATES
from kavach.state.cache import StateCache

SELLER_STRIKES = ((108_000, 124_000), (110_000, 126_000), (112_000, 128_000), (106_000, 122_000))


@dataclass(frozen=True)
class FleetKey:
    record: PrincipalRecord
    book: tuple[tuple[str, int], ...]  # (symbol, signed contracts)


def build_fleet(seed: int = 11) -> list[FleetKey]:
    rng = random.Random(seed)  # noqa: S311 - a seeded simulation, not security
    fleet = []
    for i in range(1, 51):
        if i <= 10:
            archetype = "options_seller"
            put, call = SELLER_STRIKES[i % len(SELLER_STRIKES)]
            size = rng.choice((20, 30, 50))
            book = ((f"P-BTC-{put}-171025", -size), (f"C-BTC-{call}-171025", -size))
        elif i <= 30:
            archetype = "perp_grid"
            book = (("BTCUSD", rng.choice((-1, 1)) * rng.choice((10, 20, 30))),)
        else:
            archetype = "trend_follower"
            book = (("BTCUSD", rng.choice((20, 40, 60))),)
        record = PrincipalRecord(id=f"fleet-{i:02d}", lane=TEMPLATES[archetype], archetype=archetype, label="fleet")
        fleet.append(FleetKey(record, book))
    return fleet


def seed_fleet(state: StateCache, fleet: list[FleetKey], marks: dict[str, float]) -> None:
    """Each fleet key's book, entered at the current marks (so its day P&L starts at zero)."""
    for key in fleet:
        for symbol, size in key.book:
            mark = marks.get(symbol)
            if mark is not None:
                state.set_position(key.record.id, symbol, size, Decimal(str(round(mark, 6))))
