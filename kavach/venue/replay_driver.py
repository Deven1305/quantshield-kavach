"""Running KAVACH on the replay: a replay clock, the market feed a live socket would give, and fill attribution.

With ``KAVACH_VENUE=replay`` the server runs its whole stack (gate, state, watch, ladder) on a ``ReplayClock`` that
starts on 10 October 2025 and runs ``REPLAY_SPEED`` times faster than the wall clock; ``drive`` advances the replay
venue and feeds KAVACH's state the marks, option greeks and implied volatility a live feed would send. The decision code
is the same as on testnet. Scenario 1 uses ``feed_state`` with its own deterministic clock.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Iterable
from decimal import Decimal

from kavach.delta.models import PERPETUAL
from kavach.sims.catalog import default_catalog
from kavach.sims.data.candles import load_candles
from kavach.state.cache import StateCache
from kavach.venue.replay import Fill, ReplayConfig, ReplayVenue
from kavach.venue.replay_market import ReplayMarket, utc

REPLAY_START = utc("2025-10-10T18:30")  # IST midnight: the replayed day starts at zero P&L


class ReplayClock:
    """Replayed time: ``start`` at creation, then ``speed`` times faster than the wall clock."""

    def __init__(
        self, start: float = REPLAY_START, speed: float = 60.0, *, monotonic: Callable[[], float] = time.monotonic
    ):
        self.start, self.speed = start, speed
        self._mono = monotonic
        self._t0 = monotonic()

    def __call__(self) -> float:
        return self.start + (self._mono() - self._t0) * self.speed


def feed_state(state: StateCache, market: ReplayMarket, symbols: Iterable[str], t: float) -> None:
    """What a live feed would send KAVACH: marks, and for options the delta and implied volatility."""
    for symbol in symbols:
        mark = market.mark(symbol, t)
        if mark is None:
            continue
        state.set_mark(symbol, Decimal(str(round(mark, 6))))
        product = market.products.get(symbol)
        delta = market.delta(symbol, t)
        if product is not None and product.contract_type != PERPETUAL and delta is not None:
            iv = Decimal(str(round(market.iv(t), 4)))
            state.set_option_greeks(symbol, delta=Decimal(str(round(delta, 6))), mark_iv=iv)
    state.mark_feed_alive()


def build_replay_venue(clock: Callable[[], float], *, config: ReplayConfig | None = None) -> ReplayVenue:
    """The crash day's market from the committed candles, with a day of history before ``REPLAY_START``."""
    frame = load_candles("MARK:BTCUSD")
    market = ReplayMarket.from_candles(frame, default_catalog(), start=REPLAY_START - 26 * 3600)
    return ReplayVenue(market, clock=clock, config=config, defer_fills=True)


def owner_fills(state: StateCache, *, default: str) -> Callable[[Fill], None]:
    """Book each fill for the key that sent the order (the gate records who owns each accepted order id)."""

    def apply(fill: Fill) -> None:
        owner = state.owner_of(str(fill.order_id)) or default
        state.apply_fill(
            owner, fill.symbol, fill.side, fill.size, Decimal(str(fill.price)), fee_usd=Decimal(str(fill.fee))
        )

    return apply


async def drive(venue: ReplayVenue, state: StateCache, *, every_seconds: float = 0.2) -> None:
    """Advance the replay and feed the state, every ``every_seconds`` of wall time, until cancelled."""
    symbols = list(venue.market.products)
    while True:
        t = venue.now()
        venue.advance(t)
        feed_state(state, venue.market, symbols, t)
        await asyncio.sleep(every_seconds)
