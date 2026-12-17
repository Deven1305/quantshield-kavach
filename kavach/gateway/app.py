"""HTTP surface of the gateway.

- Delta-compatible routes (``/v2/...``) for bots: a bot switches to KAVACH by changing one base URL and sending its
  local token in the ``kavach-key`` header. Allowed actions return Delta's response unchanged.
- KAVACH routes (``/kavach/...``) for the dashboard: SSE events, metrics, keys, decisions and approvals. Every one
  except ``/kavach/health`` needs the ``kavach-admin`` header matching KAVACH_ADMIN_TOKEN (the dashboard's dev-server
  proxy adds it server-side, so the token never reaches the browser); without a configured token they are disabled.

The service lives on ``app.state.gateway`` and the admin token on ``app.state.admin_token``; the composition root
(``kavach.server``) or a test sets them.

A public link adds one more layer, ``app.state.owner_guard``: with the team's PIN set (KAVACH_OWNER_PIN), owner actions
need it too, and visitors share rate limits (see ``OwnerGuard``).
"""

from __future__ import annotations

import contextlib
import hmac
import json
import math
import time
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from typing import Any

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from kavach.gateway.bus import EventBus
from kavach.gateway.service import BadRequest, GatewayResult, GatewayService

SSE_HEARTBEAT_SECONDS = 15.0
SSE_REPLAY = 300
POLL_WAIT_SECONDS = 20.0  # a poll with nothing new is held this long at most, well under any proxy's timeout
OWNER_HEADER = "kavach-owner-pin"
OWNER_MAX_FAILURES = 5  # wrong PINs within the window before owner actions lock
OWNER_FAILURE_WINDOW_SECONDS = 600.0
OWNER_LOCKOUT_SECONDS = 600.0
VISITOR_LIMITS_PER_MINUTE = {"check": 120, "write": 30}  # shared by every visitor of a public link


class KavachHTTPError(Exception):
    """An error answered as ``{"success": false, "error": {"code": ..., "message": ...}}`` (also used by routers
    mounted from outside the gateway package, such as the lane routes)."""

    def __init__(self, status_code: int, code: str, message: str = "") -> None:
        super().__init__(code)
        self.status_code = status_code
        self.code = code
        self.message = message


def _service(request: Request) -> GatewayService:
    return request.app.state.gateway


def _principal(request: Request) -> str:
    principal = _service(request).principal_for_token(request.headers.get("kavach-key"))
    if principal is None:
        raise KavachHTTPError(401, "KAVACH_UNAUTHORIZED", "send your KAVACH token in the kavach-key header")
    return principal


def require_admin(request: Request) -> None:
    expected: str | None = getattr(request.app.state, "admin_token", None)
    if not expected:
        raise KavachHTTPError(503, "ADMIN_TOKEN_NOT_SET", "set KAVACH_ADMIN_TOKEN in .env to enable owner actions")
    supplied = request.headers.get("kavach-admin", "")
    if not hmac.compare_digest(expected.encode(), supplied.encode()):
        raise KavachHTTPError(401, "ADMIN_UNAUTHORIZED")


