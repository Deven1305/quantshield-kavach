"""Dashboard routes for lanes: the card, learning a draft, editing it, and approving it with the owner's TOTP.

Every route needs the admin token (a router dependency, so no route can forget it); approval also needs a current
TOTP code. The routes live outside the gateway package (lane learning uses numpy) and reach the gate only through the
lane service's entity swap.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, Request

from kavach.gateway.app import KavachHTTPError, json_body, require_admin, require_owner
from kavach.lanes.service import LaneError, LaneService


def _lanes(request: Request) -> LaneService:
    service = getattr(request.app.state, "lanes", None)
    if service is None:
        raise KavachHTTPError(503, "LANES_NOT_READY")
    return service


def _guard[T](call: Callable[[], T]) -> T:
    try:
        return call()
    except LaneError as exc:
        raise KavachHTTPError(exc.status, exc.code, str(exc)) from exc


def create_lane_router() -> APIRouter:
    router = APIRouter(prefix="/kavach/lanes", dependencies=[Depends(require_admin)])

    @router.get("")
    async def overview(request: Request) -> list[dict[str, Any]]:
        return _lanes(request).overview()

    @router.get("/{key}/card")
    async def card(key: str, request: Request) -> dict[str, Any]:
        lanes = _lanes(request)
        return _guard(lambda: lanes.card(key))

    @router.get("/{key}/history")
    async def history(key: str, request: Request) -> list[dict[str, Any]]:
        return [v.as_dict() for v in _lanes(request).store.history(key)]

    @router.post("/{key}/learn", dependencies=[Depends(require_owner)])
    async def learn(key: str, request: Request) -> dict[str, Any]:
        lanes = _lanes(request)
        _guard(lambda: lanes.learn(key))
        return lanes.card(key)

    @router.post("/{key}/edit", dependencies=[Depends(require_owner)])
    async def edit(key: str, request: Request) -> dict[str, Any]:
        body = await json_body(request)
        changes = body.get("changes")
        if not isinstance(changes, dict) or not changes:
            raise KavachHTTPError(400, "bad_request", "send {'changes': {field: value}}")
        lanes = _lanes(request)
        _guard(lambda: lanes.edit(key, changes))
        return lanes.card(key)

    @router.post("/{key}/approve", dependencies=[Depends(require_owner)])
    async def approve(key: str, request: Request) -> dict[str, Any]:
        body = await json_body(request)
        version = body.get("version")
        if not isinstance(version, int) or isinstance(version, bool):
            raise KavachHTTPError(400, "bad_request", "send the version to approve")
        lanes = _lanes(request)
        _guard(lambda: lanes.approve(key, version, code=str(body.get("code") or "")))
        return lanes.card(key)

    return router
