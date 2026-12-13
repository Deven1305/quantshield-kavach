"""HTTP routes: Delta-compatible shapes for bots, KAVACH routes for the dashboard, admin protection."""

import asyncio
import json

import httpx
import pyotp
import pytest

from kavach.gateway.app import create_app, sse_lines
from kavach.gateway.approvals import ApprovalBook
from kavach.gateway.bus import EventBus
from kavach.gateway.decision import DecisionEngine
from kavach.gateway.decision_log import DecisionLog
from kavach.gateway.entities import EntityStore
from kavach.gateway.metrics import GatewayMetrics
from kavach.gateway.service import GatewayService
from kavach.sims.catalog import default_catalog
from kavach.sims.principals import DEMO_PRINCIPALS, RIYA_ID
from kavach.state.cache import StateCache
from kavach.venue.dryrun import DryRunVenue

PUT = "P-BTC-112000-171025"
TOTP_SECRET = pyotp.random_base32()
RIYA = {"kavach-key": "tok-riya"}
ADMIN = {"kavach-admin": "admin-secret"}
SHORT_PUT = {"product_symbol": PUT, "size": 100, "side": "sell", "order_type": "limit_order", "limit_price": "900"}


@pytest.fixture
def app():
    venue = DryRunVenue(default_catalog())
    service = GatewayService(
        store=EntityStore(DEMO_PRINCIPALS, default_catalog()),
        engine=DecisionEngine(),
        state=StateCache(),
        venue=venue,
        bus=EventBus(),
        decision_log=DecisionLog(),
        metrics=GatewayMetrics(),
        approvals=ApprovalBook(),
        tokens={"tok-riya": RIYA_ID},
        totp_secret=TOTP_SECRET,
    )
    application = create_app()
    application.state.gateway = service
    application.state.admin_token = "admin-secret"
    return application


@pytest.fixture
async def client(app):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://kavach") as http:
        yield http


async def test_orders_need_a_kavach_key(client):
    response = await client.post("/v2/orders", json=SHORT_PUT)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "KAVACH_UNAUTHORIZED"


async def test_allowed_order_returns_the_venue_reply_unchanged(client):
    response = await client.post("/v2/orders", json=SHORT_PUT, headers=RIYA)
    assert response.status_code == 200
    body = response.json()
    assert body["success"] is True and body["result"]["state"] == "open"


async def test_denied_order_returns_kavach_blocked(client):
    response = await client.post("/v2/orders", json={**SHORT_PUT, "size": 300}, headers=RIYA)
    assert response.status_code == 403
    assert response.json() == {
        "success": False,
        "error": {"code": "KAVACH_BLOCKED", "reasons": ["SIZE_ABOVE_LANE"], "lane_version": 1},
    }


async def test_bad_json_and_bad_sizes_are_400(client):
    assert (await client.post("/v2/orders", content=b"{nope", headers=RIYA)).status_code == 400
    assert (await client.post("/v2/orders", json={**SHORT_PUT, "size": "x"}, headers=RIYA)).status_code == 400


async def test_close_all_is_held_and_approval_needs_admin_and_totp(client):
    held = await client.post("/v2/positions/close_all", json={"user_id": 1}, headers=RIYA)
    assert held.status_code == 202
    approval_id = held.json()["approval_id"]
    assert [a["id"] for a in (await client.get("/kavach/approvals", headers=ADMIN)).json()] == [approval_id]
    code = pyotp.TOTP(TOTP_SECRET).now()
    assert (await client.post(f"/kavach/approvals/{approval_id}", json={"code": code})).status_code == 401
    approved = await client.post(f"/kavach/approvals/{approval_id}", json={"code": code}, headers=ADMIN)
    assert approved.status_code == 200


async def test_admin_routes_are_disabled_without_a_token(app, client):
    app.state.admin_token = None
    response = await client.post("/kavach/approvals/abc", json={"code": "123456"}, headers=ADMIN)
    assert response.status_code == 503


async def test_reads_pass_through_for_known_principals(client):
    await client.post("/v2/orders", json=SHORT_PUT, headers=RIYA)
    orders = await client.get("/v2/orders", headers=RIYA)
    assert len(orders.json()["result"]) == 1
    assert (await client.get("/v2/products", headers=RIYA)).json()["success"] is True


async def test_metrics_keys_and_decisions(client):
    await client.post("/v2/orders", json=SHORT_PUT, headers=RIYA)
    await client.post("/v2/orders", json={**SHORT_PUT, "size": 300}, headers=RIYA)
    metrics = (await client.get("/kavach/metrics", headers=ADMIN)).json()
    assert metrics["outcomes"] == {"allowed": 1, "denied": 1}
    assert metrics["cedar_us"]["n"] == 2
    assert {k["id"] for k in (await client.get("/kavach/keys", headers=ADMIN)).json()} >= {RIYA_ID}
    decisions = (await client.get("/kavach/decisions", headers=ADMIN)).json()
    assert [d["decision"] for d in decisions] == ["allow", "deny"]


@pytest.mark.parametrize(
    "path", ["/kavach/metrics", "/kavach/keys", "/kavach/decisions", "/kavach/approvals", "/kavach/events"]
)
async def test_dashboard_reads_need_the_admin_token(client, path):
    assert (await client.get(path)).status_code == 401
    assert (await client.get("/kavach/health")).status_code == 200


async def test_mismatched_product_fields_are_refused(client):
    sneaky = {**SHORT_PUT, "product_id": 52001}  # PEPEUSD id with an in-lane put symbol
    assert (await client.post("/v2/orders", json=sneaky, headers=RIYA)).status_code == 400
    batch = {"product_symbol": PUT, "orders": [{"size": 1, "side": "sell", "product_symbol": "PEPEUSD"}]}
    assert (await client.post("/v2/orders/batch", json=batch, headers=RIYA)).status_code == 400


async def _never_disconnected() -> bool:
    return False


async def test_sse_frames_replay_history_then_ping_when_idle():
    bus = EventBus()
    bus.publish("decision", {"principal": RIYA_ID, "decision": "deny"})
    stream = sse_lines(bus, is_disconnected=_never_disconnected, heartbeat=0.01)
    try:
        assert await anext(stream) == "retry: 2000\n\n"
        frame = await anext(stream)
        lines = dict(line.split(": ", 1) for line in frame.strip().split("\n"))
        assert lines["event"] == "decision"
        assert json.loads(lines["data"])["data"]["decision"] == "deny"
        assert await asyncio.wait_for(anext(stream), timeout=2) == ": ping\n\n"
    finally:
        await stream.aclose()
    assert bus.subscriber_count == 0
