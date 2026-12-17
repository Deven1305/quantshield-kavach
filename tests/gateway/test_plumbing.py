"""Bus, decision log, metrics and approvals: never block the gate, keep the numbers the dashboard shows."""

import asyncio
import contextlib

import pyotp
import pytest

from kavach.gateway.approvals import ApprovalBook, verify_totp
from kavach.gateway.bus import EventBus
from kavach.gateway.decision_log import DecisionLog
from kavach.gateway.metrics import GatewayMetrics, LatencyWindow


async def test_bus_delivers_to_subscribers_and_replays_history():
    bus = EventBus()
    bus.publish("decision", {"n": 1})
    received = []

    async def listen():
        async with contextlib.aclosing(bus.subscribe(replay=10)) as stream:
            async for event in stream:
                received.append(event.data["n"])
                if len(received) == 2:
                    return

    task = asyncio.create_task(listen())
    await asyncio.sleep(0)
    bus.publish("decision", {"n": 2})
    await asyncio.wait_for(task, timeout=2)
    assert received == [1, 2]
    assert bus.subscriber_count == 0


def test_a_reconnecting_dashboard_gets_only_what_it_missed():
    bus = EventBus(history=5)
    for n in range(1, 8):  # seq 1..7; the history keeps 3..7
        bus.publish("state", {"n": n})
    assert [e.seq for e in bus.backlog(replay=2)] == [6, 7]  # a new dashboard
    assert [e.seq for e in bus.backlog(replay=2, after=5)] == [6, 7]  # it saw up to 5
    assert bus.backlog(replay=2, after=7) == []  # it is up to date
    assert [e.seq for e in bus.backlog(replay=2, after=1)] == [3, 4, 5, 6, 7]  # it missed more than the history holds
    assert [e.seq for e in bus.backlog(replay=2, after=900)] == [6, 7]  # the server restarted: start again


def test_a_new_dashboard_also_gets_the_recent_decisions_and_alerts():
    bus = EventBus()
    bus.publish("decision", {"n": "order"})
    bus.publish("alert", {"n": "alert"})
    for n in range(500):  # a few minutes of prices and drift points
        bus.publish("market" if n % 2 else "watch", {"n": n})
    backlog = bus.backlog(replay=300)
    assert [e.data["n"] for e in backlog[:2]] == ["order", "alert"]  # kept, oldest first, before the window
    assert len(backlog) == 302 and backlog[-1].seq == 502
    reconnect = bus.backlog(replay=300, after=500)
    assert [e.topic for e in reconnect] == ["watch", "market"]  # a reconnecting dashboard gets only what it missed


def test_the_kept_rare_events_are_capped():
    bus = EventBus(history=5000)
    for n in range(600):
        bus.publish("decision", {"n": n})
    for n in range(300):
        bus.publish("state", {"n": n})
    backlog = bus.backlog(replay=300)
    assert len(backlog) == 500 and backlog[0].data["n"] == 400  # the last 200 decisions, then the window


async def test_a_polling_dashboard_gets_the_same_feed():
    bus = EventBus(history=5)
    for n in range(1, 4):
        bus.publish("state", {"n": n})
    assert [e.seq for e in await bus.next_batch(replay=2)] == [2, 3]  # a new dashboard: the latest events
    assert [e.seq for e in await bus.next_batch(after=1, limit=1)] == [2]  # oldest first, at most the limit
    assert await bus.next_batch(after=3) == []  # up to date, and not asked to wait
    waiting = asyncio.create_task(bus.next_batch(after=3, wait=2))
    await asyncio.sleep(0)
    bus.publish("state", {"n": 4})
    bus.publish("metrics", {"n": 5})
    assert [e.seq for e in await asyncio.wait_for(waiting, 1)] == [4, 5]  # answered as soon as something happens
    assert await bus.next_batch(after=5, wait=0.01) == []  # nothing new before the wait runs out
    assert bus.subscriber_count == 0


async def test_slow_subscriber_drops_oldest_instead_of_blocking():
    bus = EventBus(queue_size=2)
    stream = bus.subscribe()
    first = asyncio.ensure_future(stream.__anext__())
    await asyncio.sleep(0)
    for n in range(5):
        bus.publish("state", {"n": n})  # never blocks
    assert (await first).data["n"] in (0, 3)
    await stream.aclose()


def test_bus_rejects_unknown_topics():
    with pytest.raises(ValueError):
        EventBus().publish("gossip", {})


def test_decision_log_buffers_then_writes_in_batches():
    log = DecisionLog()
    log.record({"ts": 1.0, "principal": "riya", "decision": "deny", "reasons": ["SIZE_ABOVE_LANE", "PACE_ABOVE_LANE"]})
    log.record({"ts": 2.0, "principal": "riya", "decision": "allow", "reasons": []})
    assert log.query("select count(*) from decisions") == [(0,)]
    assert log.flush() == 2
    assert log.query("select decision, reasons from decisions order by ts") == [
        ("deny", "SIZE_ABOVE_LANE,PACE_ABOVE_LANE"),
        ("allow", ""),
    ]
    log.close()


def test_decision_log_writes_to_a_file(tmp_path):
    path = tmp_path / "logs" / "kavach.duckdb"
    log = DecisionLog(path)
    log.record({"ts": 1.0, "principal": "riya", "decision": "allow"})
    log.close()
    reopened = DecisionLog(path)
    assert reopened.query("select principal from decisions") == [("riya",)]
    reopened.close()


def test_latency_percentiles_and_metrics_summary():
    window = LatencyWindow()
    for value in range(1, 101):
        window.add(value)
    assert window.percentile(0.5) in (50, 51)
    assert window.percentile(0.99) == 99
    metrics = GatewayMetrics()
    metrics.record(outcome="denied", reasons=["SIZE_ABOVE_LANE"], cedar_us=120, overhead_us=900, upstream_ms=None)
    metrics.record(outcome="allowed", reasons=[], cedar_us=100, overhead_us=800, upstream_ms=42.0, fail_safe=True)
    summary = metrics.summary()
    assert summary["outcomes"] == {"denied": 1, "allowed": 1, "fail_safe": 1}
    assert summary["reasons"] == {"SIZE_ABOVE_LANE": 1}
    assert summary["upstream_ms"]["n"] == 1


def test_totp_verification():
    secret = pyotp.random_base32()
    assert verify_totp(secret, pyotp.TOTP(secret).now())
    assert not verify_totp(secret, "000000") or pyotp.TOTP(secret).now() == "000000"
    assert not verify_totp(None, "123456")
    assert not verify_totp(secret, "12345")
    assert not verify_totp("not base32 !!", "123456")


def test_approvals_expire_after_their_ttl():
    clock = [1000.0]
    book = ApprovalBook(ttl_seconds=600, clock=lambda: clock[0])
    approval = book.create("riya", "CloseAllPositions", "*", {})
    assert [a.id for a in book.pending()] == [approval.id]
    clock[0] += 601
    assert book.get(approval.id).status == "expired"
    assert book.pending() == []
