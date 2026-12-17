"""Owner routes for the ladder: its state with recent transitions and actions, the heartbeat's health, a resume with
the owner's TOTP, and setting a mode directly (freeze, or forcing L3 or L4 in a demo).

Raising a mode needs only the admin token, except L4: forcing a flatten closes the key's positions, so like close-all
it needs the owner's TOTP (the ladder's own L4 needs none: the owner opted in on the lane). Lowering a key out of L3, L4
or FROZEN_2FA needs the owner's TOTP, the same rule as the ladder's own exits.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request

from kavach.actions.runner import LadderRunner
from kavach.gateway.app import KavachHTTPError, json_body, require_admin, require_owner
from kavach.watch.ladder import L4, NORMAL, RANK, STICKY


def _runner(request: Request) -> LadderRunner:
    runner = getattr(request.app.state, "ladder", None)
    if runner is None:
        raise KavachHTTPError(503, "LADDER_NOT_READY")
    return runner


def _known(request: Request, key: str) -> None:
    if request.app.state.gateway.store.principal(key) is None:
        raise KavachHTTPError(404, "UNKNOWN_KEY", f"no key {key}")


def _check_code(request: Request, body: dict[str, Any]) -> None:
    if not request.app.state.gateway.verify_owner_code(str(body.get("code") or "")):
        raise KavachHTTPError(403, "TOTP_INVALID", "invalid TOTP code")


def create_actions_router() -> APIRouter:
    router = APIRouter(prefix="/kavach", dependencies=[Depends(require_admin)])

    @router.get("/ladder")
    async def ladder(request: Request) -> dict[str, Any]:
        runner = _runner(request)
        keeper = getattr(request.app.state, "heartbeat", None)
        action_log = getattr(request.app.state, "action_log", None)
        recent = action_log.recent(50) if action_log is not None else {"ladder": [], "actions": []}
        return {
            "modes": runner.ladder.modes(),
            "throttles": runner.engine.throttles.active(),
            "heartbeat": keeper.status() if keeper is not None else None,
            **recent,
        }

    @router.post("/keys/{key}/resume", dependencies=[Depends(require_owner)])
    async def resume(key: str, request: Request) -> dict[str, Any]:
        _known(request, key)
        body = await json_body(request)
        _check_code(request, body)
        transition = _runner(request).resume(key)
        return {"key": key, "mode": NORMAL, "changed": transition is not None}

    @router.post("/keys/{key}/mode", dependencies=[Depends(require_owner)])
    async def set_mode(key: str, request: Request) -> dict[str, Any]:
        _known(request, key)
        body = await json_body(request)
        mode = body.get("mode")
        if mode not in RANK:
            raise KavachHTTPError(400, "bad_request", f"mode must be one of {sorted(RANK)}")
        runner = _runner(request)
        current = runner.ladder.mode(key)
        leaving_sticky = current in STICKY and mode != current and RANK[mode] <= RANK[current]
        if leaving_sticky or (mode == L4 and current != L4):
            _check_code(request, body)  # leaving L3, L4 or FROZEN_2FA, or forcing a flatten, is the owner's call
        transition = runner.force(key, mode, cause=str(body.get("cause") or "owner request"))
        return {"key": key, "mode": mode, "changed": transition is not None}

    return router
