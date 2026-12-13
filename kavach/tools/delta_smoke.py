"""Testnet smoke run for the Delta client: one tiny post-only order, read back over REST and WebSocket, then cancelled.

Run it from a whitelisted Indian IP once ``.env`` holds a testnet Trading key:

    uv run python -m kavach.tools.delta_smoke

It places ONE post-only buy for 1 contract of BTCUSD at 30% below the mark price on Delta India testnet (it cannot
fill), reads it back from GET /v2/orders and from the private ``orders`` channel, cancels it, and prints each latency.
Configuration refuses to load unless every signing URL is a Delta India testnet host.
"""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from kavach.config import get_settings
from kavach.delta.models import Product, Ticker, round_to_tick
from kavach.delta.rest import DeltaRest
from kavach.delta.ws import DeltaWS

SMOKE_SYMBOL = "BTCUSD"
DISTANCE_BELOW_MARK = Decimal("0.70")  # 30% below mark: a post-only buy this far away cannot fill
WS_WAIT_SECONDS = 10.0


def smoke_order(product: Product, mark_price: Decimal, client_order_id: str) -> dict[str, Any]:
    """The only order this script ever sends: 1 contract, post-only, far below the market."""
    if mark_price <= 0:
        raise ValueError("mark price must be positive")
    return {
        "product_id": product.id,
        "product_symbol": product.symbol,
        "size": 1,
        "side": "buy",
        "order_type": "limit_order",
        "limit_price": round_to_tick(product, mark_price * DISTANCE_BELOW_MARK, side="buy"),
        "time_in_force": "gtc",
        "post_only": True,
        "client_order_id": client_order_id,
    }


def _ms(start: float) -> str:
    return f"{(time.perf_counter() - start) * 1000:.0f} ms"


async def _wait_for_order_event(ws: DeltaWS, client_order_id: str) -> dict[str, Any] | None:
    async for message in ws.messages():
        if message.get("type") == "orders" and message.get("client_order_id") == client_order_id:
            return message
    return None


async def run() -> int:
    settings = get_settings()
    if settings.delta_api_key is None or settings.delta_api_secret is None:
        print("DELTA_API_KEY and DELTA_API_SECRET are missing in .env; fill them in by hand first.")
        return 1
    key = settings.delta_api_key.get_secret_value()
    secret = settings.delta_api_secret.get_secret_value()
    print(f"local clock (UTC): {datetime.now(UTC).isoformat(timespec='seconds')}  (signatures expire after 5 s)")

    ws = DeltaWS(settings.delta_ws_url, api_key=key, api_secret=secret)
    ws.subscribe("orders", [SMOKE_SYMBOL])
    async with DeltaRest(settings.delta_base_url, key, secret) as rest:
        start = time.perf_counter()
        products = [Product.from_api(p) for p in await rest.get_products(contract_types=["perpetual_futures"])]
        print(f"products loaded: {len(products)} perpetuals in {_ms(start)}")
        product = next(p for p in products if p.symbol == SMOKE_SYMBOL)
        ticker = Ticker.from_api(rest.result(await rest.get_ticker(SMOKE_SYMBOL)))
        if ticker.mark_price is None:
            print("no mark price for BTCUSD; aborting without placing anything")
            return 1

        client_order_id = f"kv-smoke-{int(time.time())}"
        order = smoke_order(product, ticker.mark_price, client_order_id)
        listener = asyncio.create_task(asyncio.wait_for(_wait_for_order_event(ws, client_order_id), WS_WAIT_SECONDS))
        await asyncio.sleep(1.0)  # let the private socket authenticate and subscribe first

        start = time.perf_counter()
        try:
            placed = rest.result(await rest.place_order(order))
        except Exception:
            # The order may have reached Delta even though the call failed: find it by client_order_id and cancel it.
            ws.close()
            listener.cancel()
            stray = await rest.get_order_by_client_id(client_order_id)
            if stray is not None:
                await rest.cancel_order(product_id=product.id, order_id=int(stray["id"]))
                print(f"placement failed but order {stray['id']} existed; it was cancelled")
            raise
        order_id = int(placed["id"])
        latency = _ms(start)
        print(
            f"placed order {order_id}: post-only buy 1 @ {order['limit_price']} (mark {ticker.mark_price}) in {latency}"
        )
        try:
            start = time.perf_counter()
            open_orders = rest.result(await rest.get_open_orders(product_ids=[product.id])) or []
            found = any(int(o["id"]) == order_id for o in open_orders)
            print(f"read back over REST: {'found' if found else 'NOT found'} in {_ms(start)}")
            try:
                event = await listener or {}
                print(f"orders channel event: {event.get('action', 'none')} (state {event.get('state', '-')})")
            except TimeoutError:
                print(f"orders channel event: not seen within {WS_WAIT_SECONDS:.0f} s")
        finally:
            ws.close()
            start = time.perf_counter()
            await rest.cancel_order(product_id=product.id, order_id=order_id)
            print(f"cancelled order {order_id} in {_ms(start)}")
    return 0


def main() -> int:
    return asyncio.run(run())


if __name__ == "__main__":
    raise SystemExit(main())
