"""An offline venue that answers in Delta's shapes and never trades.

Used when no testnet key is configured and in tests: orders are accepted and rest as open orders (nothing fills), and
every forwarded call is recorded, so a test or the agent scenario can assert that zero orders reached the venue.
"""

from __future__ import annotations

import itertools
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from kavach.delta.models import Product, cancel_all_covers
from kavach.venue.base import VenueReply


@dataclass(frozen=True)
class RecordedCall:
    method: str
    path: str
    body: Any


def product_json(product: Product) -> dict[str, Any]:
    return {
        "id": product.id,
        "symbol": product.symbol,
        "contract_type": product.contract_type,
        "contract_value": str(product.contract_value),
        "tick_size": str(product.tick_size),
        "underlying_asset": {"symbol": product.underlying},
        "strike_price": str(product.strike_price) if product.strike_price is not None else None,
        "settlement_time": product.settlement_time,
        "state": product.state,
    }


def _ok(result: Any) -> VenueReply:
    return VenueReply(200, {"success": True, "result": result})


def _error(status: int, code: str) -> VenueReply:
    return VenueReply(status, {"success": False, "error": {"code": code}})


class DryRunVenue:
    name = "dry-run"

    def __init__(self, products: Iterable[Product], *, marks: Mapping[str, Decimal] | None = None) -> None:
        self._products = list(products)
        self._by_symbol = {p.symbol: p for p in self._products}
        self._by_id = {p.id: p for p in self._products}
        self._marks = dict(marks or {})
        self._orders: dict[int, dict[str, Any]] = {}
        self._ids = itertools.count(1_000_001)
        self.calls: list[RecordedCall] = []

    @property
    def order_calls(self) -> list[RecordedCall]:
        """Calls that would have created or changed exposure upstream."""
        return [c for c in self.calls if c.method in ("POST", "PUT") and not c.path.endswith("/heartbeat")]

    async def load_products(self) -> list[Product]:
        return list(self._products)

    async def aclose(self) -> None:
        return None

    def _product(self, body: Mapping[str, Any]) -> Product | None:
        if body.get("product_symbol") in self._by_symbol:
            return self._by_symbol[body["product_symbol"]]
        if body.get("product_id") is not None:
            return self._by_id.get(int(body["product_id"]))
        return None

    def _new_order(self, body: Mapping[str, Any], product: Product) -> dict[str, Any]:
        order_id = next(self._ids)
        is_market = body.get("order_type") == "market_order"
        order = {
            "id": order_id,
            "product_id": product.id,
            "product_symbol": product.symbol,
            "size": int(body.get("size") or 0),
            "unfilled_size": 0 if is_market else int(body.get("size") or 0),
            "side": body.get("side"),
            "order_type": body.get("order_type", "limit_order"),
            "limit_price": body.get("limit_price"),
            "time_in_force": body.get("time_in_force", "gtc"),
            "post_only": bool(body.get("post_only", False)),
            "reduce_only": bool(body.get("reduce_only", False)),
            "client_order_id": body.get("client_order_id"),
            "state": "closed" if is_market else "open",
            "created_at": str(int(time.time() * 1_000_000)),
        }
        self._orders[order_id] = order
        return order

    async def forward(
        self, method: str, path: str, *, query: Mapping[str, Any] | None = None, body: Any = None
    ) -> VenueReply:
        verb = method.upper()
        self.calls.append(RecordedCall(verb, path, body))
        data: Mapping[str, Any] = body if isinstance(body, Mapping) else {}
        if verb == "POST" and path == "/v2/orders":
            product = self._product(data)
            return _ok(self._new_order(data, product)) if product else _error(400, "invalid_product")
        if verb == "POST" and path == "/v2/orders/batch":
            product = self._product(data)
            if product is None:
                return _error(400, "invalid_product")
            return _ok([self._new_order(order, product) for order in data.get("orders", [])])
        if verb == "PUT" and path == "/v2/orders":
            order = self._orders.get(int(data.get("id", -1)))
            if order is None or order["state"] != "open":
                return _error(400, "order_not_open")
            for key in ("size", "limit_price"):
                if key in data:
                    order[key] = data[key]
            return _ok(order)
        if verb == "DELETE" and path == "/v2/orders":
            order = self._find(data)
            if order is None or order["state"] != "open":
                return _error(400, "order_not_open")
            order["state"] = "cancelled"
            return _ok(order)
        if verb == "DELETE" and path == "/v2/orders/all":
            for order in self._open(data.get("product_id")):
                if cancel_all_covers(order, dict(data)):  # as Delta: no flag set, nothing cancelled
                    order["state"] = "cancelled"
            return VenueReply(200, {"success": True})
        if verb == "GET" and path == "/v2/orders":
            return _ok(self._open(None))
        if verb == "GET" and path in ("/v2/positions", "/v2/positions/margined"):
            return _ok([] if path.endswith("margined") else {"size": 0, "entry_price": None})
        if verb == "GET" and path == "/v2/products":
            return _ok([product_json(p) for p in self._products])
        if verb == "GET" and path.startswith("/v2/tickers"):
            return self._tickers(path)
        if verb == "POST" and path.startswith("/v2/products/") and path.endswith("/orders/leverage"):
            return _ok({"leverage": data.get("leverage"), "product_id": int(path.split("/")[3])})
        if verb == "POST" and path == "/v2/positions/close_all":
            return _ok({"skipped_products": []})
        return _error(404, "not_found")

    def _find(self, data: Mapping[str, Any]) -> dict[str, Any] | None:
        if data.get("id") is not None:
            return self._orders.get(int(data["id"]))
        coid = data.get("client_order_id")
        return next((o for o in self._orders.values() if coid and o["client_order_id"] == coid), None)

    def _open(self, product_id: Any) -> list[dict[str, Any]]:
        return [
            o
            for o in self._orders.values()
            if o["state"] == "open" and (product_id is None or o["product_id"] == int(product_id))
        ]

    def _tickers(self, path: str) -> VenueReply:
        def ticker(symbol: str) -> dict[str, Any]:
            mark = self._marks.get(symbol)
            return {"symbol": symbol, "mark_price": str(mark) if mark is not None else None}

        parts = path.split("/")
        if len(parts) == 4:
            symbol = parts[3]
            return _ok(ticker(symbol)) if symbol in self._by_symbol else _error(404, "not_found")
        return _ok([ticker(p.symbol) for p in self._products])
