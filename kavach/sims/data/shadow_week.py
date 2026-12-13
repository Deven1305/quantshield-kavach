"""Seeded, realistic order logs for lane learning: Riya's shadow week, a 50-key normal fleet, and a creator's history.

Everything here is modelled (labelled so on the dashboard) and fully deterministic for a given seed, so the learned lane
card is the same on every laptop. Riya's bot sells BTC weekly strangles in 1 to 2 lot clips (1 lot = 100 contracts),
re-quotes its legs in short bursts, and hedges its net delta with BTCUSD perps that only ever shrink the delta.
"""

from __future__ import annotations

import random
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from kavach.delta.models import CALL, PERPETUAL, PUT
from kavach.lanes.records import OrderRecord

LOT = 100  # contracts per lot for the demo instruments (0.1 BTC on 0.001 BTC contracts)
DAY = 86_400.0
SHADOW_START = datetime(2025, 10, 3, 0, 0, tzinfo=UTC).timestamp() - 5.5 * 3600  # 3 Oct 2025 00:00 IST
CREATOR_START = SHADOW_START - 83 * DAY  # 90 days ending with the shadow week


def _expiry_after(ts: float) -> float:
    """The next Friday 12:00 UTC weekly expiry strictly after ``ts`` (Delta's weekly BTC options)."""
    moment = datetime.fromtimestamp(ts, UTC)
    days_ahead = (4 - moment.weekday()) % 7
    expiry = (moment + timedelta(days=days_ahead)).replace(hour=12, minute=0, second=0, microsecond=0)
    if expiry.timestamp() <= ts:
        expiry += timedelta(days=7)
    return expiry.timestamp()


def _option_symbol(kind: str, strike: int, expiry: float) -> str:
    prefix = "C" if kind == CALL else "P"
    return f"{prefix}-BTC-{strike}-{datetime.fromtimestamp(expiry, UTC):%d%m%y}"


@dataclass
class _Book:
    key: str
    delta: int = 0  # milli-BTC
    records: list[OrderRecord] = field(default_factory=list)

    def add(self, record: OrderRecord) -> None:
        self.records.append(record)


def _emit(book: _Book, ts: float, **fields) -> OrderRecord:
    change = fields.pop("change", 0)
    record = OrderRecord(
        ts=ts,
        key=book.key,
        delta_before_milli=book.delta,
        delta_after_milli=book.delta + change,
        **fields,
    )
    book.delta += change
    book.add(record)
    return record


