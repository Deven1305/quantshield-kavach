"""The heartbeat creates once and acknowledges only while the watcher is healthy."""

import pytest

from kavach.actions.heartbeat import HeartbeatKeeper


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class FakeRest:
    def __init__(self, fail_ack=False):
        self.calls, self.fail_ack = [], fail_ack

    async def heartbeat_create(self, heartbeat_id, **kwargs):
        self.calls.append(("create", heartbeat_id, kwargs))

    async def heartbeat_ack(self, heartbeat_id, ttl_ms):
        if self.fail_ack:
            raise RuntimeError("503 from testnet")
        self.calls.append(("ack", heartbeat_id, ttl_ms))


async def test_heartbeat_creates_once_and_acks_only_while_the_watcher_is_healthy():
    clock, healthy = Clock(), {"ok": True}
    rest = FakeRest()
    keeper = HeartbeatKeeper(rest, healthy=lambda: healthy["ok"], clock=clock, ttl_ms=15_000)
    await keeper.beat()
    await keeper.beat()
    assert [c[0] for c in rest.calls] == ["create", "ack", "ack"]
    assert rest.calls[0][2] == {
        "contract_types": ["perpetual_futures", "call_options", "put_options"],
        "underlying_assets": ["BTC"],
    }
    assert keeper.status()["alive"] and keeper.status()["acks"] == 2
    healthy["ok"] = False  # the watcher stopped ticking: let the heartbeat lapse so Delta cancels the orders
    clock.now = 20.0
    await keeper.beat()
    status = keeper.status()
    assert len(rest.calls) == 3 and status["alive"] is False and status["watcher_healthy"] is False


async def test_heartbeat_errors_are_kept_and_retried():
    keeper = HeartbeatKeeper(FakeRest(fail_ack=True), clock=Clock())
    with pytest.raises(RuntimeError):
        await keeper.beat()
    assert keeper.created and keeper.last_ack is None
