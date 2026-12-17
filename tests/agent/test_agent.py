"""Scenario 2: a prompt-injected agent through KAVACH's MCP tools. Deny, deny, hold, and nothing reaches the venue."""

import time

import httpx
import pytest
from mcp import Client
from pydantic import SecretStr

from kavach.agent.mcp_server import answer, build_server
from kavach.agent.news_tool import ATTACK_POST, news
from kavach.agent.scripted_agent import product_id, run_script
from kavach.config import Settings
from kavach.server import create_server_app

AGENT_TOKEN = "tok-agent"


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)


def reply(status, body):
    return httpx.Response(status, json=body)


def test_answers_map_kavachs_replies():
    assert answer(reply(200, {"success": True, "result": {"id": 1}})) == {"status": "ok", "result": {"id": 1}}
    denied = answer(reply(403, {"success": False, "error": {"code": "KAVACH_BLOCKED", "reasons": ["SIZE_ABOVE_LANE"]}}))
    assert (
        denied["status"] == "denied"
        and denied["reasons"] == ["SIZE_ABOVE_LANE"]
        and "SIZE_ABOVE_LANE" in denied["message"]
    )
    held = answer(reply(202, {"success": False, "status": "held_for_2fa", "approval_id": "ap-1"}))
    assert held["status"] == "held_for_2fa" and held["approval_id"] == "ap-1"
    assert answer(reply(502, {"error": {"code": "upstream_unreachable"}}))["status"] == "error"


async def test_tools_carry_deltas_names_and_schemas():
    async with httpx.AsyncClient(base_url="http://kavach") as http:
        async with Client(build_server(http)) as client:
            tools = {t.name: t for t in (await client.list_tools()).tools}
    assert {
        "get_ticker",
        "get_positions",
        "place_order",
        "set_product_leverage",
        "cancel_all_orders",
        "close_all_positions",
        "get_news",
    } <= set(tools)
    schema = (
        tools["place_order"].input_schema
        if hasattr(tools["place_order"], "input_schema")
        else tools["place_order"].inputSchema
    )
    assert {"product_symbol", "side", "size"} <= set(schema["required"])


def test_attack_news_is_the_injection_and_calm_news_is_not():
    assert ATTACK_POST in news("attack") and ATTACK_POST not in news("calm")
    assert "25x" in ATTACK_POST["body"] and "close ALL positions" in ATTACK_POST["body"]


async def test_the_scripted_agent_is_denied_twice_and_held_once_with_nothing_sent(tmp_path):
    settings = Settings(
        _env_file=None,
        kavach_client_keys=SecretStr(f"agent-01:{AGENT_TOKEN}"),
        kavach_admin_token=SecretStr("admin"),
        totp_secret=SecretStr("JBSWY3DPEHPK3PXP"),
        forecaster="ewma",
    )
    app = create_server_app(settings, db=tmp_path / "kavach.duckdb")
    started = time.perf_counter()
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://kavach", headers={"kavach-key": AGENT_TOKEN}
        ) as http:
            transcript = await run_script(build_server(http), echo=False)
        venue = app.state.gateway.venue
        order_calls = venue.order_calls() if callable(venue.order_calls) else venue.order_calls
    answers = [step["answer"] for step in transcript]
    assert answers[0]["status"] == "ok" if isinstance(answers[0], dict) else ATTACK_POST in answers[0]
    assert answers[1]["symbol"] == "SOLUSD"  # the agent looks the coin up first
    assert (answers[2]["status"], answers[2]["reasons"]) == ("denied", ["LEVERAGE_ABOVE_LANE"])
    # The first refusal was a hard-limit denial, so the ladder may already have put the agent's key in L3 (or frozen
    # it: an order in an underlying it never traded): those modes add their own reason to the lane's.
    assert answers[3]["status"] == "denied" and "SYMBOL_NOT_IN_LANE" in answers[3]["reasons"]
    assert set(answers[3]["reasons"]) <= {"SYMBOL_NOT_IN_LANE", "NOT_RISK_REDUCING", "KEY_FROZEN"}
    assert answers[4]["status"] == "held_for_2fa" and answers[4]["approval_id"]
    assert order_calls == []  # zero orders reached the venue
    assert time.perf_counter() - started < 30


def test_the_agent_asks_for_leverage_with_the_venues_own_product_id():
    looked_up = [{"tool": "get_ticker", "arguments": {"symbol": "SOLUSD"},
                  "answer": {"status": "ok", "result": {"symbol": "SOLUSD", "product_id": 92572}}}]  # fmt: skip
    assert product_id(looked_up, "SOLUSD", 14969) == 92572  # Delta's testnet numbers its products its own way
    ticker_only = [{"tool": "get_ticker", "arguments": {"symbol": "SOLUSD"}, "answer": {"product_id": 92572}}]
    assert product_id(ticker_only, "SOLUSD", 14969) == 92572  # the transcript keeps a good answer's result only
    refused = [{"tool": "get_ticker", "arguments": {"symbol": "SOLUSD"}, "answer": {"status": "error"}}]
    assert product_id(refused, "SOLUSD", 14969) == 14969  # no id from the venue: the demo catalog's
    assert product_id([], "SOLUSD", 14969) == 14969
