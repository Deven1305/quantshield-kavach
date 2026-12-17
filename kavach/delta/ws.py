"""WebSocket client for Delta's public and private feeds, with reconnect and automatic resubscribe.

Once ``enable_heartbeat`` is sent, Delta sends a heartbeat about every 30 s; if nothing arrives for 35 s the connection
is treated as dead and replaced. Subscriptions are remembered and sent again after every reconnect, so a consumer
simply iterates ``messages()``. State in KAVACH comes from these feeds rather than from polling REST, which would spend
the user's rate-limit quota.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import AbstractAsyncContextManager
from typing import Any, Protocol

from websockets.exceptions import WebSocketException

from kavach.delta.errors import DeltaAuthError, DeltaNetworkError
from kavach.delta.signing import USER_AGENT, assert_signable_host, websocket_auth_message

SILENCE_TIMEOUT_SECONDS = 35.0
AUTH_TIMEOUT_SECONDS = 10.0
BACKOFF_SECONDS = (1.0, 2.0, 4.0, 8.0, 15.0)


class WebSocketLike(Protocol):
    async def send(self, message: str) -> None: ...

    async def recv(self) -> str | bytes: ...


Connector = Callable[[str], AbstractAsyncContextManager[WebSocketLike]]


def _default_connect(url: str) -> AbstractAsyncContextManager[WebSocketLike]:
    from websockets.asyncio.client import connect

    return connect(url, user_agent_header=USER_AGENT, open_timeout=10, max_size=2**23)


class DeltaWS:
    """One Delta socket. Pass ``api_key``/``api_secret`` for the private socket (testnet hosts only)."""

    def __init__(
        self,
        url: str,
        *,
        api_key: str | None = None,
        api_secret: str | None = None,
        connect: Connector | None = None,
        silence_timeout: float = SILENCE_TIMEOUT_SECONDS,
        auth_timeout: float = AUTH_TIMEOUT_SECONDS,
        backoff: Sequence[float] = BACKOFF_SECONDS,
        max_reconnects: int | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        if bool(api_key) != bool(api_secret):
            raise ValueError("the private socket needs both api_key and api_secret")
        if api_key:
            assert_signable_host(url)  # fail at construction, not at the first reconnect
        self._url = url
        self._key = api_key
        self._secret = api_secret
        self._connect = connect or _default_connect
        self._silence = silence_timeout
        self._auth_timeout = auth_timeout
        self._backoff = tuple(backoff) or (1.0,)
        self._max_reconnects = max_reconnects
        self._sleep = sleep
        self._subscriptions: dict[str, list[str]] = {}
        self._closed = False
        self.reconnects = 0

    @property
    def private(self) -> bool:
        return bool(self._key)

    def subscribe(self, name: str, symbols: Sequence[str] | None = None) -> None:
        """Remember a channel; it is sent on the current and every future connection."""
        self._subscriptions[name] = list(symbols or [])

    def close(self) -> None:
        self._closed = True

    def _subscribe_message(self) -> dict[str, Any]:
        channels = [
            {"name": name, "symbols": symbols} if symbols else {"name": name}
            for name, symbols in self._subscriptions.items()
        ]
        return {"type": "subscribe", "payload": {"channels": channels}}

    async def _handshake(self, ws: WebSocketLike) -> None:
        if self._key and self._secret:
            await ws.send(
                json.dumps(websocket_auth_message(ws_url=self._url, api_key=self._key, api_secret=self._secret))
            )
            reply = await asyncio.wait_for(self._await_auth_reply(ws), timeout=self._auth_timeout)
            if not reply.get("success"):
                status = reply.get("status")
                raise DeltaAuthError(f"WebSocket key-auth failed ({status or 'no status'})", code=status)
        await ws.send(json.dumps({"type": "enable_heartbeat"}))
        if self._subscriptions:
            await ws.send(json.dumps(self._subscribe_message()))

    @staticmethod
    async def _await_auth_reply(ws: WebSocketLike) -> dict[str, Any]:
        while True:
            message = json.loads(await ws.recv())
            if message.get("type") == "key-auth":
                return message

    async def messages(self) -> AsyncIterator[dict[str, Any]]:
        """Yield parsed messages forever (heartbeats filtered out), reconnecting and resubscribing as needed."""
        attempt = 0
        while not self._closed:
            try:
                async with self._connect(self._url) as ws:
                    await self._handshake(ws)
                    attempt = 0
                    while not self._closed:
                        raw = await asyncio.wait_for(ws.recv(), timeout=self._silence)
                        message = json.loads(raw)
                        if isinstance(message, dict) and message.get("type") == "heartbeat":
                            continue
                        yield message
            except DeltaAuthError:
                raise
            except (TimeoutError, OSError, WebSocketException, json.JSONDecodeError):
                pass  # dead, silent or garbled connection: replace it
            if self._closed:
                return
            if self._max_reconnects is not None and self.reconnects >= self._max_reconnects:
                raise DeltaNetworkError(f"gave up after {self.reconnects} reconnects")
            delay = self._backoff[min(attempt, len(self._backoff) - 1)]
            attempt += 1
            self.reconnects += 1
            await self._sleep(delay)
