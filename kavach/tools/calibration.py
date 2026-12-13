"""Calibration of the drift watch: on the normal fleet, where no key drifts, how often does each detector alarm at each
alpha? A calibrated detector alarms at about alpha, or less.

    uv run python -m kavach.tools.calibration           # the table, docs/calibration.json and .png (an hour of CPU)
    uv run python -m kavach.tools.calibration --replot  # redraw the plot from docs/calibration.json

The fleet's modelled shadow week (53 keys, 7 days) becomes telemetry once a minute, scored exactly as the live
watcher scores (same features, floors, EWMA forecaster and score). The live watcher ticks once a second; on data with
no drift the false-alarm rate per tick does not depend on the tick length. All keys run in lockstep, one stream each,
and each alpha runs in its own process.
"""

from __future__ import annotations

import argparse
import json
import math
from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from kavach.config import REPO_ROOT
from kavach.lanes.records import OrderRecord
from kavach.sims.data.shadow_week import fleet_shadow_week
from kavach.watch.conformal import BAND_TO_SIGMA, W1ACAS, SlidingConformal
from kavach.watch.forecast import one_step_bands
from kavach.watch.telemetry import FEATURE_FLOORS, FEATURES

PLOT = REPO_ROOT / "docs" / "calibration.png"
RESULTS = REPO_ROOT / "docs" / "calibration.json"  # exact counts: the plot can be redrawn without the compute
ALPHAS = (0.001, 0.005, 0.01, 0.05)
WARMUP_TICKS = 30  # the live watcher's min_history
ACI_GAMMA = 0.005


