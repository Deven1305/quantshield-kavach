"""Models parse Delta's JSON exactly; sizing helpers round in the safe direction."""

from decimal import Decimal

import pytest

from kavach.delta.models import (
    Fill,
    Order,
    Position,
    Product,
    Ticker,
    contracts_from_btc,
    round_to_tick,
    underlying_from_symbol,
)

BTCUSD = Product.from_api(
    {
        "id": 27,
        "symbol": "BTCUSD",
        "contract_type": "perpetual_futures",
        "contract_value": "0.001",
        "tick_size": "0.5",
        "underlying_asset": {"symbol": "USD"},  # the docs example carries the quote asset here
        "state": "live",
    }
)


def test_product_derives_the_underlying_when_the_api_gives_the_quote_asset():
    assert BTCUSD.underlying == "BTC"
    assert BTCUSD.is_perpetual and not BTCUSD.is_option
    assert BTCUSD.contract_value == Decimal("0.001")


@pytest.mark.parametrize(
    ("symbol", "underlying"),
    [
        ("BTCUSD", "BTC"),
        ("ETHUSD", "ETH"),
        ("C-BTC-90000-310125", "BTC"),
        ("P-ETH-3000-310125", "ETH"),
        ("BTCUSD_28Mar25", "BTC"),
    ],
)
def test_underlying_from_symbol(symbol, underlying):
    assert underlying_from_symbol(symbol) == underlying


def test_option_product_keeps_its_strike():
    option = Product.from_api(
        {
            "id": 9,
            "symbol": "P-BTC-100000-171226",
            "contract_type": "put_options",
            "contract_value": "0.001",
            "tick_size": "0.1",
            "strike_price": "100000",
            "underlying_asset": {"symbol": "BTC"},
        }
    )
    assert option.is_option
    assert option.strike_price == Decimal("100000")


def test_contracts_from_btc_rounds_down():
    assert contracts_from_btc(BTCUSD, Decimal("0.05")) == 50
    assert contracts_from_btc(BTCUSD, "0.0509") == 50
    assert contracts_from_btc(BTCUSD, 0.001) == 1


@pytest.mark.parametrize(
    ("price", "side", "expected"),
    [
        ("59000.3", "buy", "59000"),
        ("59000.3", "sell", "59000.5"),
        ("59000.3", None, "59000.5"),
        ("59000.2", None, "59000"),
        ("59000", "buy", "59000"),
        (41300.75, "buy", "41300.5"),
    ],
)
def test_round_to_tick_never_makes_an_order_more_aggressive(price, side, expected):
    assert round_to_tick(BTCUSD, price, side) == expected


def test_ticker_reads_greeks_and_falls_back_to_mid_iv():
    ticker = Ticker.from_api(
        {
            "symbol": "C-BTC-90000-310125",
            "mark_price": "1250.5",
            "spot_price": "88000",
            "greeks": {"delta": "0.25"},
            "quotes": {"best_bid": "1240", "best_ask": "1260", "bid_iv": "0.50", "ask_iv": "0.54"},
        }
    )
    assert ticker.delta == Decimal("0.25")
    assert ticker.mark_iv == Decimal("0.52")
    assert ticker.best_ask == Decimal("1260")


def test_order_position_and_fill_parse():
    order = Order.from_api(
        {
            "id": 5,
            "product_symbol": "BTCUSD",
            "side": "buy",
            "size": 3,
            "unfilled_size": 3,
            "order_type": "limit_order",
            "state": "open",
            "limit_price": "50000",
            "reduce_only": False,
            "client_order_id": "kv-1",
            "product_id": 27,
        }
    )
    assert (order.size, order.limit_price, order.client_order_id) == (3, Decimal("50000"), "kv-1")
    position = Position.from_api({"product_symbol": "BTCUSD", "size": -100, "entry_price": "60000.5", "product_id": 27})
    assert position.size == -100
    fill = Fill.from_api({"order_id": "5", "product_symbol": "BTCUSD", "side": "sell", "size": "2", "price": "60100"})
    assert (fill.size, fill.price) == (2, Decimal("60100"))
