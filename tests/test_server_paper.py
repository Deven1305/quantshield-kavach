"""KAVACH_VENUE=paper: the whole stack on Delta India's live public prices (mocked here: no network in tests)."""

import asyncio

import httpx
import pytest
import respx
from pydantic import SecretStr

from kavach.config import Settings
from kavach.server import build_state, choose_venue, create_server_app, publish_market
from kavach.venue.paper import PaperVenue

PUBLIC = "https://api.india.delta.exchange"


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)


def settings(**values) -> Settings:
    return Settings(
        _env_file=None,
        kavach_client_keys=SecretStr("fleet:tok-fleet"),
        kavach_admin_token=SecretStr("admin"),
        forecaster="ewma",
        kavach_venue="paper",
        **values,
    )


def mock_public(mark: float = 46_900.0):
    btc = {"id": 27, "symbol": "BTCUSD", "contract_type": "perpetual_futures", "contract_value": "0.001",
           "tick_size": "0.5", "underlying_asset": {"symbol": "BTC"}, "state": "live"}  # fmt: skip
    tick = {"symbol": "BTCUSD", "contract_type": "perpetual_futures", "underlying_asset_symbol": "BTC",
            "mark_price": str(mark), "quotes": {"best_bid": str(mark - 0.5), "best_ask": str(mark + 0.5)}}  # fmt: skip

    def ok(result):
        return httpx.Response(200, json={"success": True, "result": result})

    respx.get(f"{PUBLIC}/v2/products").mock(return_value=ok([btc]))
    tickers = respx.get(f"{PUBLIC}/v2/tickers").mock(return_value=ok([tick]))
    respx.get(f"{PUBLIC}/v2/history/candles").mock(return_value=ok([]))
    return tickers


def test_paper_venue_reads_production_prices_unsigned():
    venue = choose_venue(settings())
    assert isinstance(venue, PaperVenue) and venue.live.rest.base_url == PUBLIC and not venue.live.rest.can_sign


def test_paper_state_requires_a_feed_but_allows_missed_polls():
    from kavach.gateway.entities import EntityStore
    from kavach.sims.principals import DEMO_PRINCIPALS

    state = build_state(settings(), EntityStore(DEMO_PRINCIPALS, []), choose_venue(settings()))
    assert state.require_feed and state._stale_after == 8.0  # not scaled by the replay speed


@respx.mock
async def test_bots_trade_live_prices_through_the_gate(tmp_path):
    tickers = mock_public()
    app = create_server_app(settings(), db=tmp_path / "kavach.duckdb")
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://kavach") as client:
            assert (await client.get("/kavach/health")).json()["venue"] == "paper"
            assert tickers.called  # primed before serving
            ticker = (await client.get("/v2/tickers/BTCUSD", headers={"kavach-key": "tok-fleet"})).json()
            assert ticker["result"]["mark_price"] == "46900.0"
            order = {"product_symbol": "BTCUSD", "side": "buy", "size": 2, "order_type": "market_order"}
            reply = await client.post("/v2/orders", json=order, headers={"kavach-key": "tok-fleet"})
            assert reply.status_code == 200 and reply.json()["result"]["state"] == "closed"
            await asyncio.sleep(0.7)  # the paper driver delivers fills on its next step
            keys = {k["id"]: k for k in (await client.get("/kavach/keys", headers={"kavach-admin": "admin"})).json()}
            assert keys["fleet"]["positions"] == {"BTCUSD": 2}
            # the console's watchlist goes out on the event stream
            publisher = asyncio.create_task(publish_market(app.state.market, app.state.gateway, interval=0.01))
            await asyncio.sleep(0.05)
            publisher.cancel()
            history = app.state.gateway.bus.recent("market", limit=5)
            assert history and history[-1].data["quotes"][0]["symbol"] == "BTCUSD"
