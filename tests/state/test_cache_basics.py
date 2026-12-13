"""Pace counts every order sent; fills move positions; the Phase 2 risk-reducing stub is conservative."""

from decimal import Decimal

from kavach.state.cache import StateCache
from kavach.state.risk import is_risk_reducing


class Clock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


def test_pace_is_a_rolling_sixty_second_count():
    clock = Clock()
    cache = StateCache(clock=clock)
    for _ in range(5):
        cache.record_sent("riya")
        clock.now += 10
    assert cache.snapshot("riya").pace_1m == 5
    clock.now += 21  # the first two sends are now older than 60 s
    assert cache.snapshot("riya").pace_1m == 3


def test_fills_open_grow_shrink_and_close_a_position():
    cache = StateCache(clock=Clock())
    cache.apply_fill("riya", "BTCUSD", "sell", 100, Decimal("60000"))
    cache.apply_fill("riya", "BTCUSD", "sell", 100, Decimal("62000"))
    position = cache.snapshot("riya").positions["BTCUSD"]
    assert (position.size, position.entry_price) == (-200, Decimal("61000"))
    cache.apply_fill("riya", "BTCUSD", "buy", 50, Decimal("59000"))
    assert cache.snapshot("riya").positions["BTCUSD"].size == -150
    cache.apply_fill("riya", "BTCUSD", "buy", 150, Decimal("59000"))
    assert "BTCUSD" not in cache.snapshot("riya").positions


def test_snapshot_is_a_frozen_copy():
    cache = StateCache(clock=Clock())
    snapshot = cache.snapshot("riya")
    cache.apply_fill("riya", "BTCUSD", "buy", 1, Decimal("60000"))
    assert snapshot.positions == {}


def test_order_ownership_is_remembered_for_fill_attribution():
    cache = StateCache(clock=Clock())
    cache.record_accepted("riya", "101")
    assert cache.owner_of("101") == "riya"
    assert cache.owner_of("999") is None


def test_stub_counts_only_reduce_only_closes_as_risk_reducing():
    cache = StateCache(clock=Clock())
    cache.apply_fill("riya", "BTCUSD", "sell", 100, Decimal("60000"))
    state = cache.snapshot("riya")
    assert is_risk_reducing(symbol="BTCUSD", side="buy", size=100, reduce_only=True, state=state)
    assert not is_risk_reducing(symbol="BTCUSD", side="buy", size=150, reduce_only=True, state=state)
    assert not is_risk_reducing(symbol="BTCUSD", side="buy", size=50, reduce_only=False, state=state)
    assert not is_risk_reducing(symbol="BTCUSD", side="sell", size=50, reduce_only=True, state=state)
    assert not is_risk_reducing(symbol="ETHUSD", side="buy", size=1, reduce_only=True, state=state)
