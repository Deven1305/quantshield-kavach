"""HTTP routes: Delta-compatible shapes for bots, KAVACH routes for the dashboard, admin protection."""

import asyncio
import json
import time

import httpx
import pyotp
import pytest

from kavach.gateway.app import POLL_WAIT_SECONDS, create_app, poll_wait, resume_after, sse_lines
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
    "path",
    [
        "/kavach/metrics",
        "/kavach/keys",
        "/kavach/decisions",
        "/kavach/approvals",
        "/kavach/events",
        "/kavach/events/poll",
    ],
)
async def test_dashboard_reads_need_the_admin_token(client, path):
    assert (await client.get(path)).status_code == 401
    assert (await client.get("/kavach/health")).status_code == 200


async def test_health_says_when_this_server_started(client):
    health = (await client.get("/kavach/health")).json()
    assert health["ok"] is True and health["started_at"] <= time.time()
    assert create_app().state.started_at >= health["started_at"]  # another server process, a later start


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


async def test_sse_resumes_after_the_last_event_id():
    bus = EventBus()
    for n in range(3):
        bus.publish("decision", {"n": n})
    stream = sse_lines(bus, is_disconnected=_never_disconnected, heartbeat=0.01, last_event_id=2)
    try:
        assert await anext(stream) == "retry: 2000\n\n"
        assert (await anext(stream)).startswith("id: 3\nevent: decision\n")  # 1 and 2 are not sent again
        assert await asyncio.wait_for(anext(stream), timeout=2) == ": ping\n\n"
    finally:
        await stream.aclose()


async def test_the_events_route_reads_last_event_id(monkeypatch):
    seen = {}

    async def fake_lines(bus, *, is_disconnected, last_event_id=None, epoch=None, **_):
        seen["last"], seen["epoch"] = last_event_id, epoch
        yield "retry: 2000\n\n"

    monkeypatch.setattr("kavach.gateway.app.sse_lines", fake_lines)
    app = create_app()
    app.state.gateway = type("G", (), {"bus": EventBus()})()
    app.state.admin_token = "admin-secret"
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://kavach") as client:
        for header, expected in (("41", 41), ("junk", None)):
            await client.get("/kavach/events", headers={"Last-Event-ID": header, **ADMIN})
            assert seen["last"] == expected
        await client.get("/kavach/events?last_event_id=57", headers=ADMIN)  # a stream the dashboard reopened
        assert seen["last"] == 57
        await client.get("/kavach/events?last_event_id=57", headers={"Last-Event-ID": "60", **ADMIN})
        assert seen["last"] == 60  # the browser's own reconnect knows the later id
        epoch = seen["epoch"]
        await client.get("/kavach/events", headers={"Last-Event-ID": f"{epoch}:12", **ADMIN})
        assert seen["last"] == 12
        await client.get("/kavach/events", headers={"Last-Event-ID": "1700000000.000000:12", **ADMIN})
        assert seen["last"] is None  # an id from a server process that has gone: start again


async def test_the_feed_can_be_polled_where_streams_are_held_back(app, client):
    bus = app.state.gateway.bus
    bus.publish("decision", {"n": 1})
    bus.publish("alert", {"n": 2})
    first = (await client.get("/kavach/events/poll", headers=ADMIN)).json()
    epoch = first["epoch"]
    assert [(e["id"], e["topic"]) for e in first["events"]] == [(f"{epoch}:1", "decision"), (f"{epoch}:2", "alert")]
    caught_up = await client.get("/kavach/events/poll", params={"after": f"{epoch}:2"}, headers=ADMIN)
    assert caught_up.json()["events"] == [] and caught_up.headers["cache-control"] == "no-cache"
    waiting = asyncio.create_task(
        client.get("/kavach/events/poll", params={"after": f"{epoch}:2", "wait": "5"}, headers=ADMIN)
    )
    for _ in range(200):  # until the poll is waiting for news
        if bus.subscriber_count:
            break
        await asyncio.sleep(0.01)
    bus.publish("ladder", {"n": 3})
    answered = (await asyncio.wait_for(waiting, 2)).json()["events"]
    assert [e["id"] for e in answered] == [f"{epoch}:3"]
    gone = await client.get("/kavach/events/poll", params={"after": "1700000000.000000:2"}, headers=ADMIN)
    assert [e["seq"] for e in gone.json()["events"]] == [1, 2, 3]  # an id from a server that has gone: start again


def test_poll_wait_stays_in_bounds():
    assert [poll_wait(v) for v in (None, "", "junk", "-3", "nan", "inf", "7.5")] == [0, 0, 0, 0, 0, 0, 7.5]
    assert poll_wait("999") == POLL_WAIT_SECONDS


def test_resume_after_trusts_only_this_process():
    assert resume_after("1797.5:41", "1797.5") == 41
    assert resume_after("41", "1797.5") == 41
    assert resume_after("1700.0:41", "1797.5") is None
    assert [resume_after(v, "1797.5") for v in ("", "junk", "1797.5:")] == [None, None, None]


async def test_sse_ids_carry_the_epoch():
    bus = EventBus()
    bus.publish("decision", {"n": 1})
    stream = sse_lines(bus, is_disconnected=_never_disconnected, heartbeat=0.01, epoch="1797.5")
    try:
        assert await anext(stream) == "retry: 2000\n\n"
        assert (await anext(stream)).startswith("id: 1797.5:1\nevent: decision\n")
    finally:
        await stream.aclose()
