"""The drift watcher: every second, per key, telemetry -> forecast -> conformal p-value, plus market stress.

It runs inside the server process (``kavach/server.py`` starts it), outside the gateway package: it reads the state
cache and the gateway's decision events and publishes ``watch`` events. It never decides an order; the ladder turns
its events into lane modes that the gate reads (no model in the order path).

Each tick is scored against the forecast issued on an earlier tick, never against one that saw the value. The EWMA
forecasts every tick; Toto, when it runs, forecasts every few ticks for the next several, off the event loop, and its
forecast is used for the ticks it covers.

    uv run python -m kavach.watch.run      # offline: stress episodes in the October 2025 crash candles
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import numpy as np

from kavach.gateway.bus import EventBus
from kavach.state.cache import StateCache
from kavach.watch.conformal import DriftDetector, Method, score
from kavach.watch.forecast import EwmaForecaster, FallbackForecaster, Forecast
from kavach.watch.log import WatchLog
from kavach.watch.stress import StressDetector, StressReading
from kavach.watch.telemetry import FEATURE_FLOORS, FEATURES, TelemetrySampler

log = logging.getLogger("kavach.watch")

LOG_FLUSH_SECONDS = 2.0


@dataclass(frozen=True)
class WatchConfig:
    alpha: float = 0.01  # the owner's false-alarm budget per tick
    method: Method = "w1acas"
    window: int = 5000
    sample_seconds: float = 1.0
    ewma_halflife: float = 60.0
    min_history: int = 30  # ticks of telemetry before a key is forecast
    toto_every: int = 5  # ticks between Toto forecasts
    toto_min_history: int = 64  # two of Toto's 32-step patches
    toto_horizon: int = 10
    toto_context: int = 512
    stress_symbol: str = "BTCUSD"
    keys: frozenset[str] | None = None  # watch only these keys (None: every key in the state)


def _slice(forecast: Forecast, row: int, step: int) -> Forecast:
    pick = (slice(row, row + 1), slice(None), slice(step, step + 1))
    return Forecast(forecast.p10[pick], forecast.p50[pick], forecast.p90[pick], forecast.model, forecast.elapsed_ms)


class Watcher:
    def __init__(
        self,
        state: StateCache,
        bus: EventBus,
        *,
        clock: Callable[[], float] = time.time,
        config: WatchConfig | None = None,
        forecaster: FallbackForecaster | None = None,
        watch_log: WatchLog | None = None,
        inr_per_usd: float = 85.0,
        alphas: Mapping[str, float] | None = None,
    ) -> None:
        self.config = cfg = config or WatchConfig()
        self._state = state
        self._bus = bus
        self._clock = clock
        self._log = watch_log
        self._alphas = dict(alphas or {})
        self.sampler = TelemetrySampler(state, inr_per_usd=inr_per_usd)
        self.stress = StressDetector(cfg.stress_symbol)
        self._ewma = EwmaForecaster(cfg.ewma_halflife)
        self.forecaster = forecaster
        self._detectors: dict[str, DriftDetector] = {}
        self._next: dict[str, Forecast] = {}  # the EWMA forecast for each key's next tick
        self._toto: tuple[float, list[str], Forecast] | None = None  # issued at, keys (rows), forecast
        self._toto_task: asyncio.Task[None] | None = None
        self._ticks = 0
        self.latest: dict[str, dict[str, Any]] = {}
        self.latest_stress: StressReading | None = None
        self.last_tick_monotonic: float | None = None

    # ------------------------------------------------------------------ configuration

    def alpha_for(self, key: str) -> float:
        return self._alphas.get(key, self.config.alpha)

    def set_alpha(self, key: str, alpha: float) -> None:
        """A new false-alarm budget for one key; its detector starts calibrating again."""
        if not 0 < alpha < 0.5:
            raise ValueError("alpha must be between 0 and 0.5")
        self._alphas[key] = alpha
        self._detectors.pop(key, None)

    def set_forecaster(self, forecaster: FallbackForecaster) -> None:
        self.forecaster = forecaster

    def reset_drift(self) -> None:
        """Start every key's drift detector afresh (the demo reset): each recalibrates on fresh scores, so no alarm
        carries over from the last visitor's mistakes. Telemetry history stays, so forecasts stay sensible."""
        self._detectors.clear()
        self._next.clear()
        self._toto = None
        self.latest.clear()

    def seed_stress(self, closes: Iterable[tuple[float, float]]) -> None:
        """Replace the stress detector with one primed on history (minute closes before now), in one assignment, so
        old timestamps never interleave with live ticks."""
        primed = StressDetector(self.config.stress_symbol, self.stress.config)
        primed.seed(closes)
        self.stress = primed

    def status(self) -> dict[str, Any]:
        f = self.forecaster
        return {
            "alpha": self.config.alpha,
            "method": self.config.method,
            "forecaster": f.name if f is not None else "ewma",
            "toto_active": bool(f is not None and f.primary_active),
            "forecaster_note": f.reason if f is not None else "",
            "forecaster_model": f.model_label if f is not None else "EWMA (Toto loading)",
            "toto_restarts": f.restarts if f is not None else 0,
            "keys": sorted(self.latest),
            "stress": self.latest_stress.as_dict() if self.latest_stress else None,
        }

    # ------------------------------------------------------------------ one tick

    def _detector(self, key: str) -> DriftDetector:
        if key not in self._detectors:
            cfg = self.config
            self._detectors[key] = DriftDetector(self.alpha_for(key), cfg.method, window=cfg.window)
        return self._detectors[key]

    def _toto_for(self, key: str, now: float) -> Forecast | None:
        toto = self._toto  # read once: the event loop may replace it while this runs in the worker thread
        if toto is None:
            return None
        issued, keys, forecast = toto
        if key not in keys:
            return None
        step = round((now - issued) / self.config.sample_seconds) - 1
        if not 0 <= step < forecast.p50.shape[-1]:
            return None
        return _slice(forecast, keys.index(key), step)

    def _stress_tick(self, now: float) -> StressReading | None:
        mark = self._state.market_view().mark(self.config.stress_symbol)
        if mark is None:
            return self.latest_stress
        self.latest_stress = self.stress.update(now, float(mark))
        return self.latest_stress

    def healthy(self, max_age_seconds: float = 10.0) -> bool:
        """Ticked recently (the heartbeat keeper acknowledges Delta only while this holds)."""
        last = self.last_tick_monotonic
        return last is not None and time.monotonic() - last < max_age_seconds

    def _observe(self, now: float) -> tuple[dict[str, np.ndarray], StressReading | None]:
        """Reads of the state cache: on the event loop thread, where the gateway writes it."""
        self._ticks += 1
        self.last_tick_monotonic = time.monotonic()
        return self.sampler.sample(now, only=self.config.keys), self._stress_tick(now)

    def _score(self, now: float, vectors: dict[str, np.ndarray], stress: StressReading | None) -> list[dict[str, Any]]:
        """The numpy work (scores, detectors, next forecasts) on data the watcher owns: safe off the event loop."""
        events = []
        for key, observed in vectors.items():
            forecast = self._toto_for(key, now) or self._next.get(key)
            event: dict[str, Any] = {
                "key": key,
                "ts": now,
                "alpha": self.alpha_for(key),
                "method": self.config.method,
                "stress": stress.as_dict() if stress else None,
            }
            if forecast is None:
                event.update(p_value=None, threshold=self.alpha_for(key), alarm=False, calibrating=True)
                event.update(forecaster=None, score=None, top_feature=None, features=None)
            else:
                value, terms = score(observed[None, :], forecast, FEATURE_FLOORS)
                reading = self._detector(key).update(float(value[0]))
                event.update(
                    p_value=reading.p_value,
                    threshold=reading.threshold,
                    alarm=reading.alarm,
                    calibrating=reading.p_value is None,
                    forecaster=forecast.model,
                    score=round(float(value[0]), 4),
                    top_feature=FEATURES[int(np.argmax(terms[0]))],
                    features={
                        name: {
                            "value": round(float(observed[i]), 6),
                            "p10": round(float(forecast.p10[0, i, 0]), 6),
                            "p50": round(float(forecast.p50[0, i, 0]), 6),
                            "p90": round(float(forecast.p90[0, i, 0]), 6),
                            "term": round(float(terms[0, i]), 4),
                        }
                        for i, name in enumerate(FEATURES)
                    },
                )
            events.append(event)
        self._issue_ewma()
        if self._log is not None:
            self._log.record(events, vectors)
        return events

    def _emit(self, events: list[dict[str, Any]]) -> None:
        """Publish on the bus: on the event loop thread, where its subscribers' queues live."""
        for event in events:
            self.latest[event["key"]] = event
            self._bus.publish("watch", event)

    def tick(self, now: float | None = None) -> list[dict[str, Any]]:
        """One whole tick on the calling thread (tests and replays)."""
        now = self._clock() if now is None else now
        vectors, stress = self._observe(now)
        events = self._score(now, vectors, stress)
        self._emit(events)
        return events

    async def tick_async(self) -> list[dict[str, Any]]:
        """One tick for the server: state reads and publishing on the loop, the numpy work in a worker thread, so
        an order arriving mid-tick never waits behind the watch."""
        now = self._clock()
        vectors, stress = self._observe(now)
        events = await asyncio.to_thread(self._score, now, vectors, stress)
        self._emit(events)
        return events

    def _issue_ewma(self) -> None:
        for key in self.sampler.keys():
            ring = self.sampler.ring(key)
            if len(ring) >= self.config.min_history:
                _, values = ring.window(self._ewma.max_context)
                self._next[key] = self._ewma.forecast(values.T[None, :, :], horizon=1)

    # ------------------------------------------------------------------ Toto, off the event loop

    def _toto_batch(self) -> tuple[list[str], np.ndarray] | None:
        keys = [k for k in self.sampler.keys() if len(self.sampler.ring(k)) >= self.config.toto_min_history]
        if not keys:
            return None
        length = min(self.config.toto_context, *(len(self.sampler.ring(k)) for k in keys))
        context = np.stack([self.sampler.ring(k).window(length)[1].T for k in keys])  # (keys, features, time)
        return keys, context

    async def _run_toto(self, issued: float, keys: list[str], context: np.ndarray) -> None:
        forecaster = self.forecaster
        if forecaster is None:
            return
        forecast = await asyncio.to_thread(forecaster.forecast, context, self.config.toto_horizon)
        if forecaster.primary_active and forecast.model != "ewma":
            self._toto = (issued, keys, forecast)
        else:
            self._toto = None  # Toto fell back: the per-tick EWMA covers every key

    def maybe_launch_toto(self, now: float) -> None:
        f = self.forecaster
        if f is None or not f.primary_active or self._ticks % self.config.toto_every:
            return
        if self._toto_task is not None and not self._toto_task.done():
            return  # the previous Toto call is still running
        batch = self._toto_batch()
        if batch is not None:
            self._toto_task = asyncio.create_task(self._run_toto(now, *batch))

    # ------------------------------------------------------------------ the loop

    async def _follow_decisions(self) -> None:
        async with contextlib.aclosing(self._bus.subscribe()) as feed:
            async for event in feed:
                if event is not None and event.topic == "decision":
                    self.sampler.observe_decision(event.data)

    async def run(self, *, speed: float = 1.0) -> None:
        """Tick forever (``speed`` > 1 when a replay clock runs faster than real time)."""
        follower = asyncio.create_task(self._follow_decisions())
        last_flush = time.monotonic()
        try:
            while True:
                try:
                    await self.tick_async()
                    self.maybe_launch_toto(self._clock())
                except Exception:  # one bad tick must not stop the watch
                    log.exception("watch tick failed")
                if self._log is not None and time.monotonic() - last_flush >= LOG_FLUSH_SECONDS:
                    last_flush = time.monotonic()
                    try:
                        await asyncio.to_thread(self._log.flush)
                    except Exception:
                        log.exception("watch log flush failed")
                await asyncio.sleep(self.config.sample_seconds / speed)
        finally:
            follower.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await follower
            if self._toto_task is not None:
                self._toto_task.cancel()


def _stress_report() -> list[str]:
    from kavach.sims.data.candles import load_candles

    marks = load_candles("MARK:BTCUSD")
    detector = StressDetector("BTCUSD")
    lines, start, flags = [], None, set()
    for t, close in zip(marks["time"], marks["close"], strict=True):
        reading = detector.update(float(t), float(close))
        if reading.stressed and start is None:
            start, flags = reading.ts, set(reading.flags)
        elif reading.stressed:
            flags |= set(reading.flags)
        elif start is not None:
            span = (reading.ts - start) / 60
            begin = datetime.fromtimestamp(start, UTC).strftime("%d %b %H:%M UTC")
            lines.append(f"stress {begin} for {span:.0f} min: {', '.join(sorted(flags))}")
            start = None
    return lines


def main() -> int:
    print("Stress episodes in the October 2025 candles (MARK:BTCUSD, 1 minute):")
    for line in _stress_report():
        print("  " + line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
