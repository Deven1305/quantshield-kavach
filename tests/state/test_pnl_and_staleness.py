"""P&L in rupees from fills and marks, IST day rollover, rolling rates, and the staleness guard."""

from decimal import Decimal

from kavach.sims.catalog import default_catalog
from kavach.state.cache import StateCache

PRODUCTS = {p.symbol: p for p in default_catalog()}


class Clock:
    def __init__(self, now: float = 1_760_130_000.0) -> None:  # 10 Oct 2025 21:00 UTC = 11 Oct 02:30 IST
        self.now = now

    def __call__(self) -> float:
        return self.now


def make(clock=None, **kwargs):
    return StateCache(clock=clock or Clock(), product_lookup=PRODUCTS.get, inr_per_usd=Decimal(85), **kwargs)


def test_realized_and_unrealized_pnl_in_rupees():
    cache = make()
    cache.apply_fill("riya", "BTCUSD", "sell", 100, Decimal("120000"))  # short 0.1 BTC
    cache.apply_fill("riya", "BTCUSD", "buy", 40, Decimal("121000"))  # closes 0.04 BTC at a 1,000 USD loss per BTC
    cache.set_mark("BTCUSD", Decimal("122000"))
    state = cache.snapshot("riya")
    assert state.realized_usd == Decimal("-40")  # 40 * 0.001 * -1000
    assert state.unrealized_usd == Decimal("-120")  # -60 * 0.001 * (122000 - 120000)
    assert state.day_pnl_inr == -13600  # (-40 - 120) * 85


def test_losses_are_floored_never_rounded_towards_zero():
    cache = make()
    cache.apply_fill("riya", "BTCUSD", "sell", 1, Decimal("120000"))
    cache.set_mark("BTCUSD", Decimal("120000.5"))  # -0.0005 USD * 85 = -0.0425 INR
    assert cache.snapshot("riya").day_pnl_inr == -1


def test_realized_pnl_resets_at_ist_midnight_but_positions_stay():
    clock = Clock(1_760_120_000.0)  # 10 Oct 2025 18:13 UTC = 23:43 IST
    cache = make(clock)
    cache.apply_fill("riya", "BTCUSD", "buy", 100, Decimal("120000"))
    cache.apply_fill("riya", "BTCUSD", "sell", 50, Decimal("119000"))
    assert cache.snapshot("riya").realized_usd == Decimal("-50")
    clock.now += 3600  # past IST midnight
    state = cache.snapshot("riya")
    assert state.realized_usd == 0
    assert state.positions["BTCUSD"].size == 50


def test_cancel_ratio_and_error_rate_use_a_five_minute_window():
    clock = Clock()
    cache = make(clock)
    for _ in range(10):
        cache.record_sent("riya")
    for _ in range(4):
        cache.record_cancel("riya")
    cache.record_error("riya")
    state = cache.snapshot("riya")
    assert (state.cancel_ratio, state.error_rate) == (0.4, 0.1)
    clock.now += 301
    assert cache.snapshot("riya").cancel_ratio == 0.0


def test_staleness_only_applies_with_a_feed():
    clock = Clock()
    assert not make(clock).snapshot("riya").stale  # dry run: no feed expected
    live = make(clock, require_feed=True, stale_after=3.0)
    assert live.snapshot("riya").stale  # nothing heard yet
    live.set_mark("BTCUSD", Decimal("120000"))
    assert not live.snapshot("riya").stale
    clock.now += 3.5
    assert live.snapshot("riya").stale
    live.mark_feed_alive()
    assert not live.snapshot("riya").stale


def test_non_positive_marks_and_ivs_are_ignored():
    cache = make()
    cache.set_mark("BTCUSD", Decimal(0))
    cache.set_option_greeks("C-BTC-130000-171025", mark_iv=Decimal("-0.37"))  # the docs sample carries one
    view = cache.market_view()
    assert "BTCUSD" not in view.marks
    assert "C-BTC-130000-171025" not in view.mark_ivs
