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
            kinds = {e.data["kind"] for e in app.state.gateway.bus.recent("scenario", limit=1000)}
            assert {"point", "timeline", "result"} <= kinds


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
