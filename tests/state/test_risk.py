"""Truth table for the risk-reducing rule (build plan 6.3), and the projected net delta, with hand-checked numbers.

Market for every case: BTCUSD mark 120,000; Delta's greeks give the 112k put a delta of -0.30 and the 130k call 0.25.
Contract value is 0.001 BTC for perps and options, so 100 contracts of the perp are 0.1 BTC of delta.
"""

from decimal import Decimal

import pytest

from kavach.sims.catalog import BTCUSD, PEPEUSD, default_catalog
from kavach.state.cache import StateCache
from kavach.state.risk import (
    adds_short_option,
    can_assess,
    is_risk_reducing,
    projected_abs_net_delta_milli,
    shrinks_position,
)

PRODUCTS = {p.symbol: p for p in default_catalog()}
PUT = PRODUCTS["P-BTC-112000-171025"]
CALL = PRODUCTS["C-BTC-130000-171025"]
NOW = 1_760_130_000.0  # 10 Oct 2025, 21:00 UTC


def portfolio(*fills, marks=True):
    cache = StateCache(clock=lambda: NOW, product_lookup=PRODUCTS.get)
    if marks:
        cache.set_mark("BTCUSD", Decimal("120000"))
        cache.set_option_greeks(PUT.symbol, delta=Decimal("-0.30"))
        cache.set_option_greeks(CALL.symbol, delta=Decimal("0.25"))
    for symbol, side, size, price in fills:
        cache.apply_fill("riya", symbol, side, size, Decimal(price))
    return cache.snapshot("riya")


def reduces(state, product, side, size):
    return is_risk_reducing(product=product, side=side, size=size, state=state)


def test_net_delta_of_a_short_strangle_matches_hand_maths():
    state = portfolio((PUT.symbol, "sell", 200, "900"), (CALL.symbol, "sell", 200, "800"))
    # short 200 puts: -200 * 0.001 * -0.30 = +0.06 ; short 200 calls: -200 * 0.001 * 0.25 = -0.05
    assert state.net_delta_btc == Decimal("0.010")
    assert state.positions[PUT.symbol].delta_btc == Decimal("0.060")


@pytest.mark.parametrize(
    ("name", "fills", "order", "expected"),
    [
        ("close a long", [("BTCUSD", "buy", 100, "120000")], (BTCUSD, "sell", 100), True),
        ("add to a long", [("BTCUSD", "buy", 100, "120000")], (BTCUSD, "buy", 50), False),
        ("perp short hedging short-put delta", [(PUT.symbol, "sell", 200, "900")], (BTCUSD, "sell", 50), True),
        ("overshooting duplicate hedge", [(PUT.symbol, "sell", 200, "900")], (BTCUSD, "sell", 150), False),
        ("new short put even if it cuts delta", [("BTCUSD", "sell", 100, "120000")], (PUT, "sell", 100), False),
        ("buy back short puts", [(PUT.symbol, "sell", 200, "900")], (PUT, "buy", 100), True),
        ("flip through zero, smaller", [("BTCUSD", "buy", 100, "120000")], (BTCUSD, "sell", 150), True),
        ("flip through zero, larger", [("BTCUSD", "buy", 100, "120000")], (BTCUSD, "sell", 300), False),
        ("selling calls you hold long", [(CALL.symbol, "buy", 100, "800")], (CALL, "sell", 100), True),
    ],
)
def test_truth_table(name, fills, order, expected):
    product, side, size = order
    assert reduces(portfolio(*fills), product, side, size) is expected, name


def test_projected_net_delta_is_rounded_up_in_milli_btc():
    state = portfolio((PUT.symbol, "sell", 200, "900"))  # +0.06 BTC
    assert projected_abs_net_delta_milli(product=BTCUSD, side="buy", size=1, state=state) == 61
    assert projected_abs_net_delta_milli(product=BTCUSD, side="sell", size=150, state=state) == 90


def test_without_marks_nothing_counts_as_risk_reducing_except_shrinking_a_position():
    state = portfolio(("BTCUSD", "buy", 100, "120000"), marks=False)
    assert not can_assess(product=PUT, state=state)
    assert projected_abs_net_delta_milli(product=PUT, side="buy", size=1, state=state) is None
    assert not reduces(state, PUT, "buy", 10)
    assert reduces(state, BTCUSD, "sell", 100)  # rule 1 needs no prices


def test_alt_delta_is_converted_to_btc_with_prices():
    cache = StateCache(clock=lambda: NOW, product_lookup=PRODUCTS.get)
    cache.set_mark("BTCUSD", Decimal("120000"))
    cache.set_mark("PEPEUSD", Decimal("0.000012"))
    cache.apply_fill("riya", PEPEUSD.symbol, "sell", 1000, Decimal("0.000012"))
    # 1000 contracts * 100,000 PEPE * 0.000012 USD = 1,200 USD = 0.01 BTC short
    assert cache.snapshot("riya").net_delta_btc == Decimal("-0.01")


def test_helpers():
    state = portfolio((PUT.symbol, "sell", 200, "900"))
    assert shrinks_position(symbol=PUT.symbol, side="buy", size=200, state=state)
    assert not shrinks_position(symbol=PUT.symbol, side="buy", size=201, state=state)
    assert adds_short_option(product=CALL, side="sell", size=1, state=state)
    assert not adds_short_option(product=BTCUSD, side="sell", size=1, state=state)
    assert not reduces(state, BTCUSD, "hold", 1)
