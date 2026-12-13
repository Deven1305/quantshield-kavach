"""The replay market: deterministic intra-minute paths over the real candles, and sane modelled option prices."""

import pytest

from kavach.sims.catalog import default_catalog
from kavach.sims.data.candles import load_candles
from kavach.venue.replay_market import Candle, IvPath, ReplayMarket, utc

PRODUCTS = default_catalog()
PUT, CALL = "P-BTC-112000-171025", "C-BTC-126000-171025"


@pytest.fixture(scope="module")
def market():
    return ReplayMarket.from_candles(load_candles("MARK:BTCUSD"), PRODUCTS)


def test_a_down_minute_visits_high_then_low_then_closes():
    c = Candle(0, open=100, high=104, low=90, close=95)
    assert [c.price_at(s) for s in (0, 20, 40, 60)] == [100, 104, 90, 95]
    assert c.price_at(30) == pytest.approx(97)
    up = Candle(0, open=100, high=110, low=98, close=108)
    assert [up.price_at(s) for s in (0, 20, 40, 60)] == [100, 98, 110, 108]


def test_the_crash_minute_is_in_the_path(market):
    low = min(market.price(utc("2025-10-10T21:20") + s) for s in range(60))
    assert low == pytest.approx(101_851.9, abs=1)
    assert market.minute_range(utc("2025-10-10T21:20:30")) > 3_000


def test_iv_path_is_flat_then_spikes_then_decays():
    iv = IvPath()
    assert iv.at(utc("2025-10-10T19:00")) == 0.45
    assert iv.at(utc("2025-10-10T21:20")) == pytest.approx(0.95)
    assert 0.45 < iv.at(utc("2025-10-10T21:00")) < 0.95
    assert iv.at(utc("2025-10-11T02:00")) == 0.65


def test_option_marks_and_deltas_are_sane(market):
    t = utc("2025-10-10T19:00")
    spot = market.price(t)
    put, call = market.mark(PUT, t), market.mark(CALL, t)
    assert 0 < put < 112_000 and 0 < call < spot  # out of the money, worth less than the strike or spot
    assert -1 < market.delta(PUT, t) < 0 < market.delta(CALL, t) < 1
    assert market.mark("BTCUSD", t) == spot and market.delta("BTCUSD", t) == 1.0
    # put-call parity for the same strike (undiscounted Black-76): C - P = F - K
    p112, c112 = market.mark(PUT, t), market.mark("C-BTC-112000-171025", t)
    assert c112 - p112 == pytest.approx(spot - 112_000, rel=1e-6)
    crash = utc("2025-10-10T21:20:40")
    assert market.mark(PUT, crash) > 112_000 - market.price(crash)  # deep in the money: at least intrinsic
    assert market.mark("NOPE", t) is None and market.delta("NOPE", t) is None


def test_closes_prime_the_stress_history(market):
    closes = market.closes(utc("2025-10-10T20:00"), utc("2025-10-10T20:03"))
    assert [ts for ts, _ in closes] == [utc("2025-10-10T20:01"), utc("2025-10-10T20:02"), utc("2025-10-10T20:03")]
