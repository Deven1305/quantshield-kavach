"""The key check: one signed read per Delta key, Delta's own refusal code with advice, Telegram, and no secret shown."""

import httpx
import pytest
import respx

from kavach.config import Settings
from kavach.tools import check_keys

TESTNET = "https://cdn-ind.testnet.deltaex.org"
INDIA = "https://api.india.delta.exchange"
TG = "https://api.telegram.org/bot123:tg-secret"
SECRETS = {
    "DELTA_API_KEY": "fake-testnet-key",
    "DELTA_API_SECRET": "fake-testnet-secret",
    "DELTA_READ_API_KEY": "fake-india-key",
    "DELTA_READ_API_SECRET": "fake-india-secret",
}


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch):
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    monkeypatch.setitem(Settings.model_config, "env_file", None)


@respx.mock
def test_each_key_is_read_once_and_refusals_say_what_to_do(monkeypatch, capsys):
    for name, value in {**SECRETS, "KAVACH_VENUE": "testnet"}.items():
        monkeypatch.setenv(name, value)
    respx.get(f"{TESTNET}/v2/wallet/balances").mock(
        return_value=httpx.Response(200, json={"success": True, "result": [{"asset_symbol": "USD", "balance": "100"}]})
    )
    refused = {
        "success": False,
        "error": {"code": "ip_not_whitelisted_for_api_key", "context": {"client_ip": "103.1.2.3"}},
    }
    india = respx.get(f"{INDIA}/v2/wallet/balances").mock(return_value=httpx.Response(401, json=refused))
    code = check_keys.main()
    out = capsys.readouterr().out
    assert code == 1
    assert "Delta testnet trading key" in out and "ACCEPTED   wallet: USD" in out
    assert "REFUSED    ip_not_whitelisted_for_api_key: add this machine's public IP (103.1.2.3)" in out
    assert "DELTA_API_KEY_B      not set" in out and "TELEGRAM_BOT_TOKEN   not set" in out
    assert india.calls.last.request.method == "GET" and "api-key" in india.calls.last.request.headers
    for value in SECRETS.values():
        assert value not in out


def test_nothing_optional_set_still_passes(monkeypatch, capsys):
    monkeypatch.setenv("KAVACH_VENUE", "paper")
    assert check_keys.main() == 0
    out = capsys.readouterr().out
    assert "DELTA_READ_API_KEY   not set    optional: see docs/OPTIONAL_SETUP.md" in out
    assert "result: everything that is set works" in out


@respx.mock
async def test_telegram_needs_a_working_token_and_a_chat(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:tg-secret")
    me = respx.post(f"{TG}/getMe").mock(
        return_value=httpx.Response(200, json={"ok": True, "result": {"username": "kavach_test_bot"}})
    )
    no_chat = await check_keys.check_telegram(Settings())
    assert no_chat.status == "refused" and "telegram_setup" in no_chat.detail
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "777")
    respx.post(f"{TG}/getChat").mock(return_value=httpx.Response(200, json={"ok": True, "result": {}}))
    ready = await check_keys.check_telegram(Settings())
    assert ready.status == "ok" and ready.detail == "@kavach_test_bot reaches your chat"
    me.mock(return_value=httpx.Response(401, json={"ok": False, "error_code": 401, "description": "Unauthorized"}))
    wrong = await check_keys.check_telegram(Settings())
    assert wrong.status == "refused" and wrong.detail == "Unauthorized"


def test_advice_names_the_ip_delta_saw():
    payload = {"error": {"code": "ip_not_whitelisted_for_api_key", "context": {"client_ip": "49.36.1.2"}}}
    assert check_keys.client_ip(payload) == "49.36.1.2"
    assert "(49.36.1.2)" in check_keys.advice("ip_not_whitelisted_for_api_key", payload)
    assert "demo keys work only on testnet" in check_keys.advice("invalid_api_key", {})
    assert check_keys.advice("something_new", {}) == ""
