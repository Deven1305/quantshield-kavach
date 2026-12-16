"""The key check: one signed read per Delta testnet key, Delta's own refusal code with advice, and no secret shown."""

import httpx
import pytest
import respx

from kavach.config import Settings
from kavach.tools import check_keys

TESTNET = "https://cdn-ind.testnet.deltaex.org"
SECRETS = {
    "DELTA_API_KEY": "fake-testnet-key",
    "DELTA_API_SECRET": "fake-testnet-secret",
    "DELTA_API_KEY_B": "fake-testnet-key-b",
    "DELTA_API_SECRET_B": "fake-testnet-secret-b",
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
    accepted = {"success": True, "result": [{"asset_symbol": "USD", "balance": "100"}]}
    refused = {
        "success": False,
        "error": {"code": "ip_not_whitelisted_for_api_key", "context": {"client_ip": "103.1.2.3"}},
    }
    route = respx.get(f"{TESTNET}/v2/wallet/balances").mock(
        side_effect=[httpx.Response(200, json=accepted), httpx.Response(401, json=refused)]
    )
    code = check_keys.main()
    out = capsys.readouterr().out
    assert code == 1
    assert "Delta testnet trading key" in out and "ACCEPTED   wallet: USD" in out
    assert "REFUSED    ip_not_whitelisted_for_api_key: add this machine's public IP (103.1.2.3)" in out
    assert route.call_count == 2 and all(call.request.method == "GET" for call in route.calls)
    for value in SECRETS.values():
        assert value not in out


def test_unset_optional_keys_still_pass(monkeypatch, capsys):
    monkeypatch.setenv("KAVACH_VENUE", "paper")
    assert check_keys.main() == 0
    out = capsys.readouterr().out
    assert "DELTA_API_KEY_B      not set    optional" in out
    assert "result: everything that is set works" in out


def test_advice_names_the_ip_delta_saw():
    payload = {"error": {"code": "ip_not_whitelisted_for_api_key", "context": {"client_ip": "49.36.1.2"}}}
    assert check_keys.client_ip(payload) == "49.36.1.2"
    assert "(49.36.1.2)" in check_keys.advice("ip_not_whitelisted_for_api_key", payload)
    assert "demo keys work only on testnet" in check_keys.advice("invalid_api_key", {})
    assert check_keys.advice("something_new", {}) == ""
