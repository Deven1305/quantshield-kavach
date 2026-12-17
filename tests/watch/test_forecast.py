"""Forecasters: the EWMA band, the Toto worker protocol (with a stand-in worker), and the fallback rules."""

import sys
import textwrap

import numpy as np
import pytest

from kavach.watch.forecast import (
    EwmaForecaster,
    FallbackForecaster,
    Forecast,
    ForecasterError,
    ForecasterUnavailable,
    TotoWorkerForecaster,
    build_forecaster,
)

FAKE_WORKER = textwrap.dedent(
    """
    import json, sys, time
    print(json.dumps({"ready": True, "model": "stand-in", "load_ms": 1.0}), flush=True)
    first = True
    for line in sys.stdin:
        request = json.loads(line)
        horizon = request["horizon"]
        if first and "--slow-first" in sys.argv:
            time.sleep(1.5)  # a slow first call, like a model's lazy set-up on a busy laptop
        if first and "--dead-first" in sys.argv:
            sys.exit(4)
        first = False
        if horizon == 99:
            print(json.dumps({"error": "boom"}), flush=True)
            continue
        if horizon == 98:
            sys.exit(3)
        if horizon == 97:
            time.sleep(1.5)
        last = [[[(f[-1] if f[-1] is not None else 0.0)] * horizon for f in s] for s in request["target"]]
        shift = lambda d: [[[v + d for v in f] for f in s] for s in last]
        print(json.dumps({"p10": shift(-1), "p50": last, "p90": shift(1), "elapsed_ms": 0.5}), flush=True)
    """
)


@pytest.fixture
def worker(tmp_path):
    script = tmp_path / "worker.py"
    script.write_text(FAKE_WORKER, encoding="utf-8")
    toto = TotoWorkerForecaster(command=[sys.executable, str(script)], timeout=1.0, load_timeout=20)
    yield toto
    toto.close()


def test_ewma_of_a_constant_is_a_point():
    forecast = EwmaForecaster(halflife=10).forecast(np.full((2, 3, 50), 7.0), horizon=4)
    assert forecast.p50.shape == (2, 3, 4)
    assert np.allclose(forecast.p10, 7) and np.allclose(forecast.p50, 7) and np.allclose(forecast.p90, 7)


def test_ewma_band_covers_about_eighty_percent_of_noise():
    rng = np.random.default_rng(3)
    x = rng.normal(size=4000)
    model = EwmaForecaster(halflife=60)
    inside = []
    for t in range(700, 4000, 5):
        f = model.forecast(x[None, None, :t], horizon=1)
        inside.append(f.p10[0, 0, 0] <= x[t] <= f.p90[0, 0, 0])
    assert 0.72 <= np.mean(inside) <= 0.88


def test_ewma_follows_a_level_shift_and_fills_gaps():
    x = np.concatenate([np.zeros(300), np.full(300, 10.0)])
    assert EwmaForecaster(halflife=30).forecast(x[None, None, :], 1).p50[0, 0, 0] == pytest.approx(10, rel=0.01)
    gappy = np.array([[[1.0, 2.0, np.nan, np.nan]]])
    assert EwmaForecaster(halflife=1).forecast(gappy, 1).p50[0, 0, 0] == pytest.approx(
        EwmaForecaster(halflife=1).forecast(np.array([[[1.0, 2.0, 2.0, 2.0]]]), 1).p50[0, 0, 0]
    )


def test_toto_worker_round_trip(worker):
    assert worker.start()["ready"] is True
    context = np.arange(30, dtype=float).reshape(2, 3, 5)
    context[1, 2, -1] = np.nan  # sent as null
    forecast = worker.forecast(context, horizon=4)
    assert forecast.p50.shape == (2, 3, 4) and forecast.model == worker.model_id
    assert forecast.p50[0, 0, 0] == 4 and forecast.p10[0, 0, 0] == 3 and forecast.p90[0, 0, 0] == 5
    assert forecast.p50[1, 2, 0] == 0  # the stand-in reads null as 0


def test_toto_worker_errors(worker):
    worker.start()
    with pytest.raises(ForecasterError, match="boom"):
        worker.forecast(np.zeros((1, 1, 3)), horizon=99)
    assert worker.forecast(np.zeros((1, 1, 3)), horizon=2).p50.shape == (1, 1, 2)  # still in step after an error
    with pytest.raises(ForecasterError, match="no reply"):
        worker.forecast(np.zeros((1, 1, 3)), horizon=97)
    with pytest.raises(ForecasterError, match="not running"):  # stopped: a late reply cannot be misread
        worker.forecast(np.zeros((1, 1, 3)), horizon=2)


def test_toto_worker_exit_is_reported(worker):
    worker.start()
    with pytest.raises(ForecasterError, match="exited"):
        worker.forecast(np.zeros((1, 1, 3)), horizon=98)


def test_a_missing_worker_environment_falls_back_to_ewma(tmp_path):
    with pytest.raises(ForecasterUnavailable, match="uv sync --project forecast_worker"):
        TotoWorkerForecaster(worker_dir=tmp_path).start()
    chosen = build_forecaster("toto", worker_dir=tmp_path)
    assert chosen.name == "ewma" and not chosen.primary_active and "uv sync" in chosen.reason
    assert build_forecaster("ewma").reason == "FORECASTER=ewma"


