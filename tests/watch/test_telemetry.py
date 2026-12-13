"""Telemetry vectors come straight from the state cache and decision events, one per key per tick."""

from decimal import Decimal

import numpy as np
import pytest

from kavach.sims.catalog import default_catalog
from kavach.state.cache import StateCache
from kavach.watch.telemetry import FEATURES, TelemetryRing, TelemetrySampler

PRODUCTS = {p.symbol: p for p in default_catalog()}
T0 = 1_760_129_000.0


class Clock:
    def __init__(self, now: float = T0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def test_ring_wraps_and_reads_oldest_first():
    ring = TelemetryRing(capacity=3, width=2)
    assert ring.latest() is None and len(ring) == 0
    for i in range(5):
        ring.append(float(i), np.array([i, -i]))
    times, values = ring.window()
    assert times.tolist() == [2.0, 3.0, 4.0] and values[:, 0].tolist() == [2, 3, 4]
    assert ring.window(2)[0].tolist() == [3.0, 4.0]
    assert ring.latest().tolist() == [4.0, -4.0] and len(ring) == 3


def test_sampler_reads_every_feature_from_state_and_decisions():
    clock = Clock()
    state = StateCache(clock=clock, product_lookup=PRODUCTS.get, inr_per_usd=Decimal(85))
    sampler = TelemetrySampler(state, inr_per_usd=85.0)
    state.apply_fill("riya", "BTCUSD", "buy", 100, Decimal("100000"))  # long 0.1 BTC
    for i, mark in enumerate(("100000", "100100", "100200")):  # +10 USD a minute = +850 INR a minute
        clock.now = T0 + 60 * i
        state.set_mark("BTCUSD", Decimal(mark))
        sampler.sample(clock.now)
    for size in (100, 200, 300):
        state.record_sent("riya")
        sampler.observe_decision({"ts": clock.now, "principal": "riya", "action": "PlaceOrder", "size": size})
    sampler.observe_decision({"ts": clock.now, "principal": "riya", "action": "CancelOrder", "size": 999})
    state.record_cancel("riya")
    state.record_error("riya")
    vector = dict(zip(FEATURES, sampler.sample(clock.now)["riya"], strict=True))
    assert vector["pace_1m"] == 3
    assert vector["cancel_ratio"] == pytest.approx(1 / 3) and vector["error_rate"] == pytest.approx(1 / 3)
    assert vector["mean_size"] == 200  # the cancel's size is not an order size
    assert vector["net_delta_btc"] == pytest.approx(0.1)
    assert vector["upnl_slope_inr_min"] == pytest.approx(850, rel=0.05)
    assert len(sampler.ring("riya")) == 4 and sampler.keys() == ["riya"]


def test_mean_size_uses_the_last_minute_and_holds_while_idle():
    clock = Clock()
    sampler = TelemetrySampler(StateCache(clock=clock), size_window=60)
    mean = lambda now: dict(zip(FEATURES, sampler.sample(now)["agent"], strict=True))["mean_size"]  # noqa: E731
    sampler.observe_decision({"ts": T0, "principal": "agent", "action": "PlaceOrder", "size": 50})
    assert mean(T0 + 30) == 50
    sampler.observe_decision({"ts": T0 + 40, "principal": "agent", "action": "PlaceOrder", "size": 150})
    assert mean(T0 + 45) == 100
    assert mean(T0 + 70) == 150  # the first order left the window
    assert mean(T0 + 500) == 150  # idle: the last typical size holds


def test_the_sampler_can_watch_a_chosen_set_of_keys():
    clock = Clock()
    state = StateCache(clock=clock)
    for key in ("riya", "fleet-01", "fleet-02"):
        state.record_sent(key)
    sampler = TelemetrySampler(state)
    assert set(sampler.sample(T0, only=frozenset({"riya"}))) == {"riya"}
    assert set(sampler.sample(T0 + 1)) == {"riya", "fleet-01", "fleet-02"}