def fleet_telemetry(fleet: Mapping[str, Sequence[OrderRecord]], *, tick: float = 60.0) -> tuple[list[str], np.ndarray]:
    """(keys, telemetry[key, feature, tick]) from order records: pace, mean size and net delta move; the shadow week
    has no cancels, errors or fills, so those features stay at zero."""
    keys = sorted(fleet)
    times = [r.ts for records in fleet.values() for r in records]
    start = math.floor(min(times) / tick) * tick
    ticks = math.floor((max(times) - start) / tick) + 1  # the bin of the last order is the last bin
    data = np.zeros((len(keys), len(FEATURES), ticks))
    pace, size, delta = FEATURES.index("pace_1m"), FEATURES.index("mean_size"), FEATURES.index("net_delta_btc")
    for k, key in enumerate(keys):
        records = sorted(fleet[key], key=lambda r: r.ts)
        if not records:
            continue
        idx = np.minimum(((np.array([r.ts for r in records]) - start) // tick).astype(int), ticks - 1)
        counts = np.bincount(idx, minlength=ticks).astype(float)
        sizes = np.bincount(idx, weights=[r.size for r in records], minlength=ticks)
        data[k, pace] = counts * (60.0 / tick)
        mean = np.divide(sizes, counts, out=np.full(ticks, np.nan), where=counts > 0)
        seen = np.maximum.accumulate(np.where(counts > 0, np.arange(ticks), -1))
        data[k, size] = np.where(seen >= 0, mean[np.maximum(seen, 0)], 0.0)  # holds its last value while idle
        last = np.full(ticks, -1)
        last[idx] = np.arange(len(records))  # sorted: the last order of each tick wins
        last = np.maximum.accumulate(last)
        after = np.array([r.delta_after_milli for r in records], dtype=float) / 1000.0
        data[k, delta] = np.where(last >= 0, after[np.maximum(last, 0)], 0.0)
    return keys, data


def fleet_scores(telemetry: np.ndarray, *, halflife: float = 60.0) -> np.ndarray:
    """scores[key, tick]: the largest per-feature deviation from the one-step EWMA band, in forecast-spread units."""
    p10, p50, p90 = one_step_bands(telemetry, halflife)
    scale = np.maximum((p90 - p10) * BAND_TO_SIGMA, FEATURE_FLOORS[None, :, None])
    terms = np.abs(telemetry - p50) / scale
    return np.nan_to_num(terms, nan=0.0).max(axis=1)


@dataclass(frozen=True)
class Rate:
    method: str
    alpha: float
    alarms: int
    ticks: int

    @property
    def rate(self) -> float:
        return self.alarms / self.ticks if self.ticks else math.nan


def alarm_rate(scores: np.ndarray, method: str, alpha: float, *, window: int = 5000) -> Rate:
    streams, ticks = scores.shape
    alarms = counted = 0
    if method == "w1acas":
        detector = W1ACAS(alpha, streams=streams, window=window)
        for t in range(WARMUP_TICKS, ticks):
            p = detector.update(scores[:, t])
            if p is not None:
                alarms += int((p < alpha).sum())
                counted += streams
    else:
        sliding = SlidingConformal(alpha, streams=streams, window=window)
        alpha_t = np.full(streams, alpha)
        for t in range(WARMUP_TICKS, ticks):
            p = sliding.update(scores[:, t])
            if p is not None:
                alarm = p < alpha_t
                alpha_t += ACI_GAMMA * (alpha - alarm)
                alarms += int(alarm.sum())
                counted += streams
    return Rate(method, alpha, alarms, counted)


def _job(args: tuple[np.ndarray, str, float, int]) -> Rate:
    scores, method, alpha, window = args
    return alarm_rate(scores, method, alpha, window=window)


def calibrate(scores: np.ndarray, alphas: Sequence[float], *, window: int = 5000, workers: int = 4) -> list[Rate]:
    jobs = [(scores, method, alpha, window) for alpha in alphas for method in ("w1acas", "aci")]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(_job, jobs))


def plot(rates: Sequence[Rate], path: Path, *, keys: int, days: float) -> None:
    """Observed against target alarm rate, log-log, with the calibrated line. Colours: the reference palette's first
    two categorical slots (validated: CVD separation 26.6; orange is under 3:1 on white, so both lines carry direct
    labels and different markers)."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    ink, muted, grid = "#191919", "#666666", "#e6e6e6"
    series = {"w1acas": ("W1-ACAS (the watch's default)", "#257de0", "o"), "aci": ("ACI", "#f47230", "s")}
    alphas = sorted({r.alpha for r in rates})
    fig, ax = plt.subplots(figsize=(7.2, 4.8), dpi=160)
    lo, hi = alphas[0] / 2, alphas[-1] * 2
    ax.plot([lo, hi], [lo, hi], linestyle="--", linewidth=1.5, color=muted, label="calibrated: rate = alpha")
    for method, (label, colour, marker) in series.items():
        points = sorted((r.alpha, max(r.rate, lo / 1.5)) for r in rates if r.method == method)
        xs, ys = zip(*points, strict=True)
        ax.plot(xs, ys, color=colour, linewidth=2, marker=marker, markersize=7, label=label)
        offset = (8, -4) if method == "w1acas" else (-30, 9)  # ACI sits on the reference line: label it above-left
        name = label.split(" (")[0]
        ax.annotate(name, (xs[-1], ys[-1]), xytext=offset, textcoords="offset points", color=ink, fontsize=9)
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_xlim(lo, hi * 1.8)
    ax.set_ylim(lo / 1.5, hi)
    ax.set_xlabel("target false-alarm rate alpha (per tick)", color=ink)
    ax.set_ylabel("observed alarm rate (per tick)", color=ink)
    fig.text(0.02, 0.965, "Drift watch calibration on the normal fleet", color=ink, fontsize=12, va="top")
    subtitle = (
        f"Modelled data: {keys} keys, {days:.1f} days, one tick a minute; on or under the dashed line is calibrated"
    )
    fig.text(0.02, 0.915, subtitle, color=muted, fontsize=8.5, va="top")
    ax.grid(True, which="major", color=grid, linewidth=0.8)
    ax.tick_params(colors=muted, labelsize=8.5)
    for spine in ax.spines.values():
        spine.set_color(grid)
    ax.legend(frameon=False, fontsize=8.5, labelcolor=ink, loc="upper left")
    fig.tight_layout(rect=(0, 0, 1, 0.88))
    fig.savefig(path, facecolor="white")
    plt.close(fig)


def save(rates: Sequence[Rate], path: Path, *, keys: int, ticks: int) -> None:
    rows = [{"method": r.method, "alpha": r.alpha, "alarms": r.alarms, "ticks": r.ticks} for r in rates]
    path.write_text(json.dumps({"keys": keys, "ticks": ticks, "rates": rows}, indent=2) + "\n", encoding="utf-8")


def load(path: Path) -> tuple[list[Rate], int, int]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return [Rate(**row) for row in data["rates"]], int(data["keys"]), int(data["ticks"])


def table(rates: Sequence[Rate]) -> list[str]:
    lines = [f"{'alpha':>7}  {'W1-ACAS':>9}  {'ACI':>9}  ticks scored"]
    for alpha in sorted({r.alpha for r in rates}):
        w1 = next(r for r in rates if r.alpha == alpha and r.method == "w1acas")
        aci = next(r for r in rates if r.alpha == alpha and r.method == "aci")
        lines.append(f"{alpha:>7.3f}  {w1.rate:>9.4f}  {aci.rate:>9.4f}  {w1.ticks}")
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Alarm rate per alpha on the normal fleet")
    parser.add_argument("--window", type=int, default=5000, help="W1-ACAS / ACI score window (the watcher's default)")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--out", type=Path, default=PLOT)
    parser.add_argument("--results", type=Path, default=RESULTS)
    parser.add_argument("--replot", action="store_true", help="redraw the plot from the saved results")
    args = parser.parse_args(argv)

    if args.replot:
        rates, keys, ticks = load(args.results)
    else:
        names, telemetry = fleet_telemetry(fleet_shadow_week())
        keys, ticks = len(names), telemetry.shape[-1]
        print(f"normal fleet: {keys} keys, {ticks} ticks ({ticks / 1440:.1f} days at one a minute)")
        rates = calibrate(fleet_scores(telemetry), ALPHAS, window=args.window, workers=args.workers)
        save(rates, args.results, keys=keys, ticks=ticks)
    print("\n".join(table(rates)))
    plot(rates, args.out, keys=keys, days=ticks / 1440)
    print(f"plot: {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
