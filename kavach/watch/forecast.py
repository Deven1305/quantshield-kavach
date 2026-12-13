"""Forecasts for the drift watch: forecast(context, horizon) -> p10, p50, p90 per key and feature.

Two forecasters share one interface:
- ``EwmaForecaster``: EWMA mean and EWMA absolute deviation, always available, microseconds per call.
- ``TotoWorkerForecaster``: Datadog's Toto 2 (default ``Toto-2.0-4m``) in its own process (``forecast_worker/``), so its
  torch and pandas-2 stack never load into the server and a slow model can never stall the order path.

``FallbackForecaster`` serves Toto while it is healthy and switches to the EWMA, logging why, when Toto is not
installed, fails, or keeps missing its time budget. A broken model must never stop the watch.
"""

from __future__ import annotations

import json
import logging
import os
import queue
import subprocess
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import numpy as np
from scipy.signal import lfilter

from kavach.config import REPO_ROOT

log = logging.getLogger("kavach.watch.forecast")

WORKER_DIR = REPO_ROOT / "forecast_worker"
DEFAULT_TOTO_MODEL = "Datadog/Toto-2.0-4m"
Z90 = 1.2815515655446004  # standard normal 0.9 quantile
MAD_TO_SIGMA = 1.2533141373155003  # sqrt(pi / 2): sigma of a normal from its mean absolute deviation


@dataclass(frozen=True)
class Forecast:
    """Quantiles shaped (series, features, horizon); step 0 is the next tick."""

    p10: np.ndarray
    p50: np.ndarray
    p90: np.ndarray
    model: str
    elapsed_ms: float


class Forecaster(Protocol):
    name: str

    def forecast(self, context: np.ndarray, horizon: int) -> Forecast:
        """``context`` is (series, features, time), oldest first; NaN marks a missing value."""
        ...


class ForecasterUnavailable(RuntimeError):
    """The forecaster cannot start (not installed, failed to load)."""


class ForecasterError(RuntimeError):
    """One forecast failed (worker error, timeout, malformed reply)."""


def _forward_fill(x: np.ndarray) -> np.ndarray:
    """Carry the last finite value forward along time; values before the first finite one become 0."""
    finite = np.isfinite(x)
    if finite.all():
        return x
    idx = np.where(finite, np.arange(x.shape[-1]), 0)
    np.maximum.accumulate(idx, axis=-1, out=idx)
    filled = np.take_along_axis(np.where(finite, x, 0.0), idx, axis=-1)
    return np.where(finite.any(axis=-1, keepdims=True), filled, 0.0)


def _ewma(x: np.ndarray, weight: float) -> np.ndarray:
    """m_t = (1 - weight) m_{t-1} + weight x_t along the last axis, started at the first value."""
    zi = (1.0 - weight) * x[..., :1]
    smoothed, _ = lfilter([weight], [1.0, -(1.0 - weight)], x, axis=-1, zi=zi)
    return smoothed


