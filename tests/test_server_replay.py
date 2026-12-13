"""KAVACH_VENUE=replay: the same gate on a replayed market, one clock for the whole stack."""

import asyncio

import httpx
import pytest
from pydantic import SecretStr

from kavach.config import Settings
from kavach.server import create_server_app
from kavach.venue.replay import ReplayVenue
from kavach.venue.replay_driver import REPLAY_START

RIYA = "riya-7f2a"


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)


async def test_orders_through_the_gate_fill_on_the_replay_and_reach_the_key(tmp_path):
    settings = Settings(
        _env_file=None,
        kavach_venue="replay",
        replay_speed=60,
        kavach_client_keys=SecretStr(f"{RIYA}:tok-riya"),
        kavach_admin_token=SecretStr("admin"),
        forecaster="ewma",
    )
    app = create_server_app(settings, db=tmp_path / "kavach.duckdb")
    async with app.router.lifespan_context(app):
        service = app.state.gateway
        assert isinstance(service.venue, ReplayVenue) and service.venue.name == "replay"
        assert service.venue.now() >= REPLAY_START  # the replayed clock, not the wall clock
        await asyncio.sleep(0.3)  # one driver tick: marks reach the state
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://kavach") as client:
            hedge = {"product_symbol": "BTCUSD", "size": 5, "side": "buy", "order_type": "market_order"}
            reply = await client.post("/v2/orders", json=hedge, headers={"kavach-key": "tok-riya"})
            # Riya's lane allows the perpetual only to hedge: with no position, a buy is not a hedge.
            assert reply.status_code == 403 and "HEDGE_ONLY_PRODUCT" in reply.json()["error"]["reasons"]
            put = {"product_symbol": "P-BTC-112000-171025", "size": 100, "side": "sell", "order_type": "market_order"}
            sold = await client.post("/v2/orders", json=put, headers={"kavach-key": "tok-riya"})
            assert sold.status_code == 200 and sold.json()["result"]["state"] == "closed"
        await asyncio.sleep(0.3)  # the next driver tick delivers the fill to the order's owner
        assert service.state.snapshot(RIYA).positions["P-BTC-112000-171025"].size == -100
