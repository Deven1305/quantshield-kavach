"""The environment check reports status only: never a secret, and the right exit code."""

import pytest

from kavach.config import Settings
from kavach.tools import check_env

FAKE = {
    "DELTA_API_KEY": "fake-key-A1b2",
    "DELTA_API_SECRET": "fake-secret-C3d4",
    "KAVACH_CLIENT_KEYS": "riya-7f2a:fake-token-E5f6",
    "TELEGRAM_BOT_TOKEN": "fake-telegram-G7h8",
    "TELEGRAM_CHAT_ID": "424242",
    "TOTP_SECRET": "fake-totp-I9j0",
    "KAVACH_ADMIN_TOKEN": "fake-admin-K1l2",
}


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch):
    """Ignore the developer's shell and real .env file."""
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    monkeypatch.setitem(Settings.model_config, "env_file", None)


def line(name: str, status: str) -> str:
    return f"{name:<{check_env.WIDTH}} {status}"


def run(monkeypatch, capsys, **env) -> tuple[int, str]:
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    code = check_env.main()
    return code, capsys.readouterr().out


def test_ready_when_everything_is_set_and_no_value_is_printed(monkeypatch, capsys):
    code, out = run(monkeypatch, capsys, **FAKE)
    assert code == 0
    assert "testnet guard OK" in out
    assert "result        ready" in out
    for value in FAKE.values():
        assert value not in out
    assert line("DELTA_API_SECRET", "present") in out
    assert line("DELTA_BASE_URL", "default") in out


def test_missing_keys_are_reported(monkeypatch, capsys):
    code, out = run(monkeypatch, capsys)
    assert code == 1
    assert line("DELTA_API_KEY", "missing") in out
    assert line("DELTA_API_KEY_B", "missing (optional)") in out
    assert "NOT READY" in out


def test_template_placeholders_are_not_ready(monkeypatch, capsys):
    code, out = run(monkeypatch, capsys, **{**FAKE, "KAVACH_CLIENT_KEYS": "riya-7f2a:change-me-1"})
    assert code == 1
    assert line("KAVACH_CLIENT_KEYS", "placeholder") in out
    assert "change-me-1" not in out


def test_paper_needs_no_delta_key_and_telegram_is_optional(monkeypatch, capsys):
    local = {k: v for k, v in FAKE.items() if not k.startswith(("DELTA_", "TELEGRAM_"))}
    code, out = run(monkeypatch, capsys, KAVACH_VENUE="paper", **local)
    assert code == 0 and "result        ready" in out
    assert "KAVACH_VENUE=paper (a simulated account filled on Delta India's live prices)" in out
    assert line("DELTA_API_KEY", "missing (not needed for KAVACH_VENUE=paper)") in out
    assert line("TELEGRAM_BOT_TOKEN", "missing (optional)") in out


def test_testnet_needs_the_delta_key(monkeypatch, capsys):
    local = {k: v for k, v in FAKE.items() if not k.startswith("DELTA_")}
    code, out = run(monkeypatch, capsys, KAVACH_VENUE="testnet", **local)
    assert code == 1 and line("DELTA_API_SECRET", "missing") in out


def test_production_url_is_refused_without_leaking_secrets(monkeypatch, capsys):
    code, out = run(monkeypatch, capsys, **{**FAKE, "DELTA_BASE_URL": "https://api.india.delta.exchange"})
    assert code == 2
    assert "testnet guard REFUSED" in out
    assert "DELTA_BASE_URL" in out
    for value in FAKE.values():
        assert value not in out


def test_required_packages_are_installed():
    for name in check_env.REQUIRED_PACKAGES:
        assert check_env.package_version(name), name
