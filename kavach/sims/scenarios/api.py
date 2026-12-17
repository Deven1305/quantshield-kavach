"""Dashboard routes for the scenarios. Scenario 1 runs in a worker thread on its own event loop (it is a simulation
with its own replay clock, not the live stack), publishing ``scenario`` events onto the live bus, and slows down to
``speed`` times real time from ``pace_from`` so the audience can follow the crash.

    POST /kavach/scenarios/s1   {"speed": 60, "pace_from": "20:40"}   start (409 while one runs)
    POST /kavach/scenarios/s1/stop                                     end the running replay where it is
    GET  /kavach/scenarios/last                                        each scenario's last run, as it was published
    GET  /kavach/scenarios/s1                                         status, and the report when done
    POST /kavach/scenarios/s2   the scripted agent, as the agent's key, through this server's own gate
    POST /kavach/scenarios/s3   the Marketplace scenario, publishing its mandate events here
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
from fastapi import APIRouter, Depends, Request

from kavach.agent.mcp_server import build_server
from kavach.agent.scripted_agent import run_script
from kavach.alerts.dispatcher import Notifier
from kavach.gateway.app import KavachHTTPError, json_body, require_admin, visitor_limit
from kavach.gateway.bus import EventBus
from kavach.sims.scenarios.s1_crash import S1Config, report, run_s1
from kavach.sims.scenarios.s3_marketplace import report as report_s3
from kavach.sims.scenarios.s3_marketplace import run_s3
from kavach.venue.replay_market import utc


class ScenarioStopped(Exception):
    """Raised inside the replay when the presenter presses stop; the run ends at that replay minute."""


class ScenarioRunner:
    def __init__(
        self,
        bus: EventBus,
        loop: asyncio.AbstractEventLoop,
        *,
        notifier: Callable[[], Notifier] | None = None,
        alert_lang: str = "hinglish",
    ) -> None:
        self._notifier = notifier  # scenario 1 alerts Riya's owner through this, like the live server would
        self._alert_lang = alert_lang
        self._bus, self._loop = bus, loop
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        # each scenario's last run as published, so a dashboard that reloads mid-demo can draw it again (a run of
        # scenario 1 is longer than the bus history)
        self.runs: dict[str, list[dict[str, Any]]] = {}
        self.state: dict[str, Any] = {
            "running": False,
            "started_at": None,
            "replay_time": None,
            "report": None,
            "error": None,
            "stopped": False,
        }

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def record(self, topic: str, data: dict[str, Any]) -> None:
        """Publish a scenario's event and keep it with its run. Call it on the server's loop."""
        event = self._bus.publish(topic, data)
        scenario = data.get("scenario")
        if scenario:
            if data.get("kind") == "start":
                self.runs[scenario] = []
            self.runs.setdefault(scenario, []).append(event.as_dict())

    def _publish(self, topic: str, data: dict[str, Any]) -> None:
        self._loop.call_soon_threadsafe(self.record, topic, data)  # the bus lives on the server's loop

    def start_s1(
        self,
        *,
        speed: float,
        pace_from: float,
        config: S1Config | None = None,
        pace: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        if self.running:
            raise RuntimeError("a scenario is already running")
        config = config or S1Config()
        self.state = {
            "running": True,
            "started_at": time.time(),
            "replay_time": None,
            "report": None,
            "error": None,
            "stopped": False,
        }
        self._stop.clear()
        self._publish("scenario", {"scenario": "s1_crash", "kind": "start", "speed": speed, "run": _run_id()})

        async def paced(t: float) -> None:
            self.state["replay_time"] = t
            if self._stop.is_set():
                raise ScenarioStopped
            if pace is not None:
                await pace(t)
            elif speed > 0 and t >= pace_from:
                await asyncio.sleep(config.sample_every / speed)

        def run() -> None:
            try:
                run = run_s1(
                    config, publish=self._publish, pace=paced, notifier=self._notifier, alert_lang=self._alert_lang
                )
                result = asyncio.run(run)
                self.state["report"] = report(result)
            except ScenarioStopped:
                self.state["stopped"] = True
                self._publish("scenario", {"scenario": "s1_crash", "kind": "stopped", "at": self.state["replay_time"]})
            except Exception as exc:  # the dashboard shows it; the server keeps running
                self.state["error"] = f"{type(exc).__name__}: {exc}"
            finally:
                self.state["running"] = False

        self._thread = threading.Thread(target=run, name="scenario-s1", daemon=True)
        self._thread.start()

    def stop(self) -> bool:
        """Ask the running replay to end at its next sample; False when nothing runs."""
        if not self.running:
            return False
        self._stop.set()
        return True

    def join(self, timeout: float | None = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)


def _runner(request: Request) -> ScenarioRunner:
    runner = getattr(request.app.state, "scenarios", None)
    if runner is None:
        raise KavachHTTPError(503, "SCENARIOS_NOT_READY")
    return runner


def create_scenario_router() -> APIRouter:
    router = APIRouter(prefix="/kavach/scenarios", dependencies=[Depends(require_admin)])

    @router.post("/s1", status_code=202, dependencies=[Depends(visitor_limit("write"))])
    async def start_s1(request: Request) -> dict[str, Any]:
        body = await json_body(request)
        speed = body.get("speed", 60)
        if not isinstance(speed, int | float) or isinstance(speed, bool) or speed < 0:
            raise KavachHTTPError(400, "bad_request", "speed must be a number >= 0 (0 runs unpaced)")
        try:
            pace_from = utc(f"2025-10-10T{body.get('pace_from', '20:40')}")
        except ValueError as exc:
            raise KavachHTTPError(400, "bad_request", "pace_from must be HH:MM (UTC, 10 October 2025)") from exc
        config = S1Config()
        if "window" in body:  # a shorter window, for tests and rehearsals: {"start": "HH:MM", "end": "HH:MM"}
            window = body["window"]
            start, end = utc(f"2025-10-10T{window['start']}"), utc(f"2025-10-10T{window['end']}")
            config = S1Config(start=start, end=end, open_at=start + 60)
        runner = _runner(request)
        try:
            runner.start_s1(speed=float(speed), pace_from=pace_from, config=config)
        except RuntimeError as exc:
            raise KavachHTTPError(409, "SCENARIO_RUNNING", str(exc)) from exc
        return {"started": True, "speed": speed}

    @router.post("/s1/stop", status_code=202, dependencies=[Depends(visitor_limit("write"))])
    async def stop_s1(request: Request) -> dict[str, Any]:
        if not _runner(request).stop():
            raise KavachHTTPError(409, "SCENARIO_NOT_RUNNING", "scenario 1 is not running")
        return {"stopping": True}

    @router.get("/last")
    async def last_runs(request: Request) -> dict[str, Any]:
        return {name: list(events) for name, events in _runner(request).runs.items()}

    @router.get("/s1")
    async def status(request: Request) -> dict[str, Any]:
        return dict(_runner(request).state)

    @router.post("/s2", status_code=202, dependencies=[Depends(visitor_limit("write"))])
    async def start_s2(request: Request) -> dict[str, Any]:
        token = getattr(request.app.state, "agent_token", None)
        if not token:
            raise KavachHTTPError(400, "AGENT_KEY_NOT_SET", "set agent-01 in KAVACH_CLIENT_KEYS to run the agent")
        runner, app = _runner(request), request.app

        async def run() -> None:
            runner.record("scenario", {"scenario": "s2_agent", "kind": "start", "run": _run_id()})
            transport = httpx.ASGITransport(app=app)
            headers = {"kavach-key": token}
            done: list[dict[str, Any]] = []

            def step(s: dict[str, Any]) -> None:
                done.append(s)
                runner.record("scenario", {**s, "scenario": "s2_agent", "kind": "step", "index": len(done)})

            async with httpx.AsyncClient(transport=transport, base_url="http://kavach", headers=headers) as http:
                steps = await run_script(build_server(http), echo=False, on_step=step)
            runner.record("scenario", {"scenario": "s2_agent", "kind": "result", "steps": len(steps)})

        _keep(request, asyncio.create_task(run()))
        return {"started": True}

    @router.post("/s3", status_code=202, dependencies=[Depends(visitor_limit("write"))])
    async def start_s3(request: Request) -> dict[str, Any]:
        bus: EventBus = request.app.state.gateway.bus
        runner = _runner(request)

        async def run() -> None:
            runner.record("scenario", {"scenario": "s3_marketplace", "kind": "start", "run": _run_id()})
            result = await run_s3(publish_bus=bus, metrics=request.app.state.gateway.metrics)
            summary = {"mandate": result.mandate, "breach": result.breach, "subscribers": result.subscribers}
            done = {"scenario": "s3_marketplace", "kind": "result", "report": report_s3(result), **summary}
            runner.record("scenario", done)

        _keep(request, asyncio.create_task(run()))
        return {"started": True}

    return router


def _run_id() -> str:
    """Tells one run's start from another's, so a start event the dashboard sees twice does not clear the panel."""
    return f"{time.time():.3f}"


def _keep(request: Request, task: asyncio.Task[None]) -> None:
    """Hold a reference so the task is not collected while it runs."""
    tasks: set[asyncio.Task[None]] = request.app.state.__dict__.setdefault("scenario_tasks", set())
    tasks.add(task)
    task.add_done_callback(tasks.discard)
