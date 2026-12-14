"""Request signing for Delta Exchange India (REST and private WebSocket).

Delta authenticates a request with a hex HMAC-SHA256 over ``method + timestamp + path + query string + body``. The body
must be serialized once and that exact string both signed and sent, so ``sign`` returns the strings to put on the wire.
Signing refuses every host that is not Delta India testnet, with one exception the caller must ask for by name: a GET to
Delta India production (``api.india.delta.exchange``) with a read-only key, to read the trader's own account. Any other
method to production is refused even then. This is the second line of defence after ``kavach.config``, and it runs
before any signature is computed.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote_plus, urlsplit

from kavach.config import PRODUCTION_READ_HOST, TESTNET_HOST_SUFFIX, is_production_host

USER_AGENT = "kavach/0.1"


class ProductionSigningRefused(RuntimeError):
    """Raised instead of signing for any host that is not Delta India testnet."""


@dataclass(frozen=True)
class SignedRequest:
    """Headers plus the exact query string and body that were signed; send these strings unchanged."""

    headers: dict[str, str] = field(repr=False)
    query_string: str
    body: str = field(repr=False)


def assert_signable_host(url: str, *, method: str | None = None, read_only_production: bool = False) -> str:
    """Return the host of ``url`` if KAVACH may sign for it, else raise ProductionSigningRefused.

    Testnet hosts pass. Delta India production passes only for a GET with ``read_only_production`` set by a read-only
    client: never an order, a cancel, a leverage change or a close-all, whatever the key's permissions."""
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    if host.endswith(TESTNET_HOST_SUFFIX) and not is_production_host(host):
        return host
    if read_only_production and host == PRODUCTION_READ_HOST and (method or "").upper() == "GET":
        return host
    raise ProductionSigningRefused(
        f"refusing to sign {(method or 'a request').upper()} for {host or 'an empty host'}: KAVACH signs only for "
        "Delta India testnet, and reads (GET) of the trader's own Delta India account with a read-only key"
    )


def _query_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list | tuple | set):
        return ",".join(_query_value(item) for item in value)
    return str(value)


def encode_query(query: Mapping[str, Any] | str | None) -> str:
    """``""`` or ``"?k=v&k2=v2"`` with values encoded the way Delta's official client does (quote_plus)."""
    if not query:
        return ""
    if isinstance(query, str):
        return query if query.startswith("?") else f"?{query}"
    pairs = [f"{key}={quote_plus(_query_value(value))}" for key, value in query.items() if value is not None]
    return "?" + "&".join(pairs) if pairs else ""


def encode_body(body: Mapping[str, Any] | list[Any] | None) -> str:
    """Compact JSON, serialized once; the same string is signed and sent."""
    if body is None:
        return ""
    return json.dumps(body, separators=(",", ":"))


def hmac_hex(secret: str, payload: str) -> str:
    return hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()


def _timestamp(timestamp: int | None) -> str:
    return str(int(time.time()) if timestamp is None else int(timestamp))


def sign(
    method: str,
    path: str,
    *,
    base_url: str,
    api_key: str,
    api_secret: str,
    query: Mapping[str, Any] | str | None = None,
    body: Mapping[str, Any] | list[Any] | None = None,
    timestamp: int | None = None,
    read_only_production: bool = False,
) -> SignedRequest:
    """Sign one REST request. ``path`` includes the ``/v2`` prefix; ``timestamp`` is Unix seconds (default: now)."""
    verb = method.upper()
    assert_signable_host(base_url, method=verb, read_only_production=read_only_production)
    ts = _timestamp(timestamp)
    query_string = encode_query(query)
    body_string = encode_body(body)
    headers = {
        "api-key": api_key,
        "timestamp": ts,
        "signature": hmac_hex(api_secret, verb + ts + path + query_string + body_string),
        "User-Agent": USER_AGENT,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    return SignedRequest(headers=headers, query_string=query_string, body=body_string)


def websocket_auth_message(
    *, ws_url: str, api_key: str, api_secret: str, timestamp: int | None = None
) -> dict[str, Any]:
    """The ``key-auth`` message for Delta's private socket: signature over ``"GET" + timestamp + "/live"``."""
    assert_signable_host(ws_url)
    ts = _timestamp(timestamp)
    return {
        "type": "key-auth",
        "payload": {"api-key": api_key, "timestamp": ts, "signature": hmac_hex(api_secret, "GET" + ts + "/live")},
    }
