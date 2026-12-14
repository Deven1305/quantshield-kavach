"""Settings for KAVACH, read from the environment and the repository's .env file.

Signed traffic may only ever go to Delta India testnet. The check runs when settings load, so a process pointed at a
production host refuses to start instead of finding out on its first signed request. Secrets are SecretStr so they
never appear in repr, logs or tracebacks, and validation errors never echo input values.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[1]

# Allowlist: only hosts under this suffix may receive signed requests or authenticated WebSocket traffic.
TESTNET_HOST_SUFFIX = ".testnet.deltaex.org"

# Named explicitly so the error can say "this is production", not just "this is not testnet".
PRODUCTION_HOSTS = frozenset(
    {
        "api.india.delta.exchange",
        "socket.india.delta.exchange",
        "public-socket.india.delta.exchange",
        "api.delta.exchange",
        "socket.delta.exchange",
    }
)


# The one production host KAVACH may sign for, and only GET requests with a read-only key: the trader's own balances,
# positions, orders and fills. Orders and every other write still go only to testnet (rule 1).
PRODUCTION_READ_HOST = "api.india.delta.exchange"


class ProductionHostError(ValueError):
    """A URL that would sign or authenticate against a Delta production (real-money) host."""


def is_production_host(host: str) -> bool:
    """True for a known Delta production host (case-insensitive, trailing dot ignored)."""
    return host.lower().rstrip(".") in PRODUCTION_HOSTS


def assert_read_url(url: str) -> str:
    """Return ``url`` if it is Delta India production (https://api.india.delta.exchange) or a testnet host: where a
    read-only key may be used. Delta Global, look-alikes and anything else are refused."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower().rstrip(".")
    if parts.scheme != "https" or parts.username is not None or parts.password is not None or parts.port is not None:
        raise ValueError("DELTA_READ_BASE_URL must be a plain https:// URL")
    if host != PRODUCTION_READ_HOST and not host.endswith(TESTNET_HOST_SUFFIX):
        raise ValueError(f"{host or 'an empty host'} is not Delta India ({PRODUCTION_READ_HOST}) or its testnet")
    return url


def assert_testnet_url(url: str, *, scheme: str) -> str:
    """Return ``url`` unchanged if it is a Delta India testnet URL with ``scheme``; raise otherwise.

    An allowlist rather than a production denylist: a typo or a look-alike host is as dangerous as production,
    so only hosts ending in ``.testnet.deltaex.org`` pass.
    """
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if is_production_host(host):
        raise ProductionHostError(f"{host} is a Delta production host; KAVACH signs only for Delta India testnet")
    if parts.scheme != scheme:
        raise ValueError(f"expected a {scheme}:// URL for Delta India testnet, got {parts.scheme or 'no'} scheme")
    if parts.username is not None or parts.password is not None:
        raise ValueError("credentials inside the URL are not allowed")
    if not host.endswith(TESTNET_HOST_SUFFIX):
        raise ValueError(f"{host or 'an empty host'} is not a Delta India testnet host (*{TESTNET_HOST_SUFFIX})")
    return url


class Settings(BaseSettings):
    """Every variable from .env.example. Loading fails unless all signing targets are Delta India testnet."""

    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        env_ignore_empty=True,
        hide_input_in_errors=True,
    )

    delta_env: str = "testnet"
    delta_base_url: str = "https://cdn-ind.testnet.deltaex.org"
    delta_ws_url: str = "wss://socket-ind.testnet.deltaex.org"
    delta_ws_public_url: str = "wss://socket-ind-pub.testnet.deltaex.org"

    delta_api_key: SecretStr | None = None
    delta_api_secret: SecretStr | None = None
    delta_api_key_b: SecretStr | None = None
    delta_api_secret_b: SecretStr | None = None

    # Optional: a READ-ONLY key (Read Data permission) on your Delta India account. KAVACH signs GETs with it to show
    # your real balances, positions, orders and fills; it never sends an order with it (the client refuses anything
    # but GET, and the signer refuses production for anything but GET).
    delta_read_api_key: SecretStr | None = None
    delta_read_api_secret: SecretStr | None = None
    delta_read_base_url: str = "https://api.india.delta.exchange"

    # Unsigned public market data only (historical candles); the signer never uses this URL.
    public_data_base_url: str = "https://api.india.delta.exchange"

    kavach_client_keys: SecretStr | None = None
    # Owner actions on the dashboard (approvals, resume, scenarios); without it those routes stay disabled.
    kavach_admin_token: SecretStr | None = None
    # auto = testnet when Delta keys are set, otherwise the offline dry-run venue that never trades.
    # paper = a simulated account filled on Delta India's live public prices (no keys; unsigned reads only).
    kavach_venue: Literal["auto", "testnet", "paper", "dryrun", "replay"] = "auto"
    kavach_db_path: str = "data/kavach.duckdb"
    # Price collar: refuse a limit price more than this many basis points through the mark (perpetuals and futures;
    # 0 turns it off). Delta's own band is about 500 bps each side, so 200 catches a typo'd price Delta would accept.
    kavach_price_collar_bps: int = Field(default=200, ge=0, le=5_000)
    # With a live feed, state older than this makes risk-increasing orders fail safe.
    kavach_stale_after_seconds: float = 3.0

    telegram_bot_token: SecretStr | None = None
    telegram_chat_id: str | None = None
    totp_secret: SecretStr | None = None
    alert_lang: Literal["en", "hi", "hinglish"] = "hinglish"

    inr_per_usd: float = 85.0
    replay_speed: int = 60
    forecaster: Literal["toto", "ewma"] = "toto"
    # Drift watch: the owner's false-alarm budget per key per tick (one tick a second: 0.001 is about 3.6 nudges an
    # hour on normal flow) and the detector that turns forecast errors into p-values.
    kavach_watch_alpha: float = Field(default=0.001, gt=0, lt=0.5)
    kavach_watch_method: Literal["w1acas", "aci"] = "w1acas"

    @field_validator("delta_env")
    @classmethod
    def _testnet_only(cls, value: str) -> str:
        if value.strip().lower() != "testnet":
            raise ValueError("DELTA_ENV must be 'testnet': KAVACH signs only for Delta India testnet")
        return "testnet"

    @field_validator("delta_base_url")
    @classmethod
    def _rest_url_is_testnet(cls, value: str) -> str:
        return assert_testnet_url(value, scheme="https")

    @field_validator("delta_ws_url", "delta_ws_public_url")
    @classmethod
    def _ws_url_is_testnet(cls, value: str) -> str:
        return assert_testnet_url(value, scheme="wss")

    @field_validator("delta_read_base_url")
    @classmethod
    def _read_url_is_delta_india(cls, value: str) -> str:
        return assert_read_url(value)

    @field_validator("public_data_base_url")
    @classmethod
    def _public_data_is_https(cls, value: str) -> str:
        if urlsplit(value).scheme != "https":
            raise ValueError("PUBLIC_DATA_BASE_URL must be an https:// URL")
        return value

    def client_tokens(self) -> dict[str, SecretStr]:
        """Parse KAVACH_CLIENT_KEYS ("principal:token,principal:token") into principal -> token.

        Errors give the position of the bad entry, never its content, because the content is a secret.
        """
        if self.kavach_client_keys is None:
            return {}
        tokens: dict[str, SecretStr] = {}
        entries = self.kavach_client_keys.get_secret_value().split(",")
        for index, entry in enumerate(entries, start=1):
            principal, separator, token = (part.strip() for part in entry.partition(":"))
            if not separator or not principal or not token:
                raise ValueError(f"KAVACH_CLIENT_KEYS entry {index} is not in the form principal:token")
            if principal in tokens:
                raise ValueError(f"KAVACH_CLIENT_KEYS entry {index} repeats an earlier principal")
            tokens[principal] = SecretStr(token)
        return tokens


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Load settings once per process; raises a ValidationError unless the configuration is testnet-only."""
    return Settings()
