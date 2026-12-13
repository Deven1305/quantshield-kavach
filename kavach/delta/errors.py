"""Typed errors for Delta's API. Messages carry the HTTP status and Delta's error code, never keys or signatures."""

from __future__ import annotations

from typing import Any


class DeltaError(Exception):
    """Base class for every Delta API failure."""

    def __init__(self, message: str, *, status_code: int | None = None, code: str | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code


class DeltaTimeout(DeltaError):
    """No answer in time. For an order this is ambiguous: it may have reached the matching engine."""


class DeltaNetworkError(DeltaError):
    """The request could not be sent or the connection broke."""


class DeltaAuthError(DeltaError):
    """Bad key, bad or expired signature, or a key without the needed permission."""


class DeltaForbidden(DeltaAuthError):
    """Blocked before Delta's gateway (for example by the CDN when the User-Agent is missing)."""


class DeltaIPNotWhitelisted(DeltaAuthError):
    """The key is used from an IP that is not whitelisted (only Indian IPs can be whitelisted)."""


class DeltaRateLimited(DeltaError):
    """HTTP 429. ``reset_ms`` is Delta's X-RATE-LIMIT-RESET: milliseconds until the next request may go."""

    def __init__(self, message: str, *, reset_ms: int | None = None, code: str | None = None) -> None:
        super().__init__(message, status_code=429, code=code)
        self.reset_ms = reset_ms


class DeltaNotFound(DeltaError):
    """HTTP 404 (for example an unknown client_order_id)."""


class DeltaBadRequest(DeltaError):
    """Delta refused the request itself (4xx): bad parameters, insufficient margin and similar."""


class DeltaServerError(DeltaError):
    """Delta failed (5xx)."""


_AUTH_CODES = frozenset(
    {
        "invalid_api_key",
        "api_key_not_found",
        "invalid_signature",
        "signature_mismatch",
        "signature_expired",
        "expired_signature",
        "unauthorized",
        "unauthorizedapiaccess",
        "invalidapikey",
        "signatureexpired",
    }
)
_IP_CODES = frozenset({"ip_not_whitelisted_for_api_key", "ip_not_whitelisted", "ip_blocked"})


def error_code(payload: Any) -> str | None:
    """Delta sends either ``{"error": {"code": ...}}`` or ``{"error": "Name", "message": ...}``."""
    if not isinstance(payload, dict):
        return None
    error = payload.get("error")
    if isinstance(error, dict):
        code = error.get("code")
        return str(code) if code is not None else None
    if isinstance(error, str):
        return error
    return None


def error_for(status_code: int, payload: Any, *, what: str, reset_ms: int | None = None) -> DeltaError:
    """Map one failed reply to the most specific error class."""
    code = error_code(payload)
    normalized = (code or "").replace(" ", "_").lower()
    message = f"{what} failed: HTTP {status_code}" + (f" ({code})" if code else "")
    if status_code == 429:
        return DeltaRateLimited(message, reset_ms=reset_ms, code=code)
    if normalized in _IP_CODES:
        return DeltaIPNotWhitelisted(message, status_code=status_code, code=code)
    if status_code == 401 or normalized in _AUTH_CODES:
        return DeltaAuthError(message, status_code=status_code, code=code)
    if status_code == 403:
        return DeltaForbidden(message, status_code=status_code, code=code)
    if status_code == 404:
        return DeltaNotFound(message, status_code=status_code, code=code)
    if 400 <= status_code < 500:
        return DeltaBadRequest(message, status_code=status_code, code=code)
    if status_code >= 500:
        return DeltaServerError(message, status_code=status_code, code=code)
    return DeltaError(message, status_code=status_code, code=code)
