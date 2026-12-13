"""Market stress on the real October 2025 mark prices: quiet on calm days, on through the crash."""

from datetime import UTC, datetime

import pytest

from kavach.sims.data.candles import load_candles
from kavach.watch.stress import DRAWDOWN, SPREAD_WIDE, VOL_SPIKE, StressConfig, StressDetector


def utc(text: str) -> float:
    return datetime.fromisoformat(text).replace(tzinfo=UTC).timestamp()


@pytest.fixture(scope="module")
def readings():
    marks = load_candles("MARK:BTCUSD")
    detector = StressDetector("BTCUSD")
    return [detector.update(float(t), float(c)) for t, c in zip(marks["time"], marks["close"], strict=True)]


def stressed_between(readings, start: str, end: str):
    lo, hi = utc(start), utc(end)
    return [r for r in readings if lo <= r.ts < hi and r.stressed]


@pytest.mark.parametrize("day", ["2025-10-08", "2025-10-09"])
def test_quiet_on_calm_days(readings, day):
    assert stressed_between(readings, f"{day}T00:00", f"{day}T23:59:59") == []


def test_on_through_the_crash(readings):
    crash = stressed_between(readings, "2025-10-10T20:30", "2025-10-10T22:30")
    first = crash[0]
    assert datetime.fromtimestamp(first.ts, UTC).strftime("%H:%M") == "20:52"  # 02:22 IST, before the fall's bottom
    assert first.flags == (VOL_SPIKE,)
    at_low = next(r for r in crash if r.ts == utc("2025-10-10T21:20"))
    assert set(at_low.flags) == {VOL_SPIKE, DRAWDOWN} and at_low.drawdown > 0.08
    minutes = {datetime.fromtimestamp(r.ts, UTC).strftime("%H:%M") for r in crash}
    # Two episodes: the first leg (20:52 to 20:58) and the main fall, on for every minute from 21:11 to 21:32.
    assert {f"20:{m}" for m in range(52, 59)} <= minutes
    assert {f"21:{m}" for m in range(11, 33)} <= minutes
    assert not {"21:02", "21:05", "21:08"} & minutes  # the lull between the legs


def test_no_volatility_z_until_the_baseline_is_long_enough():
    detector = StressDetector(config=StressConfig(min_baseline_minutes=120))
    readings = [detector.update(60.0 * i, 100.0 + (i % 7)) for i in range(100)]
    assert all(r.vol_z is None for r in readings)
    detector.seed((60.0 * i, 100.0 + (i % 7)) for i in range(100, 200))
    assert detector.update(60.0 * 200, 100.0).vol_z is not None


def test_drawdown_and_spread_flags():
    detector = StressDetector()
    for i in range(30):
        detector.update(60.0 * i, 100.0, spread=1.0)
    reading = detector.update(60.0 * 30, 94.0, spread=5.0)
    assert set(reading.flags) == {DRAWDOWN, SPREAD_WIDE}
    assert reading.drawdown == pytest.approx(0.06) and reading.spread_ratio == pytest.approx(5.0)
    assert reading.as_dict()["stressed"] is True


def test_ticks_inside_a_minute_update_the_same_close():
    detector = StressDetector()
    detector.update(0.0, 100.0)
    detector.update(30.0, 90.0)  # same minute: replaces the close, does not add a return
    assert detector.update(59.0, 100.0).drawdown == 0.0
