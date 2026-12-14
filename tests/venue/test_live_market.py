"""Live prices from Delta's public tickers: parsing, followed symbols, BTC-equivalent delta, and unsigned reads only."""

from decimal import Decimal

import httpx
import pytest
import respx

from kavach.delta.models import Product
from kavach.delta.rest import DeltaRest
from kavach.venue.live_market import PRODUCTION_SOURCE, LiveMarket, Quote, pick_products

BASE = "https://api.india.delta.exchange"


def perp(symbol, pid, underlying, cv="0.001"):
    return Product(
        id=pid, symbol=symbol, contract_type="perpetual_futures", contract_value=Decimal(cv),
        tick_size=Decimal("0.5"), underlying=underlying,
    )  # fmt: skip


def option(symbol, pid, expiry, kind="call_options"):
    return Product(
        id=pid, symbol=symbol, contract_type=kind, contract_value=Decimal("0.001"), tick_size=Decimal("0.1"),
        underlying="BTC", strike_price=Decimal("50000"), settlement_time=f"{expiry}T12:00:00Z",
    )  # fmt: skip


def ticker(symbol, mark, **extra):
    """A ticker in the shape Delta India sends (checked against GET /v2/tickers on 14 Dec 2026)."""
    return {
        "symbol": symbol,
        "contract_type": extra.pop("contract_type", "perpetual_futures"),
        "underlying_asset_symbol": extra.pop("underlying", "BTC"),
        "mark_price": str(mark),
        "spot_price": str(mark + 10),
        "close": mark - 5,
        "mark_change_24h": "-1.5155",
        "mark_high_24h": str(mark + 900),
        "mark_low_24h": str(mark - 300),
        "turnover_usd": 478971081.9,
        "oi_value_usd": "46329514.5",
        "funding_rate": "0.0065",
        "greeks": extra.pop("greeks", None),
        "quotes": {"best_bid": str(mark - 0.5), "best_ask": str(mark + 0.5), "mark_iv": extra.pop("iv", "-0.43")},
        "price_band": {"lower_limit": str(mark * 0.95), "upper_limit": str(mark * 1.05)},
        "tick_size": "0.500000000000000000",
        **extra,
    }


def test_a_ticker_becomes_a_quote_with_delta_percentages_kept():
    q = Quote.from_ticker(ticker("BTCUSD", 46911.5), now=100.0)
    assert q is not None and q.mark == 46911.5 and q.bid == 46911.0 and q.ask == 46912.0
    assert q.change_24h_pct == -1.5155 and q.funding_rate_pct == 0.0065 and q.volume_usd == 478971081.9
    assert q.band_low == pytest.approx(46911.5 * 0.95) and q.mark_iv is None  # a perpetual has no option IV
    assert q.tick == 0.5
    assert Quote.from_ticker({"symbol": "X", "mark_price": None}, 1.0) is None
    assert Quote.from_ticker({"symbol": "X", "mark_price": "nan"}, 1.0) is None


def test_option_quotes_keep_greeks_and_iv():
    item = ticker("C-BTC-50000-181226", 120.0, contract_type="call_options", greeks={"delta": "0.42"}, iv="0.81")
    q = Quote.from_ticker(item, now=1.0)
    assert q.delta == 0.42 and q.mark_iv == 0.81 and q.funding_rate_pct is None


def test_paper_trading_keeps_main_perps_and_the_nearest_expiries():
    products = [
        perp("BTCUSD", 27, "BTC"),
        perp("ETHUSD", 3136, "ETH", "0.01"),
        perp("SILVERUSD", 170344, "SILVER", "0.1"),
        *(option(f"C-BTC-50000-{d}", 900 + i, f"2026-12-{d}") for i, d in enumerate(("15", "16", "18", "25"))),
    ]
    chosen = {p.symbol for p in pick_products(iter(products))}  # a generator, as load_products passes
    assert {"BTCUSD", "ETHUSD"} <= chosen and "SILVERUSD" not in chosen
    assert {"C-BTC-50000-15", "C-BTC-50000-16", "C-BTC-50000-18"} <= chosen and "C-BTC-50000-25" not in chosen


