"""Dashboard routes for the drift watch: status with each key's latest reading, a key's recent history, and the
owner's false-alarm budget (changing it needs the owner's TOTP: a tiny alpha would blind the watch).

All routes need the admin token. They live outside the gateway package and only read the watcher's state.
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, Request

from kavach.gateway.app import KavachHTTPError, json_body, require_admin, require_owner
from kavach.watch.log import WatchLog
from kavach.watch.run import Watcher


def _watcher(request: Request) -> Watcher:
    watcher = getattr(request.app.state, "watcher", None)
    if watcher is None:
        raise KavachHTTPError(503, "WATCH_NOT_READY")
    return watcher


def create_watch_router() -> APIRouter:
    router = APIRouter(prefix="/kavach/watch", dependencies=[Depends(require_admin)])

    @router.get("")
    async def status(request: Request) -> dict[str, Any]:
        watcher = _watcher(request)
        return watcher.status() | {"latest": watcher.latest}

    @router.get("/{key}/history")
    async def history(key: str, request: Request, limit: int = 600) -> list[dict[str, Any]]:
        log: WatchLog | None = getattr(request.app.state, "watch_log", None)
        if log is None:
            return []
        return await asyncio.to_thread(log.rows, key, limit=max(1, min(limit, 7200)))

    @router.post("/{key}/alpha", dependencies=[Depends(require_owner)])
    async def set_alpha(key: str, request: Request) -> dict[str, Any]:
        body = await json_body(request)
        alpha = body.get("alpha")
        if not isinstance(alpha, int | float) or isinstance(alpha, bool) or not 0 < alpha < 0.5:
            raise KavachHTTPError(400, "bad_request", "alpha must be a number between 0 and 0.5")
        if not request.app.state.gateway.verify_owner_code(str(body.get("code") or "")):
            raise KavachHTTPError(403, "TOTP_INVALID", "invalid TOTP code")
        watcher = _watcher(request)
        watcher.set_alpha(key, float(alpha))
        return {"key": key, "alpha": watcher.alpha_for(key), "calibrating": True}

    return router