def one_step_bands(series: np.ndarray, halflife: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """For every t, the EWMA band for ``series[..., t]`` made from ``series[..., :t]`` (NaN at t = 0): the formulas of
    ``EwmaForecaster`` for a whole history in one pass (the calibration tool scores months of ticks with it)."""
    x = _forward_fill(np.asarray(series, dtype=float))
    weight = 1.0 - 0.5 ** (1.0 / halflife)
    mean = _ewma(x, weight)
    center = np.full(x.shape, np.nan)
    center[..., 1:] = mean[..., :-1]
    mad = np.full(x.shape, np.nan)
    if x.shape[-1] > 1:
        mad[..., 1] = 0.0
    if x.shape[-1] > 2:
        mad[..., 2:] = _ewma(np.abs(x[..., 1:] - mean[..., :-1]), weight)[..., :-1]
    half_width = Z90 * MAD_TO_SIGMA * mad
    return center - half_width, center, center + half_width


class EwmaForecaster:
    name = "ewma"

    def __init__(self, halflife: float = 60.0, *, max_context: int | None = None) -> None:
        self.halflife = halflife
        self._weight = 1.0 - 0.5 ** (1.0 / halflife)
        # Older samples weigh under 0.1% after ten half-lives: no need to filter them.
        self.max_context = max_context or int(10 * halflife) + 1

    def forecast(self, context: np.ndarray, horizon: int) -> Forecast:
        started = time.perf_counter()
        x = _forward_fill(np.asarray(context, dtype=float)[..., -self.max_context :])
        mean = _ewma(x, self._weight)
        if x.shape[-1] > 1:
            deviation = np.abs(x[..., 1:] - mean[..., :-1])
            mad = _ewma(deviation, self._weight)[..., -1]
        else:
            mad = np.zeros(x.shape[:-1])
        center = mean[..., -1]
        half_width = Z90 * MAD_TO_SIGMA * mad
        steps = np.ones(horizon)
        return Forecast(
            p10=(center - half_width)[..., None] * steps,
            p50=center[..., None] * steps,
            p90=(center + half_width)[..., None] * steps,
            model=self.name,
            elapsed_ms=(time.perf_counter() - started) * 1000,
        )


def _venv_python(worker_dir: Path) -> Path:
    scripts = "Scripts" if os.name == "nt" else "bin"
    return worker_dir / ".venv" / scripts / ("python.exe" if os.name == "nt" else "python")


def _jsonable(context: np.ndarray) -> list:
    """Nested lists with ``None`` (JSON null) for missing values: strict JSON has no NaN."""
    values = context.astype(object)
    values[~np.isfinite(context)] = None
    return values.tolist()


class TotoWorkerForecaster:
    """A client for ``forecast_worker/toto_worker.py``: one JSON line out, one JSON line back."""

    name = "toto"

    def __init__(
        self,
        *,
        model_id: str = DEFAULT_TOTO_MODEL,
        worker_dir: Path = WORKER_DIR,
        command: list[str] | None = None,
        threads: int = 4,
        context: int = 512,
        timeout: float = 10.0,
        load_timeout: float = 120.0,
        popen: Callable[..., Any] = subprocess.Popen,
    ) -> None:
        self.model_id = model_id
        self._worker_dir = worker_dir
        self._command = command
        self._threads = threads
        self._context = context
        self._timeout = timeout
        self._load_timeout = load_timeout
        self._popen = popen
        self._proc: Any = None
        self._lines: queue.Queue[str | None] = queue.Queue()
        self._stderr: deque[str] = deque(maxlen=20)
        self._stderr_pump: threading.Thread | None = None
        self._lock = threading.Lock()

    def _default_command(self) -> list[str]:
        python = _venv_python(self._worker_dir)
        if not python.exists():
            raise ForecasterUnavailable("Toto worker not installed: run `uv sync --project forecast_worker` once")
        script = self._worker_dir / "toto_worker.py"
        return [str(python), "-W", "ignore", str(script), "--model", self.model_id, "--threads", str(self._threads)]

    def _pump(self, stream: Any, sink: Callable[[str], None], *, end: bool) -> None:
        for line in stream:
            sink(line)
        if end:
            self._lines.put(None)  # the worker closed its stdout: it has exited

    def _read(self, timeout: float) -> dict[str, Any]:
        try:
            line = self._lines.get(timeout=timeout)
        except queue.Empty as exc:
            raise ForecasterError(f"no reply from the Toto worker within {timeout:.0f} s") from exc
        if line is None:
            raise ForecasterError(f"the Toto worker exited ({self._exit_detail()})")
        try:
            return json.loads(line)
        except ValueError as exc:
            raise ForecasterError(f"unreadable reply from the Toto worker: {line[:200]!r}") from exc

    def _exit_detail(self) -> str:
        """The exit code and the last lines the worker wrote to stderr (read to the end first: it is a race)."""
        if self._stderr_pump is not None:
            self._stderr_pump.join(timeout=2)
        code = self._proc.poll() if self._proc is not None else None
        tail = " | ".join(line.strip() for line in self._stderr if line.strip())[-600:]
        return f"exit code {code}: {tail or 'no output'}"

    def start(self) -> dict[str, Any]:
        command = self._command or self._default_command()
        try:
            self._proc = self._popen(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
        except OSError as exc:
            raise ForecasterUnavailable(f"cannot start the Toto worker: {exc}") from exc
        threading.Thread(
            target=self._pump, args=(self._proc.stdout, self._lines.put), kwargs={"end": True}, daemon=True
        ).start()
        self._stderr_pump = threading.Thread(
            target=self._pump, args=(self._proc.stderr, self._stderr.append), kwargs={"end": False}, daemon=True
        )
        self._stderr_pump.start()
        try:
            ready = self._read(self._load_timeout)
        except ForecasterError as exc:
            self.close()
            raise ForecasterUnavailable(str(exc)) from exc
        if not ready.get("ready"):
            self.close()
            raise ForecasterUnavailable(f"the Toto worker did not start: {ready}")
        log.info("Toto worker ready: %s, loaded in %s ms", ready.get("model"), ready.get("load_ms"))
        return ready

    def forecast(self, context: np.ndarray, horizon: int) -> Forecast:
        if self._proc is None:
            raise ForecasterError("the Toto worker is not running")
        window = np.asarray(context, dtype=float)[..., -self._context :]
        with self._lock:  # one request in flight: replies come back in order
            started = time.perf_counter()
            try:
                self._proc.stdin.write(json.dumps({"target": _jsonable(window), "horizon": horizon}) + "\n")
                self._proc.stdin.flush()
                reply = self._read(self._timeout)
            except (ForecasterError, OSError) as exc:
                self.close()  # a late reply would be read as the answer to the next request: stop the worker
                raise ForecasterError(str(exc)) from exc
            elapsed = (time.perf_counter() - started) * 1000
        if "error" in reply:
            raise ForecasterError(f"Toto worker: {reply['error']}")
        quantiles = [np.asarray(reply[k], dtype=float) for k in ("p10", "p50", "p90")]
        expected = (*window.shape[:-1], horizon)
        if any(q.shape != expected for q in quantiles):
            raise ForecasterError(f"Toto worker replied with shape {quantiles[1].shape}, expected {expected}")
        return Forecast(*quantiles, model=self.model_id, elapsed_ms=elapsed)

    def close(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None:
            return
        try:
            proc.stdin.close()
            proc.wait(timeout=5)
        except Exception:  # a stuck worker is killed, whatever went wrong
            proc.kill()


class FallbackForecaster:
    """Toto while it is healthy, the EWMA otherwise."""

    def __init__(
        self,
        primary: Forecaster | None,
        fallback: EwmaForecaster,
        *,
        budget_ms: float = 2000.0,
        strikes: int = 3,
        reason: str = "",
    ) -> None:
        self._primary = primary
        self._fallback = fallback
        self._budget_ms = budget_ms
        self._strikes = strikes
        self._slow = 0
        self.reason = reason if primary is None else ""

    @property
    def name(self) -> str:
        return self._primary.name if self._primary is not None else self._fallback.name

    @property
    def primary_active(self) -> bool:
        return self._primary is not None

    def _disable(self, reason: str) -> None:
        log.warning("forecaster %s disabled, using the EWMA from now on: %s", self.name, reason)
        primary, self._primary = self._primary, None
        self.reason = reason
        close = getattr(primary, "close", None)
        if close is not None:
            close()

    def forecast(self, context: np.ndarray, horizon: int) -> Forecast:
        if self._primary is not None:
            try:
                result = self._primary.forecast(context, horizon)
            except Exception as exc:  # any model failure falls back: the watch must keep running
                self._disable(f"{type(exc).__name__}: {exc}")
            else:
                if result.elapsed_ms <= self._budget_ms:
                    self._slow = 0
                    return result
                self._slow += 1
                if self._slow >= self._strikes:
                    self._disable(f"{self._strikes} replies over the {self._budget_ms:.0f} ms budget")
                else:
                    return result
        return self._fallback.forecast(context, horizon)

    def close(self) -> None:
        close = getattr(self._primary, "close", None)
        if close is not None:
            close()


def build_forecaster(
    kind: str,
    *,
    model_id: str = DEFAULT_TOTO_MODEL,
    worker_dir: Path = WORKER_DIR,
    ewma_halflife: float = 60.0,
) -> FallbackForecaster:
    """The forecaster FORECASTER asks for; Toto falls back to the EWMA when it cannot start. Blocks while Toto loads,
    so call it off the event loop."""
    ewma = EwmaForecaster(ewma_halflife)
    if kind != "toto":
        return FallbackForecaster(None, ewma, reason="FORECASTER=ewma")
    toto = TotoWorkerForecaster(model_id=model_id, worker_dir=worker_dir)
    try:
        toto.start()
    except ForecasterUnavailable as exc:
        log.warning("Toto unavailable, using the EWMA: %s", exc)
        return FallbackForecaster(None, ewma, reason=str(exc))
    return FallbackForecaster(toto, ewma)
