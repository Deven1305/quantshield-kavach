"""The scenario routes on the composed server, and the runner's one-at-a-time rule."""

import asyncio
import threading

import httpx
import pytest
from pydantic import SecretStr

from kavach.config import Settings
from kavach.gateway.bus import EventBus
from kavach.server import create_server_app
from kavach.sims.scenarios.api import ScenarioRunner
from kavach.sims.scenarios.s1_crash import S1Config
from kavach.venue.replay_market import utc

ADMIN = {"kavach-admin": "admin"}
SHORT = {"start": "21:05", "end": "21:16"}


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)


async def test_scenario_one_runs_from_the_dashboard_route(tmp_path):
    settings = Settings(_env_file=None, kavach_admin_token=SecretStr("admin"), forecaster="ewma")
    app = create_server_app(settings, db=tmp_path / "kavach.duckdb")
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://kavach", headers=ADMIN) as client:
            assert (await client.post("/kavach/scenarios/s1", json={"speed": -1})).status_code == 400
            started = await client.post("/kavach/scenarios/s1", json={"speed": 0, "window": SHORT})
            assert started.status_code == 202
            await asyncio.to_thread(app.state.scenarios.join, 60)
            await asyncio.sleep(0.05)  # let the loop run the publishes the thread scheduled
            status = (await client.get("/kavach/scenarios/s1")).json()
            assert status["running"] is False and status["error"] is None
            assert status["report"][0].startswith("Scenario 1")
            assert (await client.post("/kavach/scenarios/s1/stop")).status_code == 409  # it has finished
            events = app.state.gateway.bus.recent("scenario", limit=1000)
            kinds = {e.data["kind"] for e in events if e.data["scenario"] == "s1_crash"}
            assert {"config", "point", "timeline", "decision", "result"} <= kinds
            assert kinds <= {"start", "config", "point", "timeline", "decision", "watch", "herd", "result"}
            [facts] = [e.data for e in events if e.data["kind"] == "config"]
            assert facts["cap_inr"] == 15_000 and facts["capital_inr"] == 255_000
            orders = [e.data for e in events if e.data["kind"] == "decision"]
            assert {o["principal"] for o in orders} == {"riya-7f2a"} and not app.state.gateway.bus.recent("decision")
            actions = [e.data for e in events if e.data["kind"] == "timeline" and e.data["topic"] == "action"]
            assert actions and all(a["action"] and a["key"] for a in actions)  # its own kind, kept apart
            alerts = [e.data for e in app.state.gateway.bus.recent("alert") if e.data.get("scenario") == "s1_crash"]
            assert alerts and alerts[0]["channel"] == "console"  # alerts go to the console
            last = (await client.get("/kavach/scenarios/last")).json()["s1_crash"]  # for a dashboard that reloads
            assert last[0]["data"]["kind"] == "start" and last[0]["data"]["run"] and last[0]["seq"] and last[0]["ts"]
            assert last[-1]["data"]["kind"] == "result" and {"scenario", "alert"} <= {e["topic"] for e in last}
            assert len(last) == len([e for e in events if e.data["scenario"] == "s1_crash"]) + len(alerts)
            [done] = [e.data for e in events if e.data["kind"] == "result"]
            summary = done["summary"]
            assert isinstance(summary["a_pnl_inr"], int) and summary["capital_inr"] == 255_000
            assert summary["blocked_orders"] >= summary["storm"]["b_denied"] >= 0


async def test_one_scenario_at_a_time():
    loop = asyncio.get_running_loop()
    runner = ScenarioRunner(EventBus(), loop)
    gate = threading.Event()

    async def hold(_t):
        await asyncio.to_thread(gate.wait, 10)

    config = S1Config(start=utc("2025-10-10T21:05"), end=utc("2025-10-10T21:08"), open_at=utc("2025-10-10T21:06"))
    runner.start_s1(speed=0, pace_from=0, config=config, pace=hold)
    assert runner.running
    with pytest.raises(RuntimeError, match="already running"):
        runner.start_s1(speed=0, pace_from=0, config=config)
    gate.set()
    await asyncio.to_thread(runner.join, 30)
    assert runner.running is False and runner.state["report"] is not None


