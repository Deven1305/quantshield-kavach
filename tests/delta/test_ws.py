"""The WebSocket client authenticates, filters heartbeats, and reconnects and resubscribes after silence."""

import asyncio
import json
from contextlib import asynccontextmanager

import pytest

from kavach.delta.errors import DeltaAuthError, DeltaNetworkError
from kavach.delta.signing import ProductionSigningRefused
from kavach.delta.ws import DeltaWS

PRIVATE = "wss://socket-ind.testnet.deltaex.org"
PUBLIC = "wss://socket-ind-pub.testnet.deltaex.org"
SILENCE = "silence"


class FakeSocket:
    """Plays a script: dicts are delivered, SILENCE blocks, exceptions are raised."""

    def __init__(self, script):
        self.script = list(script)
        self.sent = []

    async def send(self, message):
        self.sent.append(json.loads(message))

    async def recv(self):
        item = self.script.pop(0) if self.script else SILENCE
        if item == SILENCE:
            await asyncio.sleep(3600)
        if isinstance(item, Exception):
            raise item
        return json.dumps(item)


class FakeConnector:
    def __init__(self, *sockets):
        self.sockets = list(sockets)
        self.urls = []

    def __call__(self, url):
        self.urls.append(url)
        socket = self.sockets.pop(0)

        @asynccontextmanager
        async def opened():
            if isinstance(socket, Exception):
                raise socket
            yield socket

        return opened()


async def no_sleep(_seconds):
    return None


async def take(ws, count):
    received = []
    async for message in ws.messages():
        received.append(message)
        if len(received) == count:
            ws.close()
    return received


async def test_reconnects_and_resubscribes_after_35_seconds_of_silence():
    first = FakeSocket([{"type": "ticker", "symbol": "BTCUSD", "n": 1}, SILENCE])
    second = FakeSocket([{"type": "ticker", "symbol": "BTCUSD", "n": 2}])
    ws = DeltaWS(PUBLIC, connect=FakeConnector(first, second), silence_timeout=0.05, sleep=no_sleep)
    ws.subscribe("ticker", ["BTCUSD"])
    received = await asyncio.wait_for(take(ws, 2), timeout=5)
    assert [m["n"] for m in received] == [1, 2]
    assert ws.reconnects == 1
    subscribe = {"type": "subscribe", "payload": {"channels": [{"name": "ticker", "symbols": ["BTCUSD"]}]}}
    for socket in (first, second):
        assert socket.sent == [{"type": "enable_heartbeat"}, subscribe]


async def test_private_socket_authenticates_first_and_filters_heartbeats():
    socket = FakeSocket(
        [
            {"type": "key-auth", "success": True},
            {"type": "heartbeat"},
            {"type": "orders", "order_id": 7},
        ]
    )
    ws = DeltaWS(PRIVATE, api_key="key-1", api_secret="secret-1", connect=FakeConnector(socket), sleep=no_sleep)
    ws.subscribe("orders", ["BTCUSD"])
    received = await asyncio.wait_for(take(ws, 1), timeout=5)
    assert received == [{"type": "orders", "order_id": 7}]
    assert socket.sent[0]["type"] == "key-auth"
    assert socket.sent[0]["payload"]["api-key"] == "key-1"
    assert [m["type"] for m in socket.sent[1:]] == ["enable_heartbeat", "subscribe"]


async def test_failed_auth_raises_instead_of_retrying_forever():
    socket = FakeSocket([{"type": "key-auth", "success": False, "status": "invalid_signature"}])
    ws = DeltaWS(PRIVATE, api_key="key-1", api_secret="secret-1", connect=FakeConnector(socket), sleep=no_sleep)
    with pytest.raises(DeltaAuthError, match="invalid_signature") as refused:
        await asyncio.wait_for(take(ws, 1), timeout=5)
    assert refused.value.code == "invalid_signature"  # what the console shows, without the message


async def test_connection_errors_back_off_then_give_up_when_told_to():
    delays = []

    async def record(seconds):
        delays.append(seconds)

    connector = FakeConnector(OSError("down"), OSError("down"), OSError("down"))
    ws = DeltaWS(PUBLIC, connect=connector, backoff=(1, 2), max_reconnects=2, sleep=record)
    with pytest.raises(DeltaNetworkError):
        await asyncio.wait_for(take(ws, 1), timeout=5)
    assert delays == [1, 2]


def test_private_socket_refuses_production_hosts():
    with pytest.raises(ProductionSigningRefused):
        DeltaWS("wss://socket.india.delta.exchange", api_key="k", api_secret="s")


def test_private_socket_needs_both_key_and_secret():
    with pytest.raises(ValueError):
        DeltaWS(PRIVATE, api_key="k")
