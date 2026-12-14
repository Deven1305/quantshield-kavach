"""End to end on the composed server, the way the dashboard drives it: the full crash replay, then the agent, then the
Marketplace scenario, each from its route, checked against the numbers the demo shows (`-m replay`, about a minute)."""

import asyncio

import httpx
import pytest
from pydantic import SecretStr

from kavach.config import Settings
from kavach.server import create_server_app

ADMIN = {"kavach-admin": "admin"}


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)


async def _until(predicate, seconds: float) -> None:
    for _ in range(int(seconds / 0.05)):
        if predicate():
            return
        await asyncio.sleep(0.05)
    raise TimeoutError("the scenario did not finish")


@pytest.mark.replay
async def test_the_three_scenarios_end_to_end(tmp_path):
    settings = Settings(
        _env_file=None,
        kavach_admin_token=SecretStr("admin"),
        kavach_client_keys=SecretStr("riya-7f2a:tok-riya,agent-01:tok-agent,fleet:tok-fleet"),
        totp_secret=SecretStr("JBSWY3DPEHPK3PXP"),
        forecaster="ewma",
    )
    app = create_server_app(settings, db=tmp_path / "kavach.duckdb")
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://kavach", headers=ADMIN) as client:
            # 1: the full crash replay, unpaced
            assert (await client.post("/kavach/scenarios/s1", json={"speed": 0})).status_code == 202
            await asyncio.to_thread(app.state.scenarios.join, 600)
            await asyncio.sleep(0.2)  # the publishes the replay's thread scheduled
            status = (await client.get("/kavach/scenarios/s1")).json()
            assert status["running"] is False and status["error"] is None
            last = (await client.get("/kavach/scenarios/last")).json()
            [result] = [e["data"] for e in last["s1_crash"] if e["data"]["kind"] == "result"]
            summary = result["summary"]
            assert summary["a_liquidated_at"] is not None and summary["b_liquidated_at"] is None
            assert summary["a_pnl_inr"] < 2 * summary["b_pnl_inr"] < 0  # A lost far more than B
            assert -summary["b_pnl_inr"] <= 15_000 * 1.25  # Riya's cap, plus the flatten's slippage
            assert summary["storm"]["b_denied"] == summary["storm"]["b_sent"] > 0
            alerts = [e["data"] for e in last["s1_crash"] if e["topic"] == "alert"]
            assert {"l1", "l4", "herd"} <= {a["kind"] for a in alerts}  # the owner heard about it
            # 2: the agent, through the gate as agent-01
            assert (await client.post("/kavach/scenarios/s2")).status_code == 202
            runs = app.state.scenarios.runs
            await _until(lambda: any(e["data"]["kind"] == "result" for e in runs.get("s2_agent", [])), 60)
            steps = [e["data"] for e in runs["s2_agent"] if e["data"]["kind"] == "step"]
            answers = [s["answer"]["status"] if isinstance(s["answer"], dict) else "ok" for s in steps]
            assert answers == ["ok", "denied", "denied", "held_for_2fa"]
            decisions = (await client.get("/kavach/decisions?limit=1000")).json()
            agent_orders = [d for d in decisions if d["principal"] == "agent-01" and d["action"] == "PlaceOrder"]
            assert agent_orders and all(d["decision"] != "allow" for d in agent_orders)  # nothing new reached Delta
            # 3: the Marketplace strategy leaves its mandate
            assert (await client.post("/kavach/scenarios/s3")).status_code == 202
            await _until(lambda: any(e["data"]["kind"] == "result" for e in runs.get("s3_marketplace", [])), 60)
            [done] = [e["data"] for e in runs["s3_marketplace"] if e["data"]["kind"] == "result"]
            assert set(done["breach"]["reasons"]) == {"MANDATE_LEVERAGE", "MANDATE_SYMBOL"}
            assert {s["status"] for s in done["subscribers"].values()} == {"exited", "following", "paused"}
            metrics = (await client.get("/kavach/metrics")).json()
            assert metrics["outcomes"]["denied"] >= 4 and metrics["cedar_us"]["n"] > 0
