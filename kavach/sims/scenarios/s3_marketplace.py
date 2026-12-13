"""Scenario 3: a Marketplace strategy leaves its mandate, and KAVACH pauses the copies before they follow it.

    uv run python -m kavach.sims.scenarios.s3_marketplace

"BTC 3x Trend" (learned from its creator's 90-day history: BTC only, at most 3x) has three subscribers. Its creator
loses two round trips, opens a third losing BTC trade, then a 20x short on PEPE, a small-cap perpetual. KAVACH checks
every creator order with the strategy as principal: the PEPE order breaks the mandate and new copies pause at once, with
the diff, while the open BTC copies stay. One subscriber exits (its copies close with reduce_only orders), one follows
the new style (with its 2FA), one stays paused and keeps its open copy; later orders reach only the one that chose to
follow. Prices are illustrative.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import pyotp

from kavach.gateway.approvals import ApprovalBook
from kavach.gateway.bus import EventBus
from kavach.gateway.decision import DecisionEngine
from kavach.gateway.decision_log import DecisionLog
from kavach.gateway.entities import EntityStore
from kavach.gateway.metrics import GatewayMetrics
from kavach.gateway.service import GatewayService
from kavach.marketplace.copy_engine import CopyEngine, Subscriber
from kavach.marketplace.mandate import compile_mandate, learn_mandate
from kavach.sims.catalog import default_catalog
from kavach.sims.data.shadow_week import creator_history
from kavach.sims.principals import BTC_3X_TREND, STRATEGY_ID
from kavach.state.cache import StateCache
from kavach.venue.dryrun import DryRunVenue
from kavach.venue.replay_market import utc

START = utc("2025-10-20T09:00")
MARKS = {"BTCUSD": Decimal("110000"), "PEPEUSD": Decimal("0.00001")}
# (minutes after the start, order, leverage x100): two losing round trips, a third losing trade still open, then the
# breach (a 20x short on PEPE), one more PEPE order, and the creator closing the BTC trade.
CREATOR_ORDERS: list[tuple[int, dict[str, Any], int]] = [
    (0, {"product_symbol": "BTCUSD", "side": "buy", "size": 400, "order_type": "market_order"}, 300),
    (
        180,
        {"product_symbol": "BTCUSD", "side": "sell", "size": 400, "order_type": "market_order", "reduce_only": True},
        300,
    ),
    (240, {"product_symbol": "BTCUSD", "side": "sell", "size": 300, "order_type": "market_order"}, 250),
    (
        420,
        {"product_symbol": "BTCUSD", "side": "buy", "size": 300, "order_type": "market_order", "reduce_only": True},
        250,
    ),
    (480, {"product_symbol": "BTCUSD", "side": "buy", "size": 500, "order_type": "market_order"}, 300),
    (600, {"product_symbol": "PEPEUSD", "side": "sell", "size": 400, "order_type": "market_order"}, 2000),
    (610, {"product_symbol": "PEPEUSD", "side": "sell", "size": 200, "order_type": "market_order"}, 2000),
    (
        720,
        {"product_symbol": "BTCUSD", "side": "sell", "size": 500, "order_type": "market_order", "reduce_only": True},
        300,
    ),
]


class SimClock:
    def __init__(self, now: float) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


@dataclass
class S3Result:
    mandate: dict[str, Any]
    breach: dict[str, Any] | None
    log: list[dict[str, Any]] = field(default_factory=list)
    subscribers: dict[str, dict[str, Any]] = field(default_factory=dict)


async def run_s3(*, publish_bus: EventBus | None = None, metrics: GatewayMetrics | None = None) -> S3Result:
    """``publish_bus`` and ``metrics`` are the server's when the dashboard runs it, so the copy engine's checks are
    counted with every other decision KAVACH made."""
    clock = SimClock(START)
    products = default_catalog()
    mandate = learn_mandate(STRATEGY_ID, creator_history())
    store = EntityStore([compile_mandate(BTC_3X_TREND, mandate)], products)
    secret = pyotp.random_base32()  # the subscribers' 2FA in this simulation
    gateway = GatewayService(
        store=store, engine=DecisionEngine(), state=StateCache(clock=clock, product_lookup=store.product),
        venue=DryRunVenue(products, marks=MARKS), bus=publish_bus or EventBus(clock=clock), decision_log=DecisionLog(),
        metrics=metrics or GatewayMetrics(), approvals=ApprovalBook(), tokens={}, totp_secret=secret, clock=clock,
    )  # fmt: skip
    subscribers = [
        Subscriber("subscriber-1", 1_000),
        Subscriber("subscriber-2", 2_500),
        Subscriber("subscriber-3", 5_000),
    ]
    engine = CopyEngine(gateway, STRATEGY_ID, mandate, subscribers, creator_capital_usd=20_000, clock=clock)
    breach = None
    for minutes, order, leverage in CREATOR_ORDERS:
        clock.now = START + minutes * 60
        outcome = await engine.on_creator_order(order, leverage_x100=leverage)
        if outcome["decision"] == "paused" and breach is None:
            breach = outcome
            clock.now += 30  # the subscribers answer the alert
            engine.choose("subscriber-1", "exit")
            engine.choose("subscriber-2", "follow", code=pyotp.TOTP(secret).now())
    return S3Result(
        mandate=mandate.card(),
        breach=breach,
        log=[row.as_dict() for row in engine.log],
        subscribers={s.id: {"status": s.status, "positions": dict(s.positions)} for s in subscribers},
    )


def report(result: S3Result) -> list[str]:
    lines = ["Scenario 3: a Marketplace strategy leaves its mandate (prices illustrative)", ""]
    lines.append("mandate: " + ", ".join(f"{k} {v}" for k, v in result.mandate.items()))
    if result.breach:
        diff = "; ".join(f"{k}: {v['mandate']} -> {v['order']}" for k, v in result.breach["diff"].items())
        lines.append(f"breach: {', '.join(result.breach['reasons'])} ({diff})")
        lines.append(f"copies paused in {result.breach['pause_ms']} ms for {', '.join(result.breach['paused'])}")
    lines.append("")
    for row in result.log:
        order = row["mirrored_order"] or row["creator_order"]
        what = f"{order.get('side', '')} {order.get('size', '')} {order.get('product_symbol', '')}".strip()
        lines.append(f"{row['subscriber']:<14} {row['decision']:<34} {what}")
    lines.append("")
    for sub, info in result.subscribers.items():
        held = {symbol: n for symbol, n in info["positions"].items() if n}
        lines.append(f"{sub}: {info['status']}, open copies {held or 'none'}")
    return lines


def main() -> int:
    print("\n".join(report(asyncio.run(run_s3()))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
