"""Black-76 sanity checks and BTC-equivalent deltas."""

from decimal import Decimal

import pytest

from kavach.sims.catalog import BTCUSD, ETHUSD, default_catalog
from kavach.state.market import MarketView, black76_delta, black76_price, years_to_expiry

PRODUCTS = {p.symbol: p for p in default_catalog()}
PUT = PRODUCTS["P-BTC-112000-171025"]
NOW = 1_760_130_000.0  # 10 Oct 2025, 21:00 UTC; expiry 17 Oct 2025 12:00 UTC


def test_at_the_money_call_delta_is_just_above_half_and_put_call_delta_differ_by_one():
    call = black76_delta(forward=100.0, strike=100.0, years=0.25, vol=0.6, is_call=True)
    put = black76_delta(forward=100.0, strike=100.0, years=0.25, vol=0.6, is_call=False)
    assert 0.5 < call < 0.6
    assert call - put == pytest.approx(1.0)


def test_put_call_parity_for_undiscounted_black76():
    call = black76_price(forward=120.0, strike=112.0, years=0.02, vol=0.5, is_call=True)
    put = black76_price(forward=120.0, strike=112.0, years=0.02, vol=0.5, is_call=False)
    assert call - put == pytest.approx(120.0 - 112.0)


def test_intrinsic_values_at_expiry():
    assert black76_delta(forward=90.0, strike=100.0, years=0.0, vol=0.5, is_call=False) == -1.0
    assert black76_delta(forward=110.0, strike=100.0, years=0.0, vol=0.5, is_call=False) == 0.0
    assert black76_price(forward=110.0, strike=100.0, years=0.0, vol=0.5, is_call=True) == 10.0


def test_years_to_expiry():
    assert years_to_expiry(PUT.settlement_time, NOW) == pytest.approx(6.625 / 365.25, rel=1e-6)
    assert years_to_expiry(None, NOW) is None
    assert years_to_expiry("2000-01-01T00:00:00Z", NOW) == 0.0


def test_delta_greeks_are_preferred_and_black76_is_labelled_approximate():
    with_greeks = MarketView(now=NOW, marks={"BTCUSD": Decimal("120000")}, option_deltas={PUT.symbol: Decimal("-0.3")})
    assert with_greeks.option_delta(PUT) == (Decimal("-0.3"), False)
    modelled = MarketView(now=NOW, marks={"BTCUSD": Decimal("120000")}, mark_ivs={PUT.symbol: Decimal("0.5")})
    delta, approximate = modelled.option_delta(PUT)
    assert approximate and Decimal("-0.5") < delta < Decimal(0)


def test_unit_delta_in_btc_for_perps_options_and_alts():
    market = MarketView(
        now=NOW,
        marks={"BTCUSD": Decimal("120000"), "ETHUSD": Decimal("4000")},
        option_deltas={PUT.symbol: Decimal("-0.3")},
    )
    assert market.unit_delta_btc(BTCUSD) == Decimal("0.001")
    assert market.unit_delta_btc(PUT) == Decimal("-0.0003")
    # one ETHUSD contract is 0.01 ETH = 40 USD = 1/3000 BTC
    assert market.unit_delta_btc(ETHUSD) == pytest.approx(Decimal("0.01") * 4000 / 120000)
    assert MarketView(now=NOW).unit_delta_btc(ETHUSD) is None