class OwnerGuard:
    """A public link's protection, so a judge's hands-on session cannot break the demo for the next one.

    With the team's PIN set, owner actions (a key's mode, lanes, drift budgets, approvals, the demo reset) need it in
    the ``kavach-owner-pin`` header, checked here on the server: the web app's proxy adds only the admin token, which
    every page load carries. Five wrong PINs within ten minutes lock owner actions for ten. Everyone can still check,
    place and cancel orders, run the sample desk and the replays, within per-minute limits all visitors share; the
    owner is not limited. Without a PIN nothing is locked or limited, as before."""

    def __init__(
        self,
        pin: str | None,
        *,
        limits: Mapping[str, int] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._pin = (pin or "").strip()
        self._limits = dict(VISITOR_LIMITS_PER_MINUTE if limits is None else limits)
        self._clock = clock
        self._failures: deque[float] = deque()
        self._locked_until = 0.0
        self._hits: dict[str, deque[float]] = {}

    @property
    def enabled(self) -> bool:
        return bool(self._pin)

    def is_owner(self, supplied: str | None) -> bool:
        if not self.enabled or not supplied:
            return False
        return hmac.compare_digest(self._pin.encode(), supplied.strip().encode())

    def check(self, supplied: str | None) -> None:
        """Pass the owner, refuse everyone else (403), and lock out a guesser (429)."""
        if not self.enabled:
            return
        now = self._clock()
        if now < self._locked_until:
            wait = math.ceil(self._locked_until - now)
            raise KavachHTTPError(429, "OWNER_LOCKED", f"Too many wrong PINs: owner actions are locked for {wait} s.")
        if not supplied:
            raise KavachHTTPError(
                403,
                "OWNER_PIN_REQUIRED",
                "This is an owner action: unlock Owner mode with the team's PIN (bottom left of the console). "
                "It keeps the shared demo working for every visitor.",
            )
        if self.is_owner(supplied):
            return
        while self._failures and now - self._failures[0] > OWNER_FAILURE_WINDOW_SECONDS:
            self._failures.popleft()
        self._failures.append(now)
        if len(self._failures) >= OWNER_MAX_FAILURES:
            self._failures.clear()
            self._locked_until = now + OWNER_LOCKOUT_SECONDS
        raise KavachHTTPError(403, "OWNER_PIN_INVALID", "Wrong owner PIN.")

    def allow(self, kind: str) -> None:
        """Count one visitor action of this kind; 429 when the shared per-minute limit is used up."""
        limit = self._limits.get(kind)
        if not self.enabled or not limit:
            return
        now = self._clock()
        hits = self._hits.setdefault(kind, deque())
        while hits and now - hits[0] >= 60.0:
            hits.popleft()
        if len(hits) >= limit:
            wait = max(1, math.ceil(60.0 - (now - hits[0])))
            raise KavachHTTPError(
                429, "RATE_LIMITED", f"Many visitors are trying KAVACH right now: try again in {wait} s."
            )
        hits.append(now)


def owner_guard(request: Request) -> OwnerGuard:
    guard = getattr(request.app.state, "owner_guard", None)
    return guard if isinstance(guard, OwnerGuard) else OwnerGuard(None)


def require_owner(request: Request) -> None:
    """A dependency for owner actions: the team's PIN when one is set (nothing otherwise)."""
    owner_guard(request).check(request.headers.get(OWNER_HEADER))


def visitor_limit(kind: str) -> Callable[[Request], None]:
    """A dependency that counts one visitor action of ``kind`` ("check" or "write") against the shared limit."""

    def limit(request: Request) -> None:
        guard = owner_guard(request)
        if guard.enabled and not guard.is_owner(request.headers.get(OWNER_HEADER)):
            guard.allow(kind)

    return limit


async def json_body(request: Request) -> dict[str, Any]:
    raw = await request.body()
    if not raw:
        return {}
    try:
        body = json.loads(raw)
    except ValueError as exc:
        raise BadRequest("body must be JSON") from exc
    if not isinstance(body, dict):
        raise BadRequest("body must be a JSON object")
    return body


def _respond(result: GatewayResult) -> JSONResponse:
    return JSONResponse(result.payload, status_code=result.status_code)


def resume_after(last_event_id: str, epoch: str | None) -> int | None:
    """The last event a reconnecting dashboard saw, if it saw it from this server process. Ids are ``epoch:seq``,
    the epoch being when this server started: after a restart the numbers start again from 1, so an id from the
    process before must not be taken for one of this process's."""
    claimed, _, seq = last_event_id.rpartition(":")
    if not seq.isdigit() or (claimed and claimed != epoch):
        return None
    return int(seq)


def poll_wait(raw: str | None) -> float:
    """How long a poll may wait for news: the client's ``wait``, kept between 0 and POLL_WAIT_SECONDS."""
    try:
        wait = float(raw or 0)
    except ValueError:
        return 0.0
    return min(max(wait, 0.0), POLL_WAIT_SECONDS) if math.isfinite(wait) else 0.0


async def sse_lines(
    bus: EventBus,
    *,
    is_disconnected: Callable[[], Awaitable[bool]],
    replay: int = SSE_REPLAY,
    heartbeat: float = SSE_HEARTBEAT_SECONDS,
    last_event_id: int | None = None,
    epoch: str | None = None,
) -> AsyncIterator[str]:
    """Server-Sent Events frames for the bus: recent history first (or, for a browser that reconnects with
    ``Last-Event-ID``, only the events it missed), then live events, with a ping when idle."""
    yield "retry: 2000\n\n"
    async with contextlib.aclosing(bus.subscribe(replay=replay, after=last_event_id, heartbeat=heartbeat)) as feed:
        async for event in feed:
            if await is_disconnected():
                return
            if event is None:
                yield ": ping\n\n"
                continue
            event_id = f"{epoch}:{event.seq}" if epoch else str(event.seq)
            yield f"id: {event_id}\nevent: {event.topic}\ndata: {json.dumps(event.as_dict(), default=str)}\n\n"


def create_app(
    *,
    lifespan: Callable[[FastAPI], contextlib.AbstractAsyncContextManager[None]] | None = None,
    routers: Sequence[APIRouter] = (),
) -> FastAPI:
    """The gateway app. ``routers`` adds dashboard routes that live outside the gateway package (lanes, scenarios),
    so the order path never imports them."""
    app = FastAPI(title="KAVACH", version="0.1.0", lifespan=lifespan)
    app.state.started_at = time.time()  # a dashboard that reconnects to a restarted server starts its view again
    for router in routers:
        app.include_router(router)

    @app.exception_handler(KavachHTTPError)
    async def _http_error(_request: Request, exc: KavachHTTPError) -> JSONResponse:
        error = {"code": exc.code} | ({"message": exc.message} if exc.message else {})
        return JSONResponse({"success": False, "error": error}, status_code=exc.status_code)

    @app.exception_handler(BadRequest)
    async def _bad_request(_request: Request, exc: BadRequest) -> JSONResponse:
        return JSONResponse({"success": False, "error": {"code": "bad_request", "message": str(exc)}}, status_code=400)

    # ---------------------------------------------------------------- Delta-compatible order path

    @app.post("/v2/orders")
    async def place_order(request: Request) -> JSONResponse:
        return _respond(await _service(request).place_order(_principal(request), await json_body(request)))

    @app.put("/v2/orders")
    async def edit_order(request: Request) -> JSONResponse:
        return _respond(await _service(request).edit_order(_principal(request), await json_body(request)))

    @app.delete("/v2/orders")
    async def cancel_order(request: Request) -> JSONResponse:
        return _respond(await _service(request).cancel_order(_principal(request), await json_body(request)))

    @app.delete("/v2/orders/all")
    async def cancel_all(request: Request) -> JSONResponse:
        return _respond(await _service(request).cancel_all(_principal(request), await json_body(request)))

    @app.post("/v2/orders/batch")
    async def batch_orders(request: Request) -> JSONResponse:
        return _respond(await _service(request).batch_orders(_principal(request), await json_body(request)))

    @app.post("/v2/products/{product_id}/orders/leverage")
    async def set_leverage(product_id: int, request: Request) -> JSONResponse:
        service = _service(request)
        return _respond(await service.set_leverage(_principal(request), product_id, await json_body(request)))

    @app.post("/v2/positions/close_all")
    async def close_all(request: Request) -> JSONResponse:
        return _respond(await _service(request).close_all(_principal(request), await json_body(request)))

    # ---------------------------------------------------------------- Delta-compatible reads (pass-through)

    async def _read(request: Request, path: str) -> JSONResponse:
        query = dict(request.query_params)
        return _respond(await _service(request).read(_principal(request), path, query or None))

    @app.get("/v2/orders")
    async def open_orders(request: Request) -> JSONResponse:
        return await _read(request, "/v2/orders")

    @app.get("/v2/positions")
    async def positions(request: Request) -> JSONResponse:
        return await _read(request, "/v2/positions")

    @app.get("/v2/positions/margined")
    async def margined_positions(request: Request) -> JSONResponse:
        return await _read(request, "/v2/positions/margined")

    @app.get("/v2/products")
    async def products(request: Request) -> JSONResponse:
        return await _read(request, "/v2/products")

    @app.get("/v2/tickers")
    async def tickers(request: Request) -> JSONResponse:
        return await _read(request, "/v2/tickers")

    @app.get("/v2/tickers/{symbol}")
    async def ticker(symbol: str, request: Request) -> JSONResponse:
        return await _read(request, f"/v2/tickers/{symbol}")

    @app.get("/v2/l2orderbook/{symbol}")
    async def orderbook(symbol: str, request: Request) -> JSONResponse:
        return await _read(request, f"/v2/l2orderbook/{symbol}")

    # ---------------------------------------------------------------- KAVACH routes for the dashboard

    @app.get("/kavach/health")
    async def health(request: Request) -> dict[str, Any]:
        return {"ok": True, "venue": _service(request).venue.name, "started_at": request.app.state.started_at}

    @app.get("/kavach/metrics")
    async def metrics(request: Request) -> dict[str, Any]:
        require_admin(request)
        return _service(request).metrics.summary()

    @app.get("/kavach/keys")
    async def keys(request: Request) -> list[dict[str, Any]]:
        require_admin(request)
        return _service(request).keys()

    @app.get("/kavach/decisions")
    async def decisions(request: Request, limit: int = 100) -> list[dict[str, Any]]:
        require_admin(request)
        return [e.data for e in _service(request).bus.recent("decision", limit=max(1, min(limit, 1000)))]

    @app.get("/kavach/approvals")
    async def approvals(request: Request) -> list[dict[str, Any]]:
        require_admin(request)
        return [a.as_dict() for a in _service(request).approvals.pending()]

    @app.post("/kavach/approvals/{approval_id}")
    async def decide_approval(approval_id: str, request: Request) -> JSONResponse:
        require_admin(request)
        require_owner(request)
        body = await json_body(request)
        result = await _service(request).decide_approval(
            approval_id, code=str(body.get("code") or ""), approve=body.get("approve", True) is not False
        )
        return _respond(result)

    @app.get("/kavach/events")
    async def events(request: Request) -> StreamingResponse:
        require_admin(request)
        # EventSource sends Last-Event-ID when it reconnects by itself; a dashboard that reopens a stalled stream
        # passes the last seq it saw as ?last_event_id=
        last = request.headers.get("last-event-id") or request.query_params.get("last_event_id") or ""
        epoch = f"{request.app.state.started_at:.6f}"
        stream = sse_lines(
            _service(request).bus,
            is_disconnected=request.is_disconnected,
            last_event_id=resume_after(last, epoch),
            epoch=epoch,
        )
        headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
        return StreamingResponse(stream, media_type="text/event-stream", headers=headers)

    @app.get("/kavach/events/poll")
    async def poll_events(request: Request) -> Response:
        require_admin(request)
        # The same feed for a dashboard whose stream never arrives, because a tunnel or proxy on the way buffers
        # Server-Sent Events (Cloudflare's quick tunnels do): it asks for what came after the last id it saw.
        epoch = f"{request.app.state.started_at:.6f}"
        after = resume_after(request.query_params.get("after", ""), epoch)
        bus = _service(request).bus
        events = await bus.next_batch(replay=SSE_REPLAY, after=after, wait=poll_wait(request.query_params.get("wait")))
        payload = {"epoch": epoch, "events": [{"id": f"{epoch}:{e.seq}", **e.as_dict()} for e in events]}
        return Response(
            json.dumps(payload, default=str), media_type="application/json", headers={"Cache-Control": "no-cache"}
        )

    return app
