"""Held actions waiting for the owner's TOTP (close-all today; lane approvals and resumes reuse the same check).

A held action expires after ten minutes, so a stale approval cannot be replayed later. TOTP codes are verified with a
one-step window either side to tolerate small clock drift on the owner's phone.
"""

from __future__ import annotations

import binascii
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import pyotp

APPROVAL_TTL_SECONDS = 600.0


@dataclass
class Approval:
    id: str
    principal: str
    action: str
    symbol: str
    body: dict[str, Any]
    created_at: float
    status: str = "pending"  # pending | approved | rejected | expired
    decided_at: float | None = None
    result: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "principal": self.principal,
            "action": self.action,
            "symbol": self.symbol,
            "status": self.status,
            "created_at": self.created_at,
            "decided_at": self.decided_at,
        }


def verify_totp(secret: str | None, code: str | None) -> bool:
    """True only for a current 6-digit code from the owner's authenticator."""
    if not secret or not code or not code.isdigit() or len(code) != 6:
        return False
    try:
        return pyotp.TOTP(secret).verify(code, valid_window=1)
    except (binascii.Error, ValueError):
        return False


class ApprovalBook:
    def __init__(self, *, ttl_seconds: float = APPROVAL_TTL_SECONDS, clock: Callable[[], float] = time.time) -> None:
        self._ttl = ttl_seconds
        self._clock = clock
        self._items: dict[str, Approval] = {}

    def create(self, principal: str, action: str, symbol: str, body: dict[str, Any]) -> Approval:
        approval = Approval(
            id=secrets.token_hex(8),
            principal=principal,
            action=action,
            symbol=symbol,
            body=body,
            created_at=self._clock(),
        )
        self._items[approval.id] = approval
        return approval

    def get(self, approval_id: str) -> Approval | None:
        approval = self._items.get(approval_id)
        if approval and approval.status == "pending" and self._clock() - approval.created_at > self._ttl:
            approval.status = "expired"
        return approval

    def pending(self) -> list[Approval]:
        return [a for a in (self.get(i) for i in list(self._items)) if a is not None and a.status == "pending"]

    def resolve(self, approval_id: str, status: str, result: dict[str, Any] | None = None) -> Approval:
        approval = self._items[approval_id]
        approval.status = status
        approval.decided_at = self._clock()
        approval.result = dict(result or {})
        return approval
