"""The one-step .env setup: fills local secrets that are missing or placeholders, never touches a value already set."""

from pathlib import Path

import pyotp

from kavach.tools.setup_env import BOTS, setup

EXAMPLE = """# example
DELTA_API_KEY=
DELTA_API_SECRET=
KAVACH_CLIENT_KEYS=riya-7f2a:change-me-1,agent-01:change-me-2,fleet:change-me-3
KAVACH_ADMIN_TOKEN=change-me-admin   # owner actions
KAVACH_VENUE=auto   # auto | testnet | paper
TOTP_SECRET=
"""


def tokens():
    counter = iter(range(100))
    return lambda: f"tok{next(counter)}"


def test_a_new_env_gets_every_local_secret_and_paper_mode(tmp_path: Path):
    example, env = tmp_path / ".env.example", tmp_path / ".env"
    example.write_text(EXAMPLE, encoding="utf-8")
    report = setup(
        env, example, token=tokens(), totp_secret=lambda: "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP", owner_pin=lambda: "024680"
    )
    text = env.read_text(encoding="utf-8")
    assert report.created
    assert report.filled == ["KAVACH_ADMIN_TOKEN", "KAVACH_CLIENT_KEYS", "TOTP_SECRET", "KAVACH_OWNER_PIN"]
    assert "KAVACH_OWNER_PIN=024680" in text
    assert "KAVACH_ADMIN_TOKEN=tok0   # owner actions" in text  # the comment is kept
    assert f"KAVACH_CLIENT_KEYS={BOTS[0]}:tok1,{BOTS[1]}:tok2,{BOTS[2]}:tok3" in text
    assert (
        "TOTP_SECRET=JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP" in text
        and "KAVACH_VENUE=paper   # auto | testnet | paper" in text
    )
    assert report.venue == "paper" and report.missing_delta_keys
    assert report.totp_uri == pyotp.TOTP("JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP").provisioning_uri(
        name="owner", issuer_name="KAVACH"
    )
    assert "change-me" not in text


def test_values_already_set_are_never_replaced(tmp_path: Path):
    example, env = tmp_path / ".env.example", tmp_path / ".env"
    example.write_text(EXAMPLE, encoding="utf-8")
    env.write_text(
        "DELTA_API_KEY=key\nDELTA_API_SECRET=secret\nKAVACH_ADMIN_TOKEN=mine\nKAVACH_CLIENT_KEYS=fleet:mytok\n"
        "TOTP_SECRET=ABCDEFGHIJKLMNOPABCDEFGHIJKLMNOP\nKAVACH_VENUE=auto\nKAVACH_OWNER_PIN=135790\n",
        encoding="utf-8",
    )
    report = setup(env, example, token=tokens())
    text = env.read_text(encoding="utf-8")
    assert not report.created and report.filled == [] and report.totp_uri is None
    assert "KAVACH_ADMIN_TOKEN=mine" in text and "KAVACH_CLIENT_KEYS=fleet:mytok" in text
    assert "KAVACH_OWNER_PIN=135790" in text
    assert "DELTA_API_SECRET=secret" in text and report.venue == "testnet"  # testnet keys present
