"""The real Toto 2 worker end to end. Needs `uv sync --project forecast_worker`; run with `uv run pytest -m model`
(starting torch takes tens of seconds, so it is not part of the default run, and CI has no worker environment)."""

import numpy as np
import pytest

from kavach.watch.forecast import WORKER_DIR, TotoWorkerForecaster, _venv_python

pytestmark = [
    pytest.mark.model,
    pytest.mark.skipif(not _venv_python(WORKER_DIR).exists(), reason="forecast worker not installed"),
]


def test_the_real_worker_forecasts_a_sine_wave_from_any_context_length():
    toto = TotoWorkerForecaster(load_timeout=300)
    assert toto.start()["ready"] is True
    try:
        t = np.arange(100)  # not a multiple of Toto's 32-step patch: the worker pads it
        wave = 10 + 3 * np.sin(2 * np.pi * t / 30)
        context = np.stack([wave, 2 * wave])[None, :, :]  # one key, two features
        forecast = toto.forecast(context, horizon=5)
        truth = 10 + 3 * np.sin(2 * np.pi * np.arange(100, 105) / 30)
        assert forecast.p50.shape == (1, 2, 5) and forecast.model == "Datadog/Toto-2.0-4m"
        assert np.abs(forecast.p50[0, 0] - truth).mean() < 0.5
        assert (forecast.p10 <= forecast.p50).all() and (forecast.p50 <= forecast.p90).all()
    finally:
        toto.close()
