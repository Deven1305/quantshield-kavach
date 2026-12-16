"""Venues answer in Delta's shapes: the dry-run venue records everything; the testnet venue forwards unchanged."""

from decimal import Decimal

import httpx
import respx

from kavach.delta.models import CANCEL_EVERY_KIND
from kavach.delta.rest import DeltaRest
from kavach.sims.catalog import BTCUSD, default_catalog
from kavach.venue.delta_testnet import DeltaTestnetVenue
from kavach.venue.dryrun import DryRunVenue

TESTNET = "https://cdn-ind.testnet.deltaex.org"
HTTP = httpx.AsyncClient()


async def test_dry_run_order_lifecycle_and_recording():
    venue = DryRunVenue(default_catalog(), marks={"BTCUSD": Decimal("60000")})
    placed = await venue.forward(
        "POST", "/v2/orders", body={"product_symbol": "BTCUSD", "size": 1, "side": "buy", "limit_price": "40000"}
    )
    assert placed.ok and placed.result["state"] == "open"
    order_id = placed.result["id"]
    assert [o["id"] for o in (await venue.forward("GET", "/v2/orders")).result] == [order_id]
    cancelled = await venue.forward("DELETE", "/v2/orders", body={"id": order_id, "product_id": BTCUSD.id})
    assert cancelled.result["state"] == "cancelled"
    assert (await venue.forward("GET", "/v2/orders")).result == []
    assert [c.method for c in venue.calls] == ["POST", "GET", "DELETE", "GET"]
    assert len(venue.order_calls) == 1


async def test_dry_run_cancel_all_batch_tickers_and_unknown_routes():
    venue = DryRunVenue(default_catalog(), marks={"BTCUSD": Decimal("60000")})
    batch = await venue.forward(
        "POST", "/v2/orders/batch", body={"product_id": BTCUSD.id, "orders": [{"size": 1, "side": "buy"}] * 3}
    )
    assert len(batch.result) == 3
    assert (await venue.forward("DELETE", "/v2/orders/all", body={})).ok
    assert len((await venue.forward("GET", "/v2/orders")).result) == 3  # no flag set: Delta cancels nothing
    assert (await venue.forward("DELETE", "/v2/orders/all", body=CANCEL_EVERY_KIND)).ok
    assert (await venue.forward("GET", "/v2/orders")).result == []
    assert (await venue.forward("GET", "/v2/tickers/BTCUSD")).result["mark_price"] == "60000"
    assert (await venue.forward("GET", "/v2/nowhere")).status_code == 404
    assert (await venue.forward("POST", "/v2/orders", body={"product_symbol": "NOPE"})).status_code == 400


@respx.mock
async def test_testnet_venue_forwards_delta_replies_unchanged():
    denied = {"success": False, "error": {"code": "insufficient_margin"}}
    respx.post(f"{TESTNET}/v2/orders").mock(return_value=httpx.Response(400, json=denied))
    venue = DeltaTestnetVenue(DeltaRest(TESTNET, "key", "secret", client=HTTP))
    reply = await venue.forward("POST", "/v2/orders", body={"product_symbol": "BTCUSD", "size": 1})
    assert (reply.status_code, reply.payload) == (400, denied)


@respx.mock
async def test_testnet_venue_turns_a_timeout_into_a_504_without_retrying():
    route = respx.post(f"{TESTNET}/v2/orders").mock(side_effect=httpx.ReadTimeout("slow"))
    venue = DeltaTestnetVenue(DeltaRest(TESTNET, "key", "secret", client=HTTP))
    reply = await venue.forward("POST", "/v2/orders", body={"product_symbol": "BTCUSD", "size": 1})
    assert reply.status_code == 504
    assert route.call_count == 1
