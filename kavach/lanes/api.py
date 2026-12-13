"""Dashboard routes for lanes: the card, learning a draft, editing it, and approving it with the owner's TOTP.

Every route needs the admin token; approval also needs a current TOTP code. The routes live outside the gateway
package (lane learning uses numpy) and reach the gate only through the lane service's entity swap.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from kavach.gateway.app import KavachHTTPError, json_body, require_admin
from kavach.lanes.service import LaneError, LaneService


def _lanes(request: Request) -> LaneService:
    service = getattr(request.app.state, "lanes", None)
    if service is None:
        raise KavachHTTPError(503, "LANES_NOT_READY")
    return service


def _guard(call):
    try:
        return call()
    except LaneError as exc:
        status = 403 if "TOTP" in str(exc) else 404 if "unknown" in str(exc) or "no " in str(exc) else 400
        raise KavachHTTPError(status, "LANE_REFUSED", str(exc)) from exc


def create_lane_router() -> APIRouter:
    router = APIRouter(prefix="/kavach/lanes")

    @router.get("")
    async def overview(request: Request) -> list[dict[str, Any]]:
        require_admin(request)
        return _lanes(request).overview()

    @router.get("/{key}/card")
    async def card(key: str, request: Request) -> dict[str, Any]:
        require_admin(request)
        lanes = _lanes(request)
        return _guard(lambda: lanes.card(key))

    @router.get("/{key}/history")
    async def history(key: str, request: Request) -> list[dict[str, Any]]:
        require_admin(request)
        return [v.as_dict() for v in _lanes(request).store.history(key)]

    @router.post("/{key}/learn")
    async def learn(key: str, request: Request) -> dict[str, Any]:
        require_admin(request)
        lanes = _lanes(request)
        _guard(lambda: lanes.learn(key))
        return lanes.card(key)

    @router.post("/{key}/edit")
    async def edit(key: str, request: Request) -> dict[str, Any]:
        require_admin(request)
        body = await json_body(request)
        changes = body.get("changes")
        if not isinstance(changes, dict) or not changes:
            raise KavachHTTPError(400, "bad_request", "send {'changes': {field: value}}")
        lanes = _lanes(request)
        _guard(lambda: lanes.edit(key, changes))
        return lanes.card(key)

    @router.post("/{key}/approve")
    async def approve(key: str, request: Request) -> dict[str, Any]:
        require_admin(request)
        body = await json_body(request)
        version = body.get("version")
        if not isinstance(version, int):
            raise KavachHTTPError(400, "bad_request", "send the version to approve")
        lanes = _lanes(request)
        _guard(lambda: lanes.approve(key, version, code=str(body.get("code") or "")))
        return lanes.card(key)

    return router
