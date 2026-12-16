"""The owner-2FA helper: a QR code of the secret, the key in groups, and a check of one code from the app."""

from pathlib import Path

import pyotp
import pytest

from kavach.config import Settings
from kavach.tools import owner_2fa

SECRET = pyotp.random_base32()


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch):
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    monkeypatch.setitem(Settings.model_config, "env_file", None)


def test_the_qr_holds_kavach_s_secret_and_the_key_reads_in_groups(tmp_path):
    uri = owner_2fa.provisioning_uri(SECRET)
    assert uri.startswith("otpauth://totp/KAVACH:owner?") and f"secret={SECRET}" in uri and "issuer=KAVACH" in uri
    picture = owner_2fa.write_qr(uri, tmp_path / "qr.png")
    assert picture.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    assert owner_2fa.grouped("ABCDEFGHIJKL") == "ABCD EFGH IJKL"


def test_a_code_from_the_app_is_confirmed_and_the_picture_removed(monkeypatch, capsys):
    monkeypatch.setenv("TOTP_SECRET", SECRET)
    shown: list[Path] = []
    answers = iter(["000000", pyotp.TOTP(SECRET).now()])
    code = owner_2fa.main(ask=lambda _prompt: next(answers), show=shown.append)
    out = capsys.readouterr().out
    assert code == 0 and "It matches" in out and "does not match" in out
    assert shown and not shown[0].exists()  # the QR picture is deleted afterwards
    assert owner_2fa.grouped(SECRET) in out


def test_stopping_or_no_secret_is_not_confirmed(monkeypatch, capsys):
    assert owner_2fa.main(ask=lambda _p: "", show=lambda _p: None) == 1
    assert "run uv run python -m kavach.tools.setup_env first" in capsys.readouterr().out
    monkeypatch.setenv("TOTP_SECRET", SECRET)
    assert owner_2fa.main(ask=lambda _p: "", show=lambda _p: None) == 1
    assert "Not confirmed yet" in capsys.readouterr().out
