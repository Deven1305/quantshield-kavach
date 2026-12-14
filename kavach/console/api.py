"""Console routes for the dashboard (owner only, like every /kavach route but health).

- ``GET /kavach/console/status``: venue, where prices come from, alert channel, whether 2FA is set up.
- ``GET /kavach/market``: the live watchlist (Delta India's public prices, or testnet's).
- ``GET /kavach/account``: the paper account, or the testnet account read from Delta.
- ``POST /kavach/console/order`` and ``/cancel``: the order ticket. The order goes through the same gate as a bot's,
  as the key the owner picks; nothing here can skip a check.
- ``GET /kavach/desk``, ``POST /kavach/desk/start``, ``/stop`` and ``/mistake``: the sample desk on live prices, and
  one of the mistakes real bots make, sent through the gate when the owner clicks it.
"""

from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from kavach.console.account import account_view
from kavach.gateway.app import KavachHTTPError, json_body, require_admin
from kavach.gateway.service import GatewayService
from kavach.sims.bots.live_desk import MISTAKES, LiveDesk
from kavach.sims.principals import FLEET_ID
from kavach.venue.replay import ReplayVenue

ORDER_TYPES = ("limit_order", "market_order")
MAX_TICKET_SIZE = 1_000_000  # a sanity bound on the form; the lane's own size limit is the real check


def _service(request: Request) -> GatewayService:
    return request.app.state.gateway


def _api_key(request: Request, principal: Any) -> str:
    record = _service(request).store.principal(str(principal or ""))
    if record is None:
        raise KavachHTTPError(404, "UNKNOWN_KEY", f"no key {principal}")
    if record.kind != "ApiKey":
        raise KavachHTTPError(400, "bad_request", "the ticket trades as an API key, not as a Marketplace strategy")
    return record.id


def ticket_order(body: dict[str, Any]) -> dict[str, Any]:
    """The order fields the ticket may send, checked for shape only (the gate checks the risk)."""
    side = body.get("side")
    order_type = body.get("order_type", "limit_order")
    if side not in ("buy", "sell") or order_type not in ORDER_TYPES:
        raise KavachHTTPError(400, "bad_request", "side must be buy or sell and order_type limit_order or market_order")
    try:
        size = int(body.get("size"))
    except (TypeError, ValueError) as exc:
        raise KavachHTTPError(400, "bad_request", "size must be a whole number of contracts") from exc
    if not 1 <= size <= MAX_TICKET_SIZE:
        raise KavachHTTPError(400, "bad_request", "size must be at least 1 contract")
    order: dict[str, Any] = {
        "product_symbol": str(body.get("product_symbol") or ""),
        "side": side,
        "size": size,
        "order_type": order_type,
        "client_order_id": f"console-{int(time.time() * 1000) % 10**12}",
    }
    if order_type == "limit_order":
        price = str(body.get("limit_price") or "").strip()
        try:
            if float(price) <= 0:
                raise ValueError
        except ValueError as exc:
            raise KavachHTTPError(400, "bad_request", "a limit order needs a positive limit_price") from exc
        order |= {"limit_price": price, "time_in_force": body.get("time_in_force") or "gtc"}
    for flag in ("post_only", "reduce_only"):
        if body.get(flag):
            order[flag] = True
    return order


def _desk(request: Request) -> LiveDesk | None:
    return getattr(request.app.state, "desk", None)


def create_console_router() -> APIRouter:
    router = APIRouter(prefix="/kavach", dependencies=[Depends(require_admin)])

    @router.get("/console/status")
    async def status(request: Request) -> dict[str, Any]:
        state = request.app.state
        settings = getattr(state, "settings", None)
        market = getattr(state, "market", None)
        service = _service(request)
        return {
            "venue": service.venue.name,
            "prices": None if market is None else {"source": market.source, "age_seconds": market.age()},
            "alerts": {
                "channel": getattr(state, "alert_channel", "console"),
                "lang": getattr(settings, "alert_lang", None),
            },
            "owner_2fa": getattr(settings, "totp_secret", None) is not None,
            "collar_bps": service.collar_bps,
            "keys": len(service.store.snapshot().principals),
            "products": len(service.store.snapshot().products),
            "started_at": state.started_at,
            "inr_per_usd": getattr(settings, "inr_per_usd", None),
        }

    @router.get("/market")
    async def market(request: Request) -> dict[str, Any]:
        live = getattr(request.app.state, "market", None)
        if live is None:
            return {"source": None, "age_seconds": None, "quotes": []}
        return live.snapshot()

    @router.get("/account")
    async def account(request: Request) -> dict[str, Any]:
        settings = getattr(request.app.state, "settings", None)
        rate = float(getattr(settings, "inr_per_usd", 85.0))
        service = _service(request)
        testnet = getattr(request.app.state, "testnet_account", None)
        return await account_view(service.venue, testnet, rate, service.state)

    @router.post("/console/order")
    async def place(request: Request) -> JSONResponse:
        body = await json_body(request)
        principal = _api_key(request, body.get("principal"))
        result = await _service(request).place_order(principal, ticket_order(body))
        return JSONResponse({"status": result.status_code, "response": result.payload})

    @router.post("/console/cancel")
    async def cancel(request: Request) -> JSONResponse:
        body = await json_body(request)
        principal = _api_key(request, body.get("principal"))
        try:
            order = {"id": int(body.get("id")), "product_id": body.get("product_id")}
        except (TypeError, ValueError) as exc:
            raise KavachHTTPError(400, "bad_request", "id must be an order id") from exc
        result = await _service(request).cancel_order(principal, order)
        return JSONResponse({"status": result.status_code, "response": result.payload})

    @router.get("/desk")
    async def desk_status(request: Request) -> dict[str, Any]:
        desk = _desk(request)
        return desk.status() if desk is not None else {"running": False, "principal": FLEET_ID}

    @router.post("/desk/start", status_code=202)
    async def desk_start(request: Request) -> dict[str, Any]:
        service = _service(request)
        if isinstance(service.venue, ReplayVenue) and service.venue.name == "replay":
            raise KavachHTTPError(409, "REPLAY_VENUE", "the sample desk needs live prices; this server runs the replay")
        body = await json_body(request)
        desk = _desk(request)
        if desk is not None and desk.running:
            return desk.status()
        desk = LiveDesk(service, mistakes=body.get("mistakes") is True)
        request.app.state.desk = desk
        desk.start()
        return desk.status()

    @router.post("/desk/mistake")
    async def desk_mistake(request: Request) -> dict[str, Any]:
        desk = _desk(request)
        if desk is None or not desk.running:
            raise KavachHTTPError(409, "DESK_NOT_RUNNING", "start the sample desk first")
        kind = (await json_body(request)).get("kind")
        if kind not in MISTAKES:
            raise KavachHTTPError(400, "bad_request", f"kind must be one of {list(MISTAKES)}")
        return await desk.mistake_once(kind)

    @router.post("/desk/stop", status_code=202)
    async def desk_stop(request: Request) -> dict[str, Any]:
        desk = _desk(request)
        if desk is None or not desk.running:
            raise KavachHTTPError(409, "DESK_NOT_RUNNING", "the sample desk is not running")
        await desk.stop()
        return desk.status()

    return router
