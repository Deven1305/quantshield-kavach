"""Toto 2 forecasts for the KAVACH drift watch, served over stdin and stdout, one JSON object per line.

This runs in its own environment (this folder's pyproject: torch, gluonts and pandas 2, which cannot share the main
environment's pandas 3). The watcher starts it through ``kavach.watch.forecast.TotoWorkerForecaster``; the main package
never imports torch.

Protocol
    start-up line  {"ready": true, "model": "...", "load_ms": 1234.5, "threads": 4}
    request        {"target": [series][features][time] (null for a missing value; any length), "horizon": 10}
    reply          {"p10": ..., "p50": ..., "p90": ..., "elapsed_ms": 12.3}, each [series][features][horizon]
    failure        {"error": "..."}

    uv sync --project forecast_worker                                        # once: CPU torch and Toto 2
    uv run --project forecast_worker python forecast_worker/toto_worker.py --check
"""

from __future__ import annotations

import argparse
import json
import sys
import time

import numpy as np
import torch
import torch.nn.functional as F
from toto2 import Toto2Model

# Toto 2 returns the quantiles 0.1, 0.2, ..., 0.9 on the first axis.
P10, P50, P90 = 0, 4, 8


def load(model_id: str, threads: int) -> Toto2Model:
    torch.set_num_threads(threads)
    model = Toto2Model.from_pretrained(model_id)
    model.eval()
    return model


def patch_size(model: Toto2Model) -> int:
    config = getattr(model, "config", None)
    value = config.get("patch_size") if isinstance(config, dict) else getattr(config, "patch_size", None)
    return int(value or 32)


@torch.inference_mode()
def forecast(model: Toto2Model, target: np.ndarray, horizon: int) -> dict[str, list]:
    values = torch.as_tensor(target, dtype=torch.float32)  # (series, features, time)
    mask = torch.isfinite(values)
    pad = (-values.shape[-1]) % patch_size(model)
    if pad:  # Toto reads whole patches: pad the oldest end with values masked out
        values = F.pad(values, (pad, 0))
        mask = F.pad(mask, (pad, 0), value=False)
    inputs = {
        "target": torch.nan_to_num(values),
        "target_mask": mask,
        # One id per series: the features of one key form one multivariate series.
        "series_ids": torch.zeros(values.shape[0], values.shape[1], dtype=torch.long),
    }
    quantiles = model.forecast(inputs, horizon=horizon, has_missing_values=not bool(mask.all()))
    q = torch.as_tensor(quantiles).float().numpy()  # (9, series, features, horizon)
    return {"p10": q[P10].tolist(), "p50": q[P50].tolist(), "p90": q[P90].tolist()}


def _check(model: Toto2Model, series: int, features: int, context: int, horizon: int, runs: int) -> dict:
    rng = np.random.default_rng(7)
    target = rng.normal(size=(series, features, context)).cumsum(axis=-1)
    forecast(model, target, horizon)  # warm-up
    timings = []
    for _ in range(runs):
        started = time.perf_counter()
        forecast(model, target, horizon)
        timings.append((time.perf_counter() - started) * 1000)
    return {
        "shape": [series, features, context],
        "horizon": horizon,
        "median_ms": round(float(np.median(timings)), 1),
        "max_ms": round(max(timings), 1),
    }


def serve(model: Toto2Model) -> None:
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            request = json.loads(line)
            target = np.array(request["target"], dtype=float)  # null becomes nan
            if target.ndim != 3:
                raise ValueError("target must be [series][features][time]")
            started = time.perf_counter()
            reply = forecast(model, target, int(request["horizon"]))
            reply["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 3)
        except Exception as exc:  # report and keep serving: the watcher falls back on its own
            reply = {"error": f"{type(exc).__name__}: {exc}"}
        sys.stdout.write(json.dumps(reply) + "\n")
        sys.stdout.flush()


def main() -> int:
    parser = argparse.ArgumentParser(description="Toto 2 forecast worker for the KAVACH drift watch")
    parser.add_argument("--model", default="Datadog/Toto-2.0-4m")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--check", action="store_true", help="load the model, time a batch like the watcher's, exit")
    parser.add_argument("--series", type=int, default=4)
    parser.add_argument("--features", type=int, default=6)
    parser.add_argument("--context", type=int, default=512)
    parser.add_argument("--horizon", type=int, default=10)
    args = parser.parse_args()

    started = time.perf_counter()
    model = load(args.model, args.threads)
    load_ms = round((time.perf_counter() - started) * 1000, 1)
    if args.check:
        timing = _check(model, args.series, args.features, args.context, args.horizon, runs=10)
        print(json.dumps({"model": args.model, "threads": args.threads, "load_ms": load_ms, **timing}))
        return 0
    sys.stdout.write(
        json.dumps({"ready": True, "model": args.model, "load_ms": load_ms, "threads": args.threads}) + "\n"
    )
    sys.stdout.flush()
    serve(model)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
