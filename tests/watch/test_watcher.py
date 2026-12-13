"""The watcher end to end: quiet on steady activity, an alarm on a retry burst, stress on a falling mark, Toto used
for the ticks it covers, and every event published and logged."""

import asyncio
from decimal import Decimal

import numpy as np
import pytest

from kavach.gateway.bus import EventBus
from kavach.sims.catalog import default_catalog
from kavach.state.cache import StateCache
from kavach.watch.forecast import EwmaForecaster, FallbackForecaster, Forecast
from kavach.watch.log import WatchLog
from kavach.watch.run import WatchConfig, Watcher
from kavach.watch.stress import DRAWDOWN

PRODUCTS = {p.symbol: p for p in default_catalog()}
T0 = 1_760_120_000.0


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> float:
        return self.now


def make(alpha=0.05, **kwargs):
    clock = Clock()
    state = StateCache(clock=clock, product_lookup=PRODUCTS.get)
    bus = EventBus(clock=clock, history=50_000)
    config = WatchConfig(alpha=alpha, window=600, min_history=20, **kwargs)
    watcher = Watcher(state, bus, clock=clock, config=config, watch_log=WatchLog())
    return clock, state, bus, watcher


def steady(clock, state, watcher, seconds, rng, *, rate=0.12, burst=0):
    events = []
    for _ in range(seconds):
        clock.now += 1
        for _ in range(burst or int(rng.random() < rate)):
            state.record_sent("riya")
            watcher.sampler.observe_decision(
                {"ts": clock.now, "principal": "riya", "action": "PlaceOrder", "size": int(rng.integers(100, 201))}
            )
        events += watcher.tick()
    return events


def test_quiet_on_steady_activity_then_an_alarm_on_a_retry_burst():
    rng = np.random.default_rng(1)
    clock, state, bus, watcher = make(alpha=0.05)
    normal = steady(clock, state, watcher, 900, rng)
    assert normal[0]["calibrating"] and normal[0]["forecaster"] is None
    scored = [e for e in normal if not e["calibrating"]]
    assert len(scored) > 800
    assert np.mean([e["alarm"] for e in scored]) <= 0.1  # near the budget on steady activity
    burst = steady(clock, state, watcher, 5, rng, burst=12)  # a retry loop: 12 orders a second
    assert any(e["alarm"] for e in burst)
    alarm = next(e for e in burst if e["alarm"])
    assert alarm["top_feature"] == "pace_1m" and alarm["p_value"] < alarm["threshold"]
    assert alarm["features"]["pace_1m"]["value"] > alarm["features"]["pace_1m"]["p90"]
    published = len(normal) + len(burst)  # riya has events from her first order on
    assert len(bus.recent("watch", limit=100_000)) == published
    assert len(watcher._log.rows("riya", limit=10_000)) == published
    assert watcher._log.telemetry_count() == published  # one raw telemetry row per event
    assert watcher.latest["riya"] is burst[-1]


def test_stress_rides_on_every_event():
    rng = np.random.default_rng(2)
    clock, state, _, watcher = make()
    state.record_sent("riya")  # an active key: stress rides on its events
    watcher.seed_stress((T0 - 60.0 * (40 - i), 100_000.0) for i in range(40))
    state.set_mark("BTCUSD", Decimal("100000"))
    steady(clock, state, watcher, 2, rng)
    state.set_mark("BTCUSD", Decimal("93000"))
    event = steady(clock, state, watcher, 1, rng)[-1]
    assert event["stress"]["stressed"] and DRAWDOWN in event["stress"]["flags"]
    assert watcher.status()["stress"]["drawdown"] == pytest.approx(0.07)


def test_a_new_alpha_recalibrates_that_key():
    rng = np.random.default_rng(3)
    clock, state, _, watcher = make()
    steady(clock, state, watcher, 200, rng)
    watcher.set_alpha("riya", 0.02)
    event = steady(clock, state, watcher, 1, rng)[-1]
    assert event["calibrating"] and event["alpha"] == 0.02
    with pytest.raises(ValueError):
        watcher.set_alpha("riya", 0.7)


class StubToto:
    name = "toto"

    def forecast(self, context, horizon):
        keys, features, _ = context.shape
        middle = np.full((keys, features, horizon), 7.0)
        return Forecast(middle - 1, middle, middle + 1, model="stub-toto", elapsed_ms=1.0)


async def test_toto_forecasts_cover_the_ticks_after_they_are_issued():
    rng = np.random.default_rng(4)
    clock, state, _, watcher = make(toto_every=5, toto_horizon=3, toto_min_history=20)
    watcher.set_forecaster(FallbackForecaster(StubToto(), EwmaForecaster()))
    steady(clock, state, watcher, 40, rng)  # 40 ticks: a multiple of toto_every
    watcher.maybe_launch_toto(clock.now)
    await watcher._toto_task  # wait for the off-loop forecast
    used = [e["forecaster"] for e in steady(clock, state, watcher, 4, rng)]
    assert used == ["stub-toto", "stub-toto", "stub-toto", "ewma"]  # horizon 3, then the EWMA again
    assert watcher.status()["toto_active"] is True


async def test_the_loop_follows_decisions_and_survives_a_bad_tick(monkeypatch):
    clock, _state, bus, watcher = make()
    calls = {"n": 0}
    real_score = watcher._score

    def flaky_score(now, vectors, stress):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("boom")
        return real_score(now, vectors, stress)

    monkeypatch.setattr(watcher, "_score", flaky_score)
    task = asyncio.create_task(watcher.run(speed=1000))
    await asyncio.sleep(0.05)
    bus.publish("decision", {"ts": clock.now, "principal": "agent-01", "action": "PlaceOrder", "size": 42})
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert calls["n"] > 3  # the failing tick was logged and the loop went on
    assert "agent-01" in watcher.latest
    assert watcher.latest["agent-01"]["ts"] == clock.now
