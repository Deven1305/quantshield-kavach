"""Prepare .env for KAVACH in one step, so the only thing left to paste is your Delta keys.

    uv run python -m kavach.tools.setup_env

- With no .env yet, it copies .env.example.
- It fills in every local secret that is missing or still a ``change-me`` placeholder: the console's admin token, the
  bots' tokens, the owner's 2FA (TOTP) secret, and the owner PIN that guards owner actions on a public link (read it in
  .env: it is never printed).
- With KAVACH_VENUE left on ``auto`` it picks ``testnet`` when testnet keys are present, otherwise ``paper`` (Delta
  India's live prices, no keys needed).

It never generates Delta keys (you create those on Delta) and never prints or replaces a value that is already set.
The one secret it shows is a newly made 2FA secret, as an otpauth:// link to add to an authenticator app.
"""

from __future__ import annotations

import argparse
import re
import secrets
import shutil
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import pyotp

from kavach.config import REPO_ROOT

PLACEHOLDER = "change-me"
BOTS = ("riya-7f2a", "agent-01", "fleet")
LINE = re.compile(r"^(?P<key>[A-Z][A-Z0-9_]*)=(?P<value>[^#]*?)(?P<rest>\s*(#.*)?)$")


@dataclass
class SetupReport:
    created: bool = False
    filled: list[str] = field(default_factory=list)
    venue: str | None = None
    totp_uri: str | None = None
    missing_delta_keys: bool = True


def _values(lines: Sequence[str]) -> dict[str, str]:
    out = {}
    for line in lines:
        match = LINE.match(line.strip())
        if match:
            out[match["key"]] = match["value"].strip()
    return out


def _set(lines: list[str], key: str, value: str) -> None:
    """Replace KEY's value in place (keeping a trailing comment), or append the line if KEY is absent."""
    for i, line in enumerate(lines):
        match = LINE.match(line.strip())
        if match and match["key"] == key:
            lines[i] = f"{key}={value}{match['rest'] or ''}"
            return
    lines.append(f"{key}={value}")


def _needs(values: dict[str, str], key: str) -> bool:
    value = values.get(key, "")
    return not value or PLACEHOLDER in value


def setup(
    env_path: Path,
    example_path: Path,
    *,
    token: Callable[[], str] = lambda: secrets.token_urlsafe(32),
    totp_secret: Callable[[], str] = pyotp.random_base32,
    owner_pin: Callable[[], str] = lambda: f"{secrets.randbelow(10**6):06d}",
) -> SetupReport:
    report = SetupReport()
    if not env_path.exists():
        shutil.copyfile(example_path, env_path)
        report.created = True
    lines = env_path.read_text(encoding="utf-8").splitlines()
    values = _values(lines)
    if _needs(values, "KAVACH_ADMIN_TOKEN"):
        _set(lines, "KAVACH_ADMIN_TOKEN", token())
        report.filled.append("KAVACH_ADMIN_TOKEN")
    if _needs(values, "KAVACH_CLIENT_KEYS"):
        _set(lines, "KAVACH_CLIENT_KEYS", ",".join(f"{bot}:{token()}" for bot in BOTS))
        report.filled.append("KAVACH_CLIENT_KEYS")
    if _needs(values, "TOTP_SECRET"):
        secret = totp_secret()
        _set(lines, "TOTP_SECRET", secret)
        report.filled.append("TOTP_SECRET")
        report.totp_uri = pyotp.TOTP(secret).provisioning_uri(name="owner", issuer_name="KAVACH")
    if _needs(values, "KAVACH_OWNER_PIN"):
        _set(lines, "KAVACH_OWNER_PIN", owner_pin())
        report.filled.append("KAVACH_OWNER_PIN")
    has_keys = bool(values.get("DELTA_API_KEY")) and bool(values.get("DELTA_API_SECRET"))
    report.missing_delta_keys = not has_keys
    if values.get("KAVACH_VENUE", "auto") in ("", "auto"):
        report.venue = "testnet" if has_keys else "paper"
        _set(lines, "KAVACH_VENUE", report.venue)
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--env", type=Path, default=REPO_ROOT / ".env")
    parser.add_argument("--example", type=Path, default=REPO_ROOT / ".env.example")
    args = parser.parse_args(argv)
    report = setup(args.env, args.example)
    print(f"{args.env.name}: {'created from ' + args.example.name if report.created else 'updated'}")
    print(f"filled in: {', '.join(report.filled) or 'nothing (everything was already set)'}")
    if "KAVACH_OWNER_PIN" in report.filled:
        print("The owner PIN is in .env (KAVACH_OWNER_PIN). On the console, Owner mode (bottom left) asks for it.")
    if report.venue:
        print(f"KAVACH_VENUE={report.venue}")
    elif not report.missing_delta_keys and "KAVACH_VENUE=paper" in args.env.read_text(encoding="utf-8"):
        print("You have testnet keys: set KAVACH_VENUE=testnet to place real orders on Delta's testnet.")
    if report.totp_uri:
        print("\nAdd the owner's 2FA to an authenticator app (Google Authenticator, Authy, 1Password) with this link,")
        print("or type its secret in by hand. Keep it private: it approves resumes and close-alls.")
        print(f"  {report.totp_uri}")
    print("\nStill to paste in yourself, from Delta:")
    if report.missing_delta_keys:
        print("  DELTA_API_KEY, DELTA_API_SECRET  a testnet trading key")
        print("    (demo.delta.exchange > API Keys, Trading permission, your IP whitelisted)")
    print("Then check: uv run python -m kavach.tools.check_env, and the keys themselves: kavach.tools.check_keys")
    return 0


if __name__ == "__main__":
    sys.exit(main())
