"""The calibration tool: telemetry from order records, scores, alarm rates and the plot."""

import numpy as np
import pytest

from kavach.lanes.records import OrderRecord
from kavach.tools.calibration import Rate, alarm_rate, fleet_scores, fleet_telemetry, plot
from kavach.watch.telemetry import FEATURES


def order(ts: float, size: int, delta_after: int, key: str = "k1") -> OrderRecord:
    return OrderRecord(
        ts=ts, key=key, event="place", symbol="BTCUSD", kind="perpetual_futures", underlying="BTC", side="buy",
        size=size, order_type="limit_order", leverage_x100=300, reduce_only=False, delta_before_milli=0,
        delta_after_milli=delta_after, days_to_expiry=None,
    )  # fmt: skip


def test_fleet_telemetry_bins_orders_by_minute():
    fleet = {"k1": [order(0, 100, 100), order(10, 300, 400), order(250, 50, 450)], "k2": [order(130, 10, -20, "k2")]}
    keys, data = fleet_telemetry(fleet, tick=60.0)
    assert keys == ["k1", "k2"] and data.shape == (2, len(FEATURES), 5)
    pace, size, delta = (data[:, FEATURES.index(f)] for f in ("pace_1m", "mean_size", "net_delta_btc"))
    assert pace[0].tolist() == [2, 0, 0, 0, 1]
    assert size[0].tolist() == [200, 200, 200, 200, 50]  # holds its last value while idle
    assert delta[0].tolist() == pytest.approx([0.4, 0.4, 0.4, 0.4, 0.45])
    assert size[1].tolist() == [0, 0, 10, 10, 10] and delta[1].tolist() == pytest.approx([0, 0, -0.02, -0.02, -0.02])


def test_steady_noise_scores_low_and_alarms_near_alpha():
    rng = np.random.default_rng(4)
    telemetry = np.zeros((3, len(FEATURES), 1500))
    telemetry[:, FEATURES.index("pace_1m")] = 10 + rng.normal(size=(3, 1500))
    scores = fleet_scores(telemetry)
    assert scores.shape == (3, 1500) and np.median(scores[:, 100:]) < 1
    for method in ("w1acas", "aci"):
        rate = alarm_rate(scores, method, 0.05, window=500)
        assert rate.ticks == 3 * (1500 - 30 - 20) and 0.02 <= rate.rate <= 0.08


def test_plot_writes_a_png(tmp_path):
    rates = [Rate(m, a, int(a * 1000), 1000) for a in (0.01, 0.05) for m in ("w1acas", "aci")]
    out = tmp_path / "calibration.png"
    plot(rates, out, keys=3, days=1.0)
    assert out.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_results_round_trip_and_replot(tmp_path):
    from kavach.tools.calibration import load, main, save, table

    rates = [Rate(m, a, int(a * 1000), 1000) for a in (0.01, 0.05) for m in ("w1acas", "aci")]
    results = tmp_path / "calibration.json"
    save(rates, results, keys=3, ticks=1440)
    assert load(results) == (rates, 3, 1440)
    assert table(rates)[1].split() == ["0.010", "0.0100", "0.0100", "1000"]
    out = tmp_path / "replot.png"
    assert main(["--replot", "--results", str(results), "--out", str(out)]) == 0
    assert out.read_bytes()[:4] == b"\x89PNG"