class Flaky:
    name = "toto"

    def __init__(self, *, fail=False, elapsed=1.0):
        self.fail, self.elapsed, self.closed = fail, elapsed, False

    def forecast(self, context, horizon):
        if self.fail:
            raise ForecasterError("worker died")
        z = np.zeros((*context.shape[:-1], horizon))
        return Forecast(z, z, z, model="toto", elapsed_ms=self.elapsed)

    def close(self):
        self.closed = True


def test_fallback_switches_on_failure_and_on_repeated_slowness():
    context = np.ones((1, 2, 20))
    broken = Flaky(fail=True)
    chosen = FallbackForecaster(broken, EwmaForecaster())
    assert chosen.forecast(context, 3).model == "ewma"
    assert chosen.name == "ewma" and broken.closed and "worker died" in chosen.reason

    slow = Flaky(elapsed=5000)
    chosen = FallbackForecaster(slow, EwmaForecaster(), budget_ms=2000, strikes=3)
    assert [chosen.forecast(context, 1).model for _ in range(4)] == ["toto", "toto", "ewma", "ewma"]
    assert slow.closed and "budget" in chosen.reason


def test_one_step_bands_match_the_forecaster_tick_by_tick():
    from kavach.watch.forecast import one_step_bands

    rng = np.random.default_rng(9)
    x = rng.normal(size=(2, 3, 120)).cumsum(axis=-1)
    p10, p50, p90 = one_step_bands(x, halflife=20)
    model = EwmaForecaster(halflife=20, max_context=1000)  # full history, like the one-pass version
    for t in (1, 2, 3, 50, 119):
        f = model.forecast(x[..., :t], horizon=1)
        assert np.allclose(p50[..., t], f.p50[..., 0]) and np.allclose(p10[..., t], f.p10[..., 0])
        assert np.allclose(p90[..., t], f.p90[..., 0])
    assert np.isnan(p50[..., 0]).all()


def test_a_slow_first_forecast_is_absorbed_by_the_warm_up(tmp_path):
    script = tmp_path / "worker.py"
    script.write_text(FAKE_WORKER, encoding="utf-8")
    toto = TotoWorkerForecaster(command=[sys.executable, str(script), "--slow-first"], timeout=1.0, load_timeout=20)
    try:
        toto.start()  # the warm-up takes 1.5 s, more than one forecast's budget, and still passes
        assert toto.forecast(np.zeros((1, 2, 5)), horizon=3).p50.shape == (1, 2, 3)
    finally:
        toto.close()


def test_a_worker_that_dies_on_its_warm_up_is_unavailable(tmp_path):
    script = tmp_path / "worker.py"
    script.write_text(FAKE_WORKER, encoding="utf-8")
    toto = TotoWorkerForecaster(command=[sys.executable, str(script), "--dead-first"], timeout=1.0, load_timeout=20)
    with pytest.raises(ForecasterUnavailable, match="warm-up"):
        toto.start()


def test_toto_is_restarted_after_a_fallback():
    context = np.ones((1, 2, 20))
    attempts = []

    def restart():
        attempts.append(1)
        if len(attempts) == 1:
            raise ForecasterUnavailable("still loading")
        return Flaky()

    chosen = FallbackForecaster(Flaky(fail=True), EwmaForecaster(), restart=restart)
    assert chosen.model_label == "Toto 2" and chosen.can_restart
    assert chosen.forecast(context, 1).model == "ewma" and chosen.model_label == "EWMA fallback"
    assert chosen.try_restart() is False and "restart 1 failed" in chosen.reason  # still down: says why
    assert chosen.try_restart() is True and chosen.primary_active and chosen.reason == ""
    assert chosen.restarts == 1 and chosen.attempts == 2
    assert chosen.forecast(context, 1).model == "toto"
    assert chosen.try_restart() is False  # nothing to restart while it serves


def test_without_toto_installed_there_is_nothing_to_restart(tmp_path):
    chosen = build_forecaster("toto", worker_dir=tmp_path)
    assert not chosen.can_restart and chosen.try_restart() is False and chosen.model_label == "EWMA fallback"
    configured = build_forecaster("ewma")
    assert not configured.can_restart and configured.model_label == "EWMA"


async def test_the_server_retries_toto_until_it_is_back(monkeypatch):
    import asyncio

    from kavach import server

    tries = []

    def restart():
        tries.append(1)
        if len(tries) < 2:
            raise ForecasterUnavailable("busy")
        return Flaky()

    chosen = FallbackForecaster(None, EwmaForecaster(), reason="slow start", restart=restart)
    monkeypatch.setattr(server, "build_forecaster", lambda kind, timeout: chosen)

    class Watch:
        forecaster = None

        def set_forecaster(self, f):
            self.forecaster = f

    watch = Watch()
    task = asyncio.create_task(server.load_forecaster(watch, "toto", forecast_budget=30, retry_every=0.01))
    try:
        for _ in range(500):
            if chosen.primary_active:
                break
            await asyncio.sleep(0.01)
        assert watch.forecaster is chosen and chosen.primary_active and chosen.restarts == 1
    finally:
        task.cancel()
