"""The limiter spends Delta's weights, waits when the window is spent, and honours a 429 reset."""

import pytest

from kavach.delta.ratelimit import DEFAULT_BUDGET, RateLimiter, weight_for


class FakeClock:
    """Deterministic time: sleeping advances the clock instead of waiting."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


@pytest.mark.parametrize(
    ("method", "path", "weight"),
    [
        ("GET", "/v2/products", 3),
        ("GET", "/v2/tickers/BTCUSD", 3),
        ("GET", "/v2/l2orderbook/BTCUSD", 3),
        ("GET", "/v2/orders", 3),
        ("GET", "/v2/positions/margined", 3),
        ("GET", "/v2/history/candles", 3),
        ("POST", "/v2/orders", 5),
        ("PUT", "/v2/orders", 5),
        ("DELETE", "/v2/orders", 5),
        ("DELETE", "/v2/orders/all", 5),
        ("POST", "/v2/orders/batch", 25),
        ("GET", "/v2/orders/history", 10),
        ("GET", "/v2/fills", 10),
        ("POST", "/v2/heartbeat", 1),
        ("POST", "/v2/products/27/orders/leverage", 1),
    ],
)
def test_weights_follow_the_docs(method, path, weight):
    assert weight_for(method, path) == weight


async def test_spending_reduces_the_remaining_budget():
    clock = FakeClock()
    limiter = RateLimiter(clock=clock, sleep=clock.sleep)
    await limiter.acquire(5)
    await limiter.acquire(3)
    assert limiter.remaining == DEFAULT_BUDGET - 8
    assert clock.slept == []


async def test_waits_for_the_next_window_when_the_budget_is_spent():
    clock = FakeClock()
    limiter = RateLimiter(budget=10, window_seconds=300, clock=clock, sleep=clock.sleep)
    await limiter.acquire(5)
    clock.now += 100
    await limiter.acquire(5)
    await limiter.acquire(5)  # does not fit: waits until 300 s after the window started
    assert clock.slept == [pytest.approx(200)]
    assert limiter.remaining == 5


async def test_a_429_pauses_until_the_reset_time():
    clock = FakeClock()
    limiter = RateLimiter(clock=clock, sleep=clock.sleep)
    await limiter.acquire(5)
    limiter.pause_for_reset(1500)  # X-RATE-LIMIT-RESET is milliseconds
    await limiter.acquire(5)
    assert clock.slept == [pytest.approx(1.5)]
    assert limiter.remaining == DEFAULT_BUDGET - 5


async def test_weight_above_the_budget_is_an_error():
    limiter = RateLimiter(budget=10)
    with pytest.raises(ValueError):
        await limiter.acquire(11)
