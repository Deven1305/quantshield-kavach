"""Measure the latencies the dashboard's KPI row shows, over many orders, for the table in docs/PROGRESS.md.

    uv run python -m kavach.tools.latency                  # local: Cedar and the proxy; nothing leaves the machine
    uv run python -m kavach.tools.latency --testnet 1000   # also the upstream time to Delta India testnet (needs .env)

The local run decides 100,000 orders in Cedar alone, then sends orders through the whole gateway in this process (the
dry-run venue): that is KAVACH's own overhead per decision. The testnet run places post-only buys of one BTCUSD contract
30% below the mark (they cannot fill) through the gateway as the fleet key, at its lane's pace, and cancels each one;
signing refuses every host but Delta India testnet. Run it on mains power: on battery a laptop is several times slower.
"""

from __future__ import annotations

import argparse
import asyncio
import gc
import platform
import statistics
import tempfile
import time
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
from pydantic import SecretStr

from kavach.config import Settings, get_settings
from kavach.delta.models import Product, round_to_tick
from kavach.gateway.decision import DecisionEngine, OrderContext
from kavach.gateway.entities import EntityStore
from kavach.server import create_server_app
from kavach.sims.catalog import default_catalog
from kavach.sims.principals import DEMO_PRINCIPALS, FLEET_ID, RIYA_ID

PUT = "P-BTC-112000-171025"
IN_LANE = {"size": 100, "side": "sell", "order_type": "limit_order", "leverage_x100": 500, "pace_1m": 3}
FAR_BELOW_MARK = Decimal("0.70")  # a post-only buy 30% below the mark cannot fill
LOCAL_TOKEN = "latency-fleet"  # noqa: S105 - a token for the in-process dry run only


def percentiles(values: list[float]) -> tuple[float, float]:
    ordered = sorted(values)
    return statistics.median(ordered), ordered[min(len(ordered) - 1, int(len(ordered) * 0.99))]


def cedar_us(n: int) -> list[float]:
    """Cedar alone, as the benchmark test does it: pre-parsed policies, a warm-up, no garbage collector pauses."""
    engine = DecisionEngine()
    snapshot = EntityStore(list(DEMO_PRINCIPALS), default_catalog()).snapshot()
    contexts = [OrderContext(**{**IN_LANE, "size": i % 250, "pace_1m": i % 25}) for i in range(n)]
    for ctx in contexts[:500]:
        engine.decide(snapshot, RIYA_ID, "PlaceOrder", PUT, ctx)
    gc.disable()
    try:
        return [float(engine.decide(snapshot, RIYA_ID, "PlaceOrder", PUT, ctx).cedar_us) for ctx in contexts]
    finally:
        gc.enable()


async def through_gateway(settings: Settings, token: str, orders: int, pace: bool) -> dict[str, Any]:
    """Send ``orders`` far-from-market post-only buys through the composed server and cancel each allowed one."""
    with tempfile.TemporaryDirectory() as folder:
        app = create_server_app(settings, db=Path(folder) / "latency.duckdb")
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            headers = {"kavach-key": token}
            async with httpx.AsyncClient(
                transport=transport, base_url="http://kavach", headers=headers, timeout=30
            ) as client:
                products = [Product.from_api(p) for p in (await client.get("/v2/products")).json()["result"]]
                btc = next(p for p in products if p.symbol == "BTCUSD")
                mark = Decimal((await client.get("/v2/tickers/BTCUSD")).json()["result"]["mark_price"])
                lane_pace = app.state.gateway.store.principal(FLEET_ID).lane.max_pace_1m
                gap = 60.0 / max(1, lane_pace // 2) if pace else 0.0  # orders and cancels both count
                order = {
                    "product_symbol": btc.symbol, "size": 1, "side": "buy", "order_type": "limit_order",
                    "limit_price": str(round_to_tick(btc, mark * FAR_BELOW_MARK, side="buy")), "post_only": True,
                    "time_in_force": "gtc",
                }  # fmt: skip
                allowed = 0
                for i in range(orders):
                    reply = await client.post(
                        "/v2/orders", json={**order, "client_order_id": f"lat-{int(time.time())}-{i}"}
                    )
                    result = reply.json().get("result") if reply.status_code == 200 else None
                    if isinstance(result, dict) and "id" in result:
                        allowed += 1
                        await client.request("DELETE", "/v2/orders", json={"id": result["id"], "product_id": btc.id})
                    if gap:
                        await asyncio.sleep(gap)
            summary = app.state.gateway.metrics.summary()  # the windows the dashboard reads (last 10,000 each)
            return {**summary, "allowed": allowed, "venue": app.state.gateway.venue.name}


def row(label: str, n: int, p50: float | None, p99: float | None, scale: float) -> str:
    if p50 is None or p99 is None:
        return f"| {label} | 0 | - | - |"
    return f"| {label} | {n:,} | {p50 * scale:.3f} ms | {p99 * scale:.3f} ms |"


def window_row(label: str, window: dict[str, Any], scale: float) -> str:
    return row(label, window["n"], window["p50"], window["p99"], scale)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Measure Cedar, KAVACH overhead and (optionally) testnet upstream latency"
    )
    parser.add_argument("--cedar", type=int, default=100_000, help="Cedar evaluations (default 100,000)")
    parser.add_argument("--orders", type=int, default=3_000, help="orders through the local gateway (default 3,000)")
    parser.add_argument("--testnet", type=int, default=0, help="also place this many tiny testnet orders (needs .env)")
    args = parser.parse_args(argv)

    lines = ["| Measure | Samples | p50 | p99 |", "|---|---|---|---|"]
    cedar = cedar_us(args.cedar)
    lines.append(row("Cedar check alone (local)", len(cedar), *percentiles(cedar), 1 / 1000))
    local = Settings(
        _env_file=None,
        kavach_admin_token=SecretStr("latency"),
        kavach_client_keys=SecretStr(f"{FLEET_ID}:{LOCAL_TOKEN}"),
        kavach_venue="dryrun",
        forecaster="ewma",
    )
    measured = asyncio.run(through_gateway(local, LOCAL_TOKEN, args.orders, pace=False))
    lines.append(
        window_row("KAVACH overhead per decision (local gateway, dry run)", measured["kavach_overhead_us"], 1 / 1000)
    )
    lines.append(window_row("Cedar check inside the gateway (local)", measured["cedar_us"], 1 / 1000))
    if args.testnet:
        settings = get_settings()
        token = settings.client_tokens()[FLEET_ID].get_secret_value()
        live = asyncio.run(through_gateway(settings, token, args.testnet, pace=True))
        if live["venue"] != "testnet":
            raise SystemExit("the testnet run needs DELTA_API_KEY and DELTA_API_SECRET in .env")
        label = f"Upstream to Delta testnet ({live['allowed']} orders, cancels included)"
        lines.append(window_row(label, live["upstream_ms"], 1.0))
        lines.append(window_row("KAVACH overhead per decision (testnet run)", live["kavach_overhead_us"], 1 / 1000))
    print("\n".join(lines))
    machine = platform.processor() or platform.machine()
    print(f"\n{machine}, Python {platform.python_version()}, {time.strftime('%d %b %Y %H:%M')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
