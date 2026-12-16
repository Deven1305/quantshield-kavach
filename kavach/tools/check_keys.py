"""Check every Delta key and the Telegram bot in .env against the real services, without printing a secret.

    uv run python -m kavach.tools.check_keys

Each Delta key gets one signed read (its wallet balances): ACCEPTED, or REFUSED with Delta's own code and what to do.
The real Delta India key is read through the read-only client, which cannot send anything but a GET. Telegram: the
bot's name, and whether it can reach your chat. Optional items that are not set are listed as such.

Exit code 0 when everything that is set works, 1 otherwise. Safe to run while KAVACH runs.
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
from dataclasses import dataclass
from typing import Any

from pydantic import SecretStr, ValidationError

from kavach.alerts.telegram import TelegramNotifier
from kavach.config import Settings
from kavach.delta.errors import error_code
from kavach.delta.rest import DeltaRest

GUIDE = "docs/OPTIONAL_SETUP.md"
IPV4 = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
WHITELIST = "add this machine's public IP{ip} to the key's whitelist at Delta (only Indian IPs can be whitelisted)"
WRONG_SITE = "Delta does not know this key here: demo keys work only on testnet, real keys only on Delta India"
HINTS = {
    "ip_not_whitelisted_for_api_key": WHITELIST,
    "ip_not_whitelisted": WHITELIST,
    "invalid_api_key": WRONG_SITE,
    "api_key_not_found": WRONG_SITE,
    "unauthorizedapiaccess": WRONG_SITE,
    "signature_mismatch": "the secret does not belong to this key: copy both again",
    "invalid_signature": "the secret does not belong to this key: copy both again",
    "expired_signature": "this computer's clock is off: Settings > Time & language > Sync now",
    "signature_expired": "this computer's clock is off: Settings > Time & language > Sync now",
}


@dataclass(frozen=True)
class Check:
    label: str
    variable: str
    status: str  # "ok", "refused", "unset" or "unreachable"
    detail: str = ""

    @property
    def passed(self) -> bool:
        return self.status in ("ok", "unset")


def client_ip(payload: Any) -> str | None:
    """The IP Delta saw, which it puts in its ip_not_whitelisted reply."""
    error = payload.get("error") if isinstance(payload, dict) else None
    found = IPV4.search(json.dumps(error)) if error is not None else None
    return found.group(0) if found else None


def advice(code: str, payload: Any) -> str:
    hint = HINTS.get(code.lower().replace(" ", "_"), "")
    ip = client_ip(payload)
    return hint.format(ip=f" ({ip})" if ip else "")


def assets(payload: Any) -> str:
    rows = DeltaRest.result(payload) or []
    held = sorted({str(row.get("asset_symbol") or "?") for row in rows if _num(row.get("balance"))})
    return "wallet: " + (", ".join(held) if held else "empty")


def _num(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


async def check_delta(
    label: str,
    variable: str,
    base_url: str,
    key: SecretStr | None,
    secret: SecretStr | None,
    *,
    read_only: bool,
    optional: bool,
) -> Check:
    if key is None or secret is None:
        return Check(label, variable, "unset", f"optional: see {GUIDE}" if optional else "")
    async with DeltaRest(base_url, key.get_secret_value(), secret.get_secret_value(), read_only=read_only) as rest:
        try:
            reply = await rest.send("GET", "/v2/wallet/balances", signed=True)
        except Exception as exc:  # the network, not the key
            return Check(label, variable, "unreachable", f"{base_url} did not answer ({type(exc).__name__})")
    if reply.ok:
        return Check(label, variable, "ok", assets(reply.payload))
    code = error_code(reply.payload) or f"HTTP {reply.status_code}"
    hint = advice(code, reply.payload)
    return Check(label, variable, "refused", f"{code}: {hint}" if hint else code)


async def check_telegram(settings: Settings, notifier: TelegramNotifier | None = None) -> Check:
    label, variable = "Telegram alerts", "TELEGRAM_BOT_TOKEN"
    token = settings.telegram_bot_token
    if token is None:
        return Check(label, variable, "unset", f"optional: see {GUIDE}")
    chat = settings.telegram_chat_id
    bot = notifier or TelegramNotifier(token.get_secret_value(), chat or "0")
    try:
        if not chat:
            me = await bot._call("getMe", {})
            if not me.get("ok"):
                return Check(label, variable, "refused", str(me.get("description") or "the token was refused"))
            return Check(
                label,
                variable,
                "refused",
                "the token works, but no chat yet: run uv run python -m kavach.tools.telegram_setup",
            )
        health = await bot.check()
    finally:
        if notifier is None:
            await bot.aclose()
    if health.get("ok"):
        return Check(label, variable, "ok", f"{health.get('bot')} reaches your chat")
    return Check(label, variable, "refused", str(health.get("error")))


async def run(settings: Settings) -> list[Check]:
    return [
        await check_delta(
            "Delta testnet trading key",
            "DELTA_API_KEY",
            settings.delta_base_url,
            settings.delta_api_key,
            settings.delta_api_secret,
            read_only=False,
            optional=settings.kavach_venue not in ("testnet", "auto"),
        ),
        await check_delta(
            "Delta testnet account B",
            "DELTA_API_KEY_B",
            settings.delta_base_url,
            settings.delta_api_key_b,
            settings.delta_api_secret_b,
            read_only=False,
            optional=True,
        ),
        await check_delta(
            "Your real Delta India account",
            "DELTA_READ_API_KEY",
            settings.delta_read_base_url,
            settings.delta_read_api_key,
            settings.delta_read_api_secret,
            read_only=True,
            optional=True,
        ),
        await check_telegram(settings),
    ]


WORDS = {"ok": "ACCEPTED", "refused": "REFUSED", "unset": "not set", "unreachable": "NO ANSWER"}


def main() -> int:
    print("KAVACH key check (nothing secret is printed)")
    try:
        settings = Settings()
    except ValidationError as error:
        print("The settings were refused; run uv run python -m kavach.tools.check_env to see why.")
        for problem in error.errors():
            print("   ", ".".join(str(part) for part in problem["loc"]).upper(), problem["msg"])
        return 2
    checks = asyncio.run(run(settings))
    for check in checks:
        print(f"  {check.label:<30} {check.variable:<20} {WORDS[check.status]:<10} {check.detail}")
    passed = all(check.passed for check in checks)
    print("result: " + ("everything that is set works" if passed else "fix the items above, then run this again"))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
