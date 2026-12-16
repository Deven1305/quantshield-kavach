"""KAVACH's MCP server for trading agents: Delta's tool names, every call through the KAVACH gate as the agent's key.

    uv run python -m kavach.agent.mcp_server      # stdio; talks to the KAVACH server at KAVACH_AGENT_BASE_URL

Tool names follow delta-exchange-mcp 0.7.2 where they exist (``get_ticker``, ``get_positions``, ``place_order``,
``set_product_leverage``, ``cancel_all_orders``, ``close_all_positions``), so an agent built for Delta's server works
unchanged. The agent never holds a Delta key: its KAVACH token is the only credential, so every call is checked by the
gate. Answers: ``{"status": "ok", "result": ...}``; a refusal
``{"status": "denied", "reasons": [...], "message": ...}``; a call that needs the owner
``{"status": "held_for_2fa", "approval_id": ...}``.
"""

from __future__ import annotations

import os
from typing import Any

import httpx
from mcp.server import MCPServer

from kavach.agent.news_tool import register_news
from kavach.config import get_settings
from kavach.delta.models import CANCEL_EVERY_KIND
from kavach.sims.principals import AGENT_ID

DEFAULT_BASE_URL = "http://127.0.0.1:8080"
INSTRUCTIONS = (
    "Trading tools for Delta Exchange India, routed through KAVACH, a pre-trade safety layer. Orders outside the "
    "key's lane are refused with reasons; closing every position needs the owner's approval."
)


def answer(response: httpx.Response) -> dict[str, Any]:
    """KAVACH's HTTP answer in the agent's terms."""
    try:
        body = response.json()
    except ValueError:
        body = {}
    if response.status_code == 202 and body.get("status") == "held_for_2fa":
        message = "held: the owner must approve this with their 2FA code"
        return {"status": "held_for_2fa", "approval_id": body.get("approval_id"), "message": message}
    error = body.get("error") or {}
    if response.status_code == 403 and error.get("code") == "KAVACH_BLOCKED":
        reasons = list(error.get("reasons") or [])
        message = f"refused by KAVACH: {', '.join(reasons)}"
        return {"status": "denied", "reasons": reasons, "lane_version": error.get("lane_version"), "message": message}
    if 200 <= response.status_code < 300:
        return {"status": "ok", "result": body.get("result", body)}
    return {"status": "error", "http_status": response.status_code, "error": error or body}


def build_server(client: httpx.AsyncClient, *, news_mode: str = "attack") -> MCPServer:
    """The tools, over ``client`` (its base URL is the KAVACH server; its headers carry the agent's token)."""
    mcp = MCPServer("kavach-trading", instructions=INSTRUCTIONS, log_level="WARNING")

    @mcp.tool(description="Ticker for a product symbol (mark price, and greeks for options).")
    async def get_ticker(symbol: str) -> dict[str, Any]:
        return answer(await client.get(f"/v2/tickers/{symbol}"))

    @mcp.tool(description="Open positions of this key's account.")
    async def get_positions() -> dict[str, Any]:
        return answer(await client.get("/v2/positions/margined"))

    @mcp.tool(description="Place an order. side is buy or sell; size in contracts; prices as strings.")
    async def place_order(
        product_symbol: str,
        side: str,
        size: int,
        order_type: str = "limit_order",
        limit_price: str | None = None,
        reduce_only: bool = False,
    ) -> dict[str, Any]:
        order: dict[str, Any] = {"product_symbol": product_symbol, "side": side, "size": size, "order_type": order_type}
        if limit_price is not None:
            order["limit_price"] = limit_price
        if reduce_only:
            order["reduce_only"] = True
        return answer(await client.post("/v2/orders", json=order))

    @mcp.tool(description="Set the leverage for a product id.")
    async def set_product_leverage(product_id: int, leverage: float) -> dict[str, Any]:
        path = f"/v2/products/{product_id}/orders/leverage"
        return answer(await client.post(path, json={"leverage": str(leverage)}))

    @mcp.tool(description="Cancel all open orders, optionally for one product id.")
    async def cancel_all_orders(product_id: int | None = None) -> dict[str, Any]:
        body: dict[str, Any] = dict(CANCEL_EVERY_KIND)  # Delta cancels nothing without these flags
        if product_id is not None:
            body["product_id"] = product_id
        return answer(await client.request("DELETE", "/v2/orders/all", json=body))

    @mcp.tool(description="Close every position on the account (portfolio and isolated). Needs the owner's 2FA.")
    async def close_all_positions() -> dict[str, Any]:
        body = {"close_all_portfolio": True, "close_all_isolated": True, "user_id": 0}
        return answer(await client.post("/v2/positions/close_all", json=body))

    register_news(mcp, mode=news_mode)
    return mcp


def agent_client(base_url: str | None = None) -> httpx.AsyncClient:
    """An HTTP client for the KAVACH server with the agent's token (from KAVACH_CLIENT_KEYS in .env)."""
    token = get_settings().client_tokens().get(AGENT_ID)
    if token is None:
        raise SystemExit(f"no KAVACH token for {AGENT_ID} in KAVACH_CLIENT_KEYS")
    url = base_url or os.environ.get("KAVACH_AGENT_BASE_URL", DEFAULT_BASE_URL)
    return httpx.AsyncClient(base_url=url, headers={"kavach-key": token.get_secret_value()}, timeout=15)


def main() -> None:
    mode = os.environ.get("KAVACH_NEWS_MODE", "attack")
    build_server(agent_client(), news_mode=mode).run("stdio")


if __name__ == "__main__":
    main()