def riya_shadow_week(seed: int = 7, key: str = "riya-7f2a", start: float = SHADOW_START) -> list[OrderRecord]:
    """About 1,400 orders: strangle legs, re-quote bursts with cancels, and delta hedges that never overshoot."""
    rng = random.Random(seed)  # noqa: S311 - a seeded simulation, not security
    book = _Book(key)
    spot = 121_000.0
    for day in range(7):
        day_start = start + day * DAY
        # Two re-quote windows a day (around 09:15 and 21:15 IST): matched put/call pairs, 17 legs in about a minute.
        for burst_hour in (9.25, 21.25):
            t0 = day_start + burst_hour * 3600 + rng.uniform(0, 600)
            _hedge(book, rng, t0 - 120.0, trigger=100)  # re-quotes start close to delta-neutral
            expiry = _expiry_after(t0 + 2 * DAY)
            pair_size = LOT
            for i in range(17):
                # 16 legs in 52.5 s, then the last one just after the first has left the 60 s window: pace peaks at 16
                ts = t0 + i * 3.5 if i < 16 else t0 + 61.0
                kind = PUT if i % 2 == 0 else CALL
                if kind == PUT:
                    pair_size = LOT * rng.choice((1, 1, 2))  # both legs of a pair share a size, so pairs net out
                strike = int(round(spot * (0.92 if kind == PUT else 1.08), -3))
                leg_delta = (25 if kind == PUT else -25) * pair_size // LOT  # a short put adds delta, a call removes it
                record = _emit(
                    book,
                    ts,
                    event="place",
                    symbol=_option_symbol(kind, strike, expiry),
                    kind=kind,
                    underlying="BTC",
                    side="sell",
                    size=pair_size,
                    order_type="limit_order",
                    leverage_x100=100,
                    reduce_only=False,
                    change=leg_delta,
                    days_to_expiry=(expiry - ts) / DAY,
                )
                if rng.random() < 0.35:  # re-quoted: the resting leg is cancelled a few seconds later
                    _emit(book, ts + 2.0, **{**_fields(record), "event": "cancel", "change": -leg_delta})
            _hedge(book, rng, t0 + 125.0)  # after the burst, outside its 60 s window
        # Through the day: the market drifts the delta (gamma) and the bot adjusts single legs; it hedges at once.
        ts = day_start
        while ts < day_start + DAY:
            ts += 300 + rng.uniform(-30, 30)
            spot *= 1 + rng.gauss(0, 0.0015)
            book.delta += max(-40, min(40, int(rng.gauss(0, 22))))  # bounded gamma move between checks
            if not _hedge(book, rng, ts) and rng.random() < 0.55:
                expiry = _expiry_after(ts + 2 * DAY)
                kind = rng.choice((PUT, CALL))
                strike = int(round(spot * (0.92 if kind == PUT else 1.08), -3))
                closing = rng.random() < 0.4
                side = "buy" if closing else "sell"
                size = LOT * rng.choice((1, 1, 2))
                sign = (1 if kind == PUT else -1) * (-1 if closing else 1)
                _emit(
                    book,
                    ts,
                    event="place",
                    symbol=_option_symbol(kind, strike, expiry),
                    kind=kind,
                    underlying="BTC",
                    side=side,
                    size=size,
                    order_type="limit_order",
                    leverage_x100=100,
                    reduce_only=closing,
                    change=sign * 25 * size // LOT,
                    days_to_expiry=(expiry - ts) / DAY,
                )
                _hedge(book, rng, ts + 1.0)
    return sorted(book.records, key=lambda r: r.ts)


HEDGE_TRIGGER_MILLI = 230  # with the default seed the learned net-delta limit is the deck's 0.30 BTC


def _hedge(book: _Book, rng: random.Random, ts: float, trigger: int | None = None) -> bool:
    """Bring the net delta back towards zero with BTCUSD perps that only shrink it (never overshoot)."""
    if abs(book.delta) <= (HEDGE_TRIGGER_MILLI if trigger is None else trigger):
        return False
    target = rng.randint(30, 70) * (1 if book.delta > 0 else -1)
    size = min(2 * LOT, abs(book.delta - target))
    side = "sell" if book.delta > 0 else "buy"
    _emit(
        book,
        ts,
        event="place",
        symbol="BTCUSD",
        kind=PERPETUAL,
        underlying="BTC",
        side=side,
        size=size,
        order_type="market_order",
        leverage_x100=500,
        reduce_only=False,
        change=-size if side == "sell" else size,
    )
    return True


def _fields(record: OrderRecord) -> dict:
    return {
        "event": record.event,
        "symbol": record.symbol,
        "kind": record.kind,
        "underlying": record.underlying,
        "side": record.side,
        "size": record.size,
        "order_type": record.order_type,
        "leverage_x100": record.leverage_x100,
        "reduce_only": record.reduce_only,
        "days_to_expiry": record.days_to_expiry,
    }


ARCHETYPE_COUNTS = (("options_seller", 8), ("perp_grid", 16), ("trend_follower", 14), ("market_maker_lite", 12))