async def test_the_presenter_can_stop_scenario_one():
    loop, bus = asyncio.get_running_loop(), EventBus()
    runner = ScenarioRunner(bus, loop)
    assert runner.stop() is False  # nothing runs yet

    async def slow(_t):
        await asyncio.sleep(0.01)

    runner.start_s1(speed=0, pace_from=0, config=S1Config(), pace=slow)  # the full replay, a sample at a time
    await asyncio.sleep(0.5)
    assert runner.stop() is True
    await asyncio.to_thread(runner.join, 30)
    await asyncio.sleep(0.05)  # let the loop run the publishes the thread scheduled
    assert runner.running is False and runner.state["stopped"] is True
    assert runner.state["report"] is None and runner.state["error"] is None
    kinds = [e.data["kind"] for e in bus.recent("scenario", limit=1000)]
    assert kinds[0] == "start" and kinds[-1] == "stopped" and "result" not in kinds
    assert [e["data"]["kind"] for e in runner.runs["s1_crash"]] == kinds  # the run as a reloaded dashboard gets it


async def test_scenarios_two_and_three_from_the_dashboard(tmp_path):
    settings = Settings(
        _env_file=None,
        kavach_admin_token=SecretStr("admin"),
        kavach_client_keys=SecretStr("agent-01:tok-agent"),
        totp_secret=SecretStr("JBSWY3DPEHPK3PXP"),
        forecaster="ewma",
    )
    app = create_server_app(settings, db=tmp_path / "kavach.duckdb")
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://kavach", headers=ADMIN) as client:
            assert (await client.post("/kavach/scenarios/s2")).status_code == 202
            assert (await client.post("/kavach/scenarios/s3")).status_code == 202
            bus = app.state.gateway.bus
            for _ in range(200):  # both run as tasks on the server's loop
                kinds = {(e.data["scenario"], e.data["kind"]) for e in bus.recent("scenario", limit=200)}
                if {("s2_agent", "result"), ("s3_marketplace", "result")} <= kinds:
                    break
                await asyncio.sleep(0.05)
            steps = [e.data for e in bus.recent("scenario", limit=200) if e.data["kind"] == "step"]
            answers = [s["answer"].get("status", "ok") if isinstance(s["answer"], dict) else "ok" for s in steps]
            assert answers == ["ok", "ok", "denied", "denied", "held_for_2fa"]  # news, ticker, then KAVACH's answers
            result = next(
                e.data
                for e in bus.recent("scenario", limit=200)
                if e.data["scenario"] == "s3_marketplace" and e.data["kind"] == "result"
            )
            assert result["breach"]["diff"]["leverage"] == {"mandate": "3x", "order": "20x"}
            assert any(e.data.get("kind") == "breach" for e in bus.recent("mandate", limit=200))
            counted = app.state.gateway.metrics.summary()  # the ribbon's counters include the copy engine's checks
            assert counted["reasons"]["MANDATE_LEVERAGE"] >= 1 and counted["outcomes"]["denied"] >= 3
            last = (await client.get("/kavach/scenarios/last")).json()
            s2 = [e["data"] for e in last["s2_agent"]]
            assert [e["kind"] for e in s2] == ["start", "step", "step", "step", "step", "step", "result"]
            assert [e["index"] for e in s2 if e["kind"] == "step"] == [1, 2, 3, 4, 5]
            assert [e["data"]["kind"] for e in last["s3_marketplace"]] == ["start", "result"]
            sent = app.state.gateway.venue.order_calls
            assert not [
                c for c in sent if (c.body or {}).get("product_symbol") == "SOLUSD"
            ]  # nothing reached the venue


async def test_scenario_two_needs_the_agents_key(tmp_path):
    settings = Settings(_env_file=None, kavach_admin_token=SecretStr("admin"), forecaster="ewma")
    app = create_server_app(settings, db=tmp_path / "kavach.duckdb")
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://kavach", headers=ADMIN) as client:
            assert (await client.post("/kavach/scenarios/s2")).status_code == 400
