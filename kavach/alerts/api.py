"""The dashboard's view of the alerts sent (newest last), behind the admin token."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request

from kavach.gateway.app import require_admin


def create_alerts_router() -> APIRouter:
    router = APIRouter(prefix="/kavach/alerts", dependencies=[Depends(require_admin)])

    @router.get("")
    async def recent(request: Request, limit: int = 50) -> list[dict[str, Any]]:
        dispatcher = getattr(request.app.state, "alerts", None)
        return [] if dispatcher is None else dispatcher.sent[-max(1, min(limit, 500)) :]

    return router
