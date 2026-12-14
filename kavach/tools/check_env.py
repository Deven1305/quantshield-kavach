"""Report what this machine has for running KAVACH, without ever printing a secret value.

Run with ``uv run python -m kavach.tools.check_env``. For every variable it prints only present, default,
placeholder or missing, so the output is safe to paste into a chat or an issue.

Exit codes: 0 everything required is present; 1 something required is missing or still a placeholder;
2 the configuration is refused (for example a signing URL that points at a production host).
"""

from __future__ import annotations

import platform
import sys
from importlib.metadata import PackageNotFoundError, version

from pydantic import SecretStr, ValidationError

from kavach.config import Settings

REQUIRED_PACKAGES = ("cedarpy", "fastapi", "httpx", "websockets", "duckdb")
OPTIONAL_PACKAGES = ("toto-models",)

# What KAVACH cannot run without. URL variables have safe testnet defaults, so they show as "default". Telegram is
# optional (without it, alerts show on the console), and the testnet key only matters for venues that trade on Delta.
REQUIRED_VARIABLES = (
    "delta_env",
    "delta_base_url",
    "delta_ws_url",
    "delta_ws_public_url",
    "kavach_client_keys",
    "kavach_admin_token",
    "totp_secret",
)
TRADING_VARIABLES = ("delta_api_key", "delta_api_secret")
# "auto" trades on testnet when the key is set and only dry-runs without it, so it needs the key to be useful.
TRADING_VENUES = ("testnet", "auto")
VENUE_HINTS = {
    "testnet": "real orders on Delta India's testnet",
    "paper": "a simulated account filled on Delta India's live prices",
    "auto": "testnet with a key, otherwise a dry run",
    "dryrun": "nothing is sent to Delta",
    "replay": "the offline crash replay",
}
OPTIONAL_VARIABLES = (
    "delta_read_api_key",
    "delta_read_api_secret",
    "delta_read_base_url",
    "telegram_bot_token",
    "telegram_chat_id",
    "delta_api_key_b",
    "delta_api_secret_b",
    "public_data_base_url",
    "kavach_venue",
    "kavach_db_path",
    "kavach_stale_after_seconds",
    "alert_lang",
    "inr_per_usd",
    "replay_speed",
    "forecaster",
    "kavach_watch_alpha",
    "kavach_watch_method",
    "kavach_price_collar_bps",
)
WIDTH = max(map(len, REQUIRED_VARIABLES + TRADING_VARIABLES + OPTIONAL_VARIABLES))

# The template ships tokens like "change-me-1"; they work locally but must be replaced before the demo.
PLACEHOLDER_MARKER = "change-me"


def package_version(name: str) -> str | None:
    try:
        return version(name)
    except PackageNotFoundError:
        return None


def variable_status(settings: Settings, field: str) -> str:
    """Classify one setting without exposing its value."""
    value = getattr(settings, field)
    if field not in settings.model_fields_set:
        return "missing" if value is None else "default"
    if isinstance(value, SecretStr) and PLACEHOLDER_MARKER in value.get_secret_value():
        return "placeholder"
    return "present"


def main() -> int:
    print("KAVACH environment check")
    print(f"python        {platform.python_version()}")
    ready = True
    if sys.version_info[:2] != (3, 12):
        print("              warning: KAVACH targets Python 3.12")

    for name in REQUIRED_PACKAGES:
        found = package_version(name)
        ready = ready and found is not None
        print(f"package       {name:<13} {found or 'MISSING'}")
    for name in OPTIONAL_PACKAGES:
        print(f"package       {name:<13} {package_version(name) or 'not installed (optional, added in Phase 5)'}")

    try:
        settings = Settings()
    except ValidationError as error:
        print("testnet guard REFUSED: the configuration would sign for something other than Delta India testnet")
        for problem in error.errors():
            where = ".".join(str(part) for part in problem["loc"]).upper() or "SETTINGS"
            print(f"              {where}: {problem['msg']}")
        return 2
    print("testnet guard OK: orders can only be signed for Delta India testnet")
    venue = settings.kavach_venue
    print(f"venue         KAVACH_VENUE={venue} ({VENUE_HINTS.get(venue, venue)})")

    trading = venue in TRADING_VENUES
    for field in REQUIRED_VARIABLES + (TRADING_VARIABLES if trading else ()):
        status = variable_status(settings, field)
        ready = ready and status in ("present", "default")
        print(f"variable      {field.upper():<{WIDTH}} {status}")
    if not trading:
        for field in TRADING_VARIABLES:
            note = f"not needed for KAVACH_VENUE={venue}"
            print(f"variable      {field.upper():<{WIDTH}} {variable_status(settings, field)} ({note})")
    for field in OPTIONAL_VARIABLES:
        print(f"variable      {field.upper():<{WIDTH}} {variable_status(settings, field)} (optional)")

    print("result        " + ("ready" if ready else "NOT READY: fix the items marked missing or placeholder"))
    return 0 if ready else 1


if __name__ == "__main__":
    raise SystemExit(main())
