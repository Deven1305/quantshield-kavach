"""The composed server: venue choice, start-up and shutdown, and the test bot against a dry-run gateway."""

import asyncio
import contextlib

import httpx
import pytest
from pydantic import SecretStr

from kavach.config import Settings
from kavach.gateway.app import create_app
from kavach.gateway.entities import EntityStore
from kavach.server import (
    build_service,
    build_state,
    choose_venue,
    make_lifespan,
    metrics_event,
    publish_state,
    token_map,
)
from kavach.sims.bots.test_bot import run
from kavach.sims.catalog import default_catalog
from kavach.sims.principals import DEMO_PRINCIPALS
from kavach.venue.delta_testnet import DeltaTestnetVenue
from kavach.venue.dryrun import DryRunVenue

KEYS = "riya-7f2a:tok-riya,agent-01:tok-agent,fleet:tok-fleet"


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)


def settings(**values) -> Settings:
    values.setdefault("forecaster", "ewma")  # tests never start the Toto worker
    return Settings(_env_file=None, kavach_client_keys=SecretStr(KEYS), **values)


def test_auto_venue_is_dry_run_without_keys_and_testnet_with_them():
    assert isinstance(choose_venue(settings()), DryRunVenue)
    keyed = settings(delta_api_key=SecretStr("k"), delta_api_secret=SecretStr("s"))
    assert isinstance(choose_venue(keyed), DeltaTestnetVenue)


def test_testnet_venue_refuses_to_start_without_keys():
    with pytest.raises(RuntimeError, match="DELTA_API_KEY"):
        choose_venue(settings(kavach_venue="testnet"))


def test_token_map_inverts_client_keys():
    assert token_map(settings()) == {"tok-riya": "riya-7f2a", "tok-agent": "agent-01", "tok-fleet": "fleet"}


async def test_test_bot_against_a_dry_run_gateway(tmp_path):
    app = create_app()
    lifespan = make_lifespan(settings(kavach_admin_token=SecretStr("admin")), db=tmp_path / "kavach.duckdb")
    async with lifespan(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://kavach") as client:
            outcomes = await run(client, {"fleet": "tok-fleet", "riya-7f2a": "tok-riya"})
            health = (await client.get("/kavach/health")).json()
    statuses = [o.status for o in outcomes]
    assert health["ok"] is True and health["venue"] == "dry-run" and health["started_at"] > 0
    assert statuses[:5] == [200, 403, 403, 403, 202]
    assert "SIZE_ABOVE_LANE" in outcomes[1].detail
    assert "SYMBOL_NOT_IN_LANE" in outcomes[2].detail
    assert "LEVERAGE_ABOVE_LANE" in outcomes[3].detail
    assert outcomes[5].label.startswith("cancel order") and outcomes[5].status == 200
    assert (tmp_path / "kavach.duckdb").exists()


def test_only_a_live_venue_requires_a_fresh_feed():
    store = EntityStore(DEMO_PRINCIPALS, default_catalog())
    dry = build_state(settings(), store, choose_venue(settings()))
    keyed = settings(delta_api_key=SecretStr("k"), delta_api_secret=SecretStr("s"))
    live = build_state(keyed, store, choose_venue(keyed))
    assert (dry.require_feed, live.require_feed) == (False, True)


async def test_state_and_metrics_are_published_every_tick(tmp_path):
    app = create_app()
    async with make_lifespan(settings(), db=tmp_path / "k.duckdb")(app):
        service = app.state.gateway
        task = asyncio.create_task(publish_state(service, interval=0.01))
        await asyncio.sleep(0.05)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        state = service.bus.recent("state")[-1].data
        assert {p["principal"] for p in state["principals"]} >= {"riya-7f2a", "agent-01"}
        assert "rate_limit" not in service.bus.recent("metrics")[-1].data  # a dry run spends no Delta budget


async def test_metrics_carry_the_delta_budget_left_on_testnet():
    venue = choose_venue(settings(delta_api_key=SecretStr("k"), delta_api_secret=SecretStr("s")))
    service = type("S", (), {"venue": venue, "metrics": type("M", (), {"summary": lambda self: {"n": 0}})()})()
    await venue.rest.limiter.acquire(5)  # one order's weight
    assert metrics_event(service) == {"n": 0, "rate_limit": {"remaining": 19_995, "budget": 20_000}}
    await venue.aclose()


async def test_the_price_collar_comes_from_settings(tmp_path):
    service = await build_service(settings(kavach_price_collar_bps=50), db=tmp_path / "k.duckdb")
    service.decision_log.close()
    assert service.collar_bps == 50
