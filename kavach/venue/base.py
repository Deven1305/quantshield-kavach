"""The Venue protocol: where the gateway sends allowed actions.

A venue speaks Delta's REST shapes (``forward`` returns Delta's status and JSON unchanged), so the gateway logic is the
same whether orders go to Delta India testnet, the offline dry-run venue or the replay simulator.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from kavach.delta.models import Product


@dataclass(frozen=True)
class VenueReply:
    status_code: int
    payload: Any

    @property
    def ok(self) -> bool:
        if not 200 <= self.status_code < 300:
            return False
        return not (isinstance(self.payload, dict) and self.payload.get("success") is False)

    @property
    def result(self) -> Any:
        return self.payload.get("result") if isinstance(self.payload, dict) else None


class Venue(Protocol):
    name: str

    async def load_products(self) -> list[Product]: ...

    async def forward(
        self, method: str, path: str, *, query: Mapping[str, Any] | None = None, body: Any = None
    ) -> VenueReply: ...

    async def aclose(self) -> None: ...
