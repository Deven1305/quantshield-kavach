"""Delta India testnet as a venue: forwards allowed actions through the signed REST client, unchanged.

Forwarding is single-shot on purpose. A proxy that retried orders on a timeout could create duplicates; the timeout is
returned to the bot as an error instead, and the bot decides (with its client_order_id) what to do.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from kavach.delta.errors import DeltaNetworkError, DeltaTimeout
from kavach.delta.models import Product
from kavach.delta.rest import DeltaRest
from kavach.venue.base import VenueReply


class DeltaTestnetVenue:
    name = "delta-testnet"

    def __init__(self, rest: DeltaRest) -> None:
        self._rest = rest

    @property
    def rest(self) -> DeltaRest:
        return self._rest

    async def load_products(self) -> list[Product]:
        return [Product.from_api(p) for p in await self._rest.get_products(states=["live"])]

    async def forward(
        self, method: str, path: str, *, query: Mapping[str, Any] | None = None, body: Any = None
    ) -> VenueReply:
        try:
            reply = await self._rest.send(method, path, query=query, body=body, signed=True)
        except DeltaTimeout:
            return VenueReply(504, {"success": False, "error": {"code": "upstream_timeout"}})
        except DeltaNetworkError:
            return VenueReply(502, {"success": False, "error": {"code": "upstream_unreachable"}})
        return VenueReply(reply.status_code, reply.payload)

    async def aclose(self) -> None:
        await self._rest.aclose()