def market(products=()):
    return LiveMarket(DeltaRest(BASE), source=PRODUCTION_SOURCE, products=products, clock=lambda: 1000.0)


def test_only_followed_symbols_are_kept_and_listeners_hear_them():
    m = market([perp("BTCUSD", 27, "BTC")])
    heard = []
    m.listeners.append(heard.append)
    m.apply([ticker("BTCUSD", 46000), ticker("DOGEUSD", 0.2, underlying="DOGE")])
    assert m.mark("BTCUSD") == 46000 and m.mark("DOGEUSD") is None
    assert [q.symbol for q in heard[0]] == ["BTCUSD"] and m.age() == 0.0


def test_delta_is_btc_equivalent_for_every_product():
    eth = perp("ETHUSD", 3136, "ETH", "0.01")
    call = option("C-BTC-50000-181226", 901, "2026-12-18")
    m = market([perp("BTCUSD", 27, "BTC"), eth, call])
    m.apply(
        [
            ticker("BTCUSD", 50000),
            ticker("ETHUSD", 2500, underlying="ETH"),
            ticker(call.symbol, 900, contract_type="call_options", greeks={"delta": "0.5"}, iv="0.8"),
        ]
    )
    assert m.delta("BTCUSD") == 1.0
    assert m.delta("ETHUSD") == pytest.approx(2500 / 50010)  # ETH in BTC, against BTC's spot index
    assert m.delta(call.symbol) == pytest.approx(0.5)
    assert m.price() == 50010.0 and m.iv() == 0.8


def test_the_minute_range_comes_from_recent_marks():
    m = market([perp("BTCUSD", 27, "BTC")])
    for now, mark in ((1000.0, 100.0), (1050.0, 130.0), (1100.0, 110.0)):
        m.apply([ticker("BTCUSD", mark)], now=now)
    assert m.minute_range() == pytest.approx(20.0)  # the mark at t=1000 is over a minute old


@respx.mock
async def test_polls_are_unsigned_public_reads():
    route = respx.get(f"{BASE}/v2/tickers").mock(
        return_value=httpx.Response(200, json={"success": True, "result": [ticker("BTCUSD", 46000)]})
    )
    m = market([perp("BTCUSD", 27, "BTC")])
    assert await m.refresh_perps() == 1
    request = route.calls.last.request
    assert "api-key" not in request.headers and "signature" not in request.headers
    assert request.headers["user-agent"].startswith("kavach")
    assert "contract_types=perpetual_futures" in str(request.url)
    snap = m.snapshot()
    assert snap["source"] == PRODUCTION_SOURCE and snap["quotes"][0]["symbol"] == "BTCUSD"
    await m.rest.aclose()


@respx.mock
async def test_products_are_loaded_from_the_public_product_list():
    raw = [
        {"id": 27, "symbol": "BTCUSD", "contract_type": "perpetual_futures", "contract_value": "0.001",
         "tick_size": "0.5", "underlying_asset": {"symbol": "BTC"}, "state": "live"},
        {"id": 170344, "symbol": "SILVERUSD", "contract_type": "perpetual_futures", "contract_value": "0.1",
         "tick_size": "0.01", "underlying_asset": {"symbol": "SILVER"}, "state": "live"},
    ]  # fmt: skip
    respx.get(f"{BASE}/v2/products").mock(return_value=httpx.Response(200, json={"success": True, "result": raw}))
    m = market()
    chosen = await m.load_products()
    assert [p.symbol for p in chosen] == ["BTCUSD"] and m.products["BTCUSD"].id == 27
    await m.rest.aclose()


async def test_options_are_polled_only_after_good_perpetual_polls():
    m = LiveMarket(DeltaRest(BASE), source="test", perp_every=1.0, option_every=3.0)
    calls = []

    async def perps():
        calls.append("perps")
        if len(calls) > 3:
            raise TimeoutError

    async def options():
        calls.append("options")

    m.refresh_perps, m.refresh_options = perps, options
    await m.poll_once(0)
    await m.poll_once(1)
    assert calls == ["perps", "options", "perps"]  # every third step
    with pytest.raises(TimeoutError):
        await m.poll_once(3)
    assert calls[-1] == "perps"  # the perpetual poll failed, so no option poll refreshed the feed
    await m.rest.aclose()
