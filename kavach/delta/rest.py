"""Async REST client for Delta Exchange India, built for safety rather than convenience.

- Every signed call goes through ``kavach.delta.signing`` (Delta India testnet only) and the weight-based limiter.
- GETs may retry with backoff. ``POST /v2/orders`` is retried only when it carries a ``client_order_id``, and only
  after looking the order up first, so a timeout can never create a duplicate order (the bug our demo bot has).
- Methods return Delta's JSON unchanged (``{"success": true, "result": ...}``) so the gateway can pass it through.
- Errors are typed (``kavach.delta.errors``) and never contain keys, secrets or signatures.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

import httpx

from kavach.delta.errors import DeltaAuthError, DeltaNetworkError, DeltaNotFound, DeltaTimeout, error_for
from kavach.delta.ratelimit import RateLimiter, weight_for
from kavach.delta.signing import USER_AGENT, ProductionSigningRefused, encode_body, encode_query, sign

CANDLES_PER_CALL = 2000
RESOLUTION_SECONDS = {
    "1m": 60,
    "3m": 180,
    "5m": 300,
    "15m": 900,
    "30m": 1800,
    "1h": 3600,
    "2h": 7200,
    "4h": 14400,
    "6h": 21600,
    "1d": 86400,
    "1w": 604800,
}


@dataclass(frozen=True)
class DeltaReply:
    """One HTTP exchange with Delta: status, parsed JSON (or None) and X-RATE-LIMIT-RESET if sent."""

    status_code: int
    payload: Any
    rate_limit_reset_ms: int | None = None

    @property
    def ok(self) -> bool:
        if not 200 <= self.status_code < 300:
            return False
        return not (isinstance(self.payload, dict) and self.payload.get("success") is False)


def _int_or_none(value: str | None) -> int | None:
    try:
        return int(float(value)) if value is not None else None
    except ValueError:
        return None


class DeltaRest:
    """Thin async client. Construct with a testnet base URL and keys for signed calls; public GETs need no keys."""

    def __init__(
        self,
        base_url: str,
        api_key: str | None = None,
        api_secret: str | None = None,
        *,
        client: httpx.AsyncClient | None = None,
        limiter: RateLimiter | None = None,
        get_retries: int = 2,
        backoff_seconds: float = 0.25,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        read_only: bool = False,
    ) -> None:
        self._base = base_url.rstrip("/")
        self._key = api_key
        self._secret = api_secret
        self._client = client or httpx.AsyncClient(timeout=httpx.Timeout(5.0, connect=3.0))
        self._owns_client = client is None
        self.limiter = limiter or RateLimiter()
        self._get_retries = get_retries
        self._backoff = backoff_seconds
        self._sleep = sleep
        # A read-only client sends nothing but GETs, and only it may sign for Delta India production (the trader's
        # own account, read with a read-only key).
        self._read_only = read_only

    async def __aenter__(self) -> DeltaRest:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    @property
    def base_url(self) -> str:
        return self._base

    @property
    def can_sign(self) -> bool:
        return bool(self._key and self._secret)

    # ------------------------------------------------------------------ transport

    async def send(
        self,
        method: str,
        path: str,
        *,
        query: Mapping[str, Any] | None = None,
        body: Mapping[str, Any] | list[Any] | None = None,
        signed: bool = True,
    ) -> DeltaReply:
        """One request, no retry. Raises only for transport failures; any HTTP status comes back as a DeltaReply."""
        verb = method.upper()
        if self._read_only and verb != "GET":
            raise ProductionSigningRefused(f"{verb} {path} refused: this client is read-only")
        await self.limiter.acquire(weight_for(verb, path))
        if signed:
            if not (self._key and self._secret):
                raise DeltaAuthError(f"{verb} {path} needs an API key and secret")
            signed_request = sign(
                verb,
                path,
                base_url=self._base,
                api_key=self._key,
                api_secret=self._secret,
                query=query,
                body=body,
                read_only_production=self._read_only,
            )
            headers, query_string, content = signed_request.headers, signed_request.query_string, signed_request.body
        else:
            headers = {"User-Agent": USER_AGENT, "Accept": "application/json", "Content-Type": "application/json"}
            query_string, content = encode_query(query), encode_body(body)
        try:
            response = await self._client.request(
                verb, self._base + path + query_string, content=content or None, headers=headers
            )
        except httpx.TimeoutException as exc:
            raise DeltaTimeout(f"{verb} {path} timed out") from exc
        except httpx.TransportError as exc:
            raise DeltaNetworkError(f"{verb} {path} failed: {type(exc).__name__}") from exc
        try:
            payload = response.json() if response.content else None
        except ValueError:
            payload = None
        reset_ms = _int_or_none(response.headers.get("X-RATE-LIMIT-RESET"))
        if response.status_code == 429:
            self.limiter.pause_for_reset(reset_ms if reset_ms is not None else 1000)
        return DeltaReply(response.status_code, payload, reset_ms)

    async def _checked(
        self,
        method: str,
        path: str,
        *,
        query: Mapping[str, Any] | None = None,
        body: Mapping[str, Any] | list[Any] | None = None,
        signed: bool = True,
    ) -> Any:
        reply = await self.send(method, path, query=query, body=body, signed=signed)
        if not reply.ok:
            raise error_for(
                reply.status_code, reply.payload, what=f"{method} {path}", reset_ms=reply.rate_limit_reset_ms
            )
        return reply.payload

    async def _get(self, path: str, query: Mapping[str, Any] | None = None, *, signed: bool = True) -> Any:
        """GETs are safe to repeat: retry transport failures and 5xx with exponential backoff."""
        attempt = 0
        while True:
            try:
                reply = await self.send("GET", path, query=query, signed=signed)
                if reply.status_code < 500 or attempt >= self._get_retries:
                    if not reply.ok:
                        raise error_for(
                            reply.status_code, reply.payload, what=f"GET {path}", reset_ms=reply.rate_limit_reset_ms
                        )
                    return reply.payload
            except (DeltaTimeout, DeltaNetworkError):
                if attempt >= self._get_retries:
                    raise
            await self._sleep(self._backoff * (2**attempt))
            attempt += 1

    @staticmethod
    def result(payload: Any) -> Any:
        """The ``result`` field of a Delta reply."""
        return payload.get("result") if isinstance(payload, dict) else None

    # ------------------------------------------------------------------ market data (public)

    async def get_products(self, *, contract_types: list[str] | None = None, states: list[str] | None = None) -> list:
        """All products, following Delta's ``after`` cursor."""
        products: list = []
        after: str | None = None
        while True:
            query: dict[str, Any] = {
                "contract_types": contract_types,
                "states": states,
                "page_size": 500,
                "after": after,
            }
            payload = await self._get("/v2/products", query, signed=False)
            products.extend(self.result(payload) or [])
            after = (payload.get("meta") or {}).get("after") if isinstance(payload, dict) else None
            if not after:
                return products

    async def get_product(self, symbol: str) -> Any:
        return await self._get(f"/v2/products/{symbol}", signed=False)

    async def get_ticker(self, symbol: str) -> Any:
        return await self._get(f"/v2/tickers/{symbol}", signed=False)

    async def get_tickers(
        self, *, contract_types: list[str] | None = None, underlying_asset_symbols: list[str] | None = None
    ) -> Any:
        query = {"contract_types": contract_types, "underlying_asset_symbols": underlying_asset_symbols}
        return await self._get("/v2/tickers", query, signed=False)

    async def get_orderbook(self, symbol: str, *, depth: int | None = None) -> Any:
        return await self._get(f"/v2/l2orderbook/{symbol}", {"depth": depth}, signed=False)

    async def get_candles(self, symbol: str, resolution: str, start: int, end: int) -> list[dict]:
        """Candles between Unix seconds ``start`` and ``end``, paging past Delta's 2,000-per-call limit."""
        step = RESOLUTION_SECONDS[resolution] * CANDLES_PER_CALL
        by_time: dict[int, dict] = {}
        chunk_start = start
        while chunk_start < end:
            chunk_end = min(chunk_start + step, end)
            query = {"resolution": resolution, "symbol": symbol, "start": chunk_start, "end": chunk_end}
            payload = await self._get("/v2/history/candles", query, signed=False)
            for candle in self.result(payload) or []:
                by_time[int(candle["time"])] = candle
            chunk_start = chunk_end
        return [by_time[t] for t in sorted(by_time)]

    # ------------------------------------------------------------------ orders

    async def place_order(self, order: Mapping[str, Any]) -> Any:
        """Place one order. Never resent unless it has a client_order_id and a lookup shows it did not arrive."""
        body = dict(order)
        client_order_id = body.get("client_order_id")
        try:
            reply = await self.send("POST", "/v2/orders", body=body)
        except (DeltaTimeout, DeltaNetworkError):
            if not client_order_id:
                raise  # the first request may have reached the matching engine: resending could duplicate it
            existing = await self.get_order_by_client_id(str(client_order_id))
            if existing is not None:
                return {"success": True, "result": existing}
            reply = await self.send("POST", "/v2/orders", body=body)
        if not reply.ok:
            raise error_for(
                reply.status_code, reply.payload, what="POST /v2/orders", reset_ms=reply.rate_limit_reset_ms
            )
        return reply.payload

    async def get_order_by_client_id(self, client_order_id: str) -> Any | None:
        try:
            payload = await self._get(f"/v2/orders/client_order_id/{client_order_id}")
        except DeltaNotFound:
            return None
        return self.result(payload)

    async def edit_order(self, order: Mapping[str, Any]) -> Any:
        return await self._checked("PUT", "/v2/orders", body=dict(order))

    async def cancel_order(
        self, *, product_id: int, order_id: int | None = None, client_order_id: str | None = None
    ) -> Any:
        if order_id is None and client_order_id is None:
            raise ValueError("cancel_order needs order_id or client_order_id")
        body: dict[str, Any] = {"product_id": product_id}
        if order_id is not None:
            body["id"] = order_id
        if client_order_id is not None:
            body["client_order_id"] = client_order_id
        return await self._checked("DELETE", "/v2/orders", body=body)

    async def cancel_all(
        self,
        *,
        product_id: int | None = None,
        contract_types: list[str] | None = None,
        cancel_limit_orders: bool = True,
        cancel_stop_orders: bool = True,
        cancel_reduce_only_orders: bool = True,
    ) -> Any:
        """Cancel open orders for one product, a set of contract types, or (neither given) everything."""
        body: dict[str, Any] = {
            "cancel_limit_orders": cancel_limit_orders,
            "cancel_stop_orders": cancel_stop_orders,
            "cancel_reduce_only_orders": cancel_reduce_only_orders,
        }
        if product_id is not None:
            body["product_id"] = product_id
        elif contract_types:
            body["contract_types"] = ",".join(contract_types)
        return await self._checked("DELETE", "/v2/orders/all", body=body)

    async def get_open_orders(self, *, product_ids: list[int] | None = None, states: str = "open,pending") -> Any:
        return await self._get("/v2/orders", {"product_ids": product_ids, "states": states})

    # ------------------------------------------------------------------ positions and leverage

    async def get_positions(self, *, product_id: int | None = None, underlying_asset_symbol: str | None = None) -> Any:
        if (product_id is None) == (underlying_asset_symbol is None):
            raise ValueError("get_positions needs exactly one of product_id or underlying_asset_symbol")
        return await self._get(
            "/v2/positions", {"product_id": product_id, "underlying_asset_symbol": underlying_asset_symbol}
        )

    async def get_margined_positions(
        self, *, product_ids: list[int] | None = None, contract_types: list[str] | None = None
    ) -> Any:
        return await self._get("/v2/positions/margined", {"product_ids": product_ids, "contract_types": contract_types})

    async def set_leverage(self, product_id: int, leverage: int | float | str) -> Any:
        return await self._checked(
            "POST", f"/v2/products/{product_id}/orders/leverage", body={"leverage": str(leverage)}
        )

    async def get_trading_preferences(self) -> Any:
        return await self._get("/v2/users/trading_preferences")

    async def close_all_positions(self, *, confirm: bool = False, user_id: int | None = None) -> Any:
        """Close EVERY position on the account. Refuses unless ``confirm=True``; never retried."""
        if not confirm:
            raise ValueError("close_all_positions closes every position on the account; pass confirm=True")
        if user_id is None:
            user_id = int(self.result(await self.get_trading_preferences())["user_id"])
        body = {"close_all_portfolio": True, "close_all_isolated": True, "user_id": user_id}
        return await self._checked("POST", "/v2/positions/close_all", body=body)

    async def get_wallet_balances(self) -> Any:
        return await self._get("/v2/wallet/balances")

    async def get_fills(self, *, page_size: int = 20) -> Any:
        """The account's latest fills (weight 10: read on demand, not polled fast)."""
        return await self._get("/v2/fills", {"page_size": page_size})

    async def get_rate_limit_quota(self) -> Any:
        return await self._get("/v2/rate_limits/quota", signed=self.can_sign)

    # ------------------------------------------------------------------ dead man's switch

    async def heartbeat_create(
        self,
        heartbeat_id: str,
        *,
        product_symbols: list[str] | None = None,
        contract_types: list[str] | None = None,
        underlying_assets: list[str] | None = None,
        unhealthy_count: int = 1,
        default_ttl_ms: int = 15_000,
    ) -> Any:
        """Register a heartbeat whose expiry cancels open orders (impact ``products`` or ``contracts``).

        Delta answers ``bad_schema`` without ``default_ttl`` (checked on testnet, 16 Dec 2026), although only its docs'
        example shows the field. Creating an id that exists is accepted, so a restarted server simply re-creates it."""
        if not product_symbols and not contract_types:
            raise ValueError("heartbeat_create needs product_symbols or contract_types")
        body: dict[str, Any] = {
            "heartbeat_id": heartbeat_id,
            "impact": "products" if product_symbols else "contracts",
            "default_ttl": int(default_ttl_ms),
            "config": [{"action": "cancel_orders", "unhealthy_count": unhealthy_count}],
        }
        if product_symbols:
            body["product_symbols"] = product_symbols
        else:
            body["contract_types"] = contract_types
            if underlying_assets:
                body["underlying_assets"] = underlying_assets
        return await self._checked("POST", "/v2/heartbeat/create", body=body)

    async def heartbeat_ack(self, heartbeat_id: str, ttl_ms: int) -> Any:
        """Keep the heartbeat alive for ``ttl_ms`` milliseconds; ``0`` disables it."""
        return await self._checked("POST", "/v2/heartbeat", body={"heartbeat_id": heartbeat_id, "ttl": int(ttl_ms)})

    async def heartbeat_get(self, heartbeat_id: str | None = None) -> Any:
        return await self._get("/v2/heartbeat", {"heartbeat_id": heartbeat_id})