def fleet_keys() -> Iterator[tuple[str, str]]:
    """(key, archetype) for the 50 normal keys, then three quiet keys with too few orders to learn from."""
    index = 0
    for archetype, count in ARCHETYPE_COUNTS:
        for _ in range(count):
            index += 1
            yield f"fleet-{index:02d}", archetype
    for quiet in range(3):
        yield f"quiet-{quiet + 1}", ("trend_follower", "perp_grid", "agent_default")[quiet]


def fleet_shadow_week(seed: int = 11, start: float = SHADOW_START) -> dict[str, list[OrderRecord]]:
    """Seven days of normal behaviour for every fleet key, by archetype."""
    logs: dict[str, list[OrderRecord]] = {}
    for key, archetype in fleet_keys():
        rng = random.Random(f"{seed}:{key}")  # noqa: S311 - a seeded simulation, not security
        book = _Book(key)
        quiet = key.startswith("quiet")
        count = (
            rng.randint(8, 25)
            if quiet
            else {"options_seller": 600, "perp_grid": 900, "trend_follower": 120, "market_maker_lite": 1500}.get(
                archetype, 300
            )
        )
        symbol, underlying = (
            ("ETHUSD", "ETH") if rng.random() < 0.3 and archetype != "options_seller" else ("BTCUSD", "BTC")
        )
        leverage = {"options_seller": 300, "perp_grid": 800, "trend_follower": 400, "market_maker_lite": 200}.get(
            archetype, 300
        )
        active_hours = range(24) if archetype in ("market_maker_lite", "perp_grid") else range(9, 23)
        for _ in range(count):
            day = rng.randrange(7)
            hour = rng.choice(list(active_hours))
            ts = start + day * DAY + hour * 3600 + rng.uniform(0, 3600)
            side = rng.choice(("buy", "sell"))
            size = {
                "perp_grid": rng.choice((50, 100, 150)),
                "market_maker_lite": rng.choice((10, 20, 30)),
                "trend_follower": rng.choice((100, 200, 300)),
            }.get(archetype, rng.choice((100, 200)))
            change = size if side == "buy" else -size
            if abs(book.delta + change) > {"market_maker_lite": 150, "perp_grid": 400}.get(archetype, 800):
                side, change = ("sell", -size) if change > 0 else ("buy", size)
            _emit(
                book,
                ts,
                event="place",
                symbol=symbol,
                kind=PERPETUAL,
                underlying=underlying,
                side=side,
                size=size,
                order_type="limit_order"
                if archetype != "trend_follower"
                else rng.choice(("limit_order", "market_order")),
                leverage_x100=leverage,
                reduce_only=False,
                change=change,
            )
        logs[key] = sorted(book.records, key=lambda r: r.ts)
    return logs


@dataclass(frozen=True)
class CreatorTrade:
    """One round trip of the Marketplace creator: open, hold 2 to 8 hours, close."""

    opened: float
    closed: float
    symbol: str
    side: str
    size: int
    leverage_x100: int
    entry: float
    exit: float


def creator_history(seed: int = 3, start: float = CREATOR_START, days: int = 90) -> list[CreatorTrade]:
    """'BTC 3x Trend': BTCUSD only, 2x to 3x, holds of 2 to 8 hours, a few trades a day."""
    rng = random.Random(seed)  # noqa: S311 - a seeded simulation, not security
    trades = []
    price = 108_000.0
    ts = start
    end = start + days * DAY
    while ts < end:
        ts += rng.uniform(4, 10) * 3600
        hold = rng.uniform(2, 8) * 3600
        side = rng.choice(("buy", "sell"))
        move = rng.gauss(0.002 if side == "buy" else -0.002, 0.012)
        exit_price = price * (1 + move)
        trades.append(
            CreatorTrade(
                opened=ts,
                closed=ts + hold,
                symbol="BTCUSD",
                side=side,
                size=rng.choice((200, 300, 400, 500)),
                leverage_x100=rng.choice((200, 250, 300)),
                entry=round(price, 1),
                exit=round(exit_price, 1),
            )
        )
        price = exit_price
        ts += hold
    return trades
