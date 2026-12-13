"""Ladder routes on the composed server: forcing L3 restricts the key at once; lowering it needs the owner's TOTP."""

import httpx
import pyotp
import pytest
from pydantic import SecretStr

from kavach.config import Settings
from kavach.server import create_server_app

SECRET = pyotp.random_base32()
ADMIN = {"kavach-admin": "admin"}
RIYA = "riya-7f2a"


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)


async def test_ladder_routes(tmp_path):
    settings = Settings(
        _env_file=None,
        kavach_client_keys=SecretStr(f"{RIYA}:tok-riya"),
        kavach_admin_token=SecretStr("admin"),
        totp_secret=SecretStr(SECRET),
        forecaster="ewma",
    )
    app = create_server_app(settings, db=tmp_path / "kavach.duckdb")
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://kavach") as client:
            assert (await client.get("/kavach/ladder")).status_code == 401
            empty = (await client.get("/kavach/ladder", headers=ADMIN)).json()
            assert empty["heartbeat"] is None and empty["throttles"] == {}  # dry run: no exchange heartbeat
            mode = f"/kavach/keys/{RIYA}/mode"
            forced = await client.post(mode, json={"mode": "L3_RISK_REDUCING"}, headers=ADMIN)
            assert forced.json() == {"key": RIYA, "mode": "L3_RISK_REDUCING", "changed": True}
            order = {"product_symbol": "P-BTC-112000-171025", "size": 100, "side": "sell", "order_type": "limit_order"}
            blocked = await client.post("/v2/orders", json=order, headers={"kavach-key": "tok-riya"})
            assert blocked.status_code == 403 and blocked.json()["error"]["reasons"] == ["NOT_RISK_REDUCING"]

            assert (await client.post(mode, json={"mode": "NORMAL"}, headers=ADMIN)).status_code == 403  # needs TOTP
            flatten = await client.post(mode, json={"mode": "L4_FLATTEN"}, headers=ADMIN)
            assert flatten.status_code == 403  # forcing a flatten closes positions: the owner's TOTP, like close-all
            assert (await client.post(mode, json={"mode": "PANIC"}, headers=ADMIN)).status_code == 400
            assert (
                await client.post("/kavach/keys/nobody/mode", json={"mode": "L3_RISK_REDUCING"}, headers=ADMIN)
            ).status_code == 404
            code = pyotp.TOTP(SECRET).now()
            resumed = await client.post(f"/kavach/keys/{RIYA}/resume", json={"code": code}, headers=ADMIN)
            assert resumed.json() == {"key": RIYA, "mode": "NORMAL", "changed": True}
            again = await client.post(f"/kavach/keys/{RIYA}/resume", json={"code": code}, headers=ADMIN)
            assert again.json()["changed"] is False

            await app.state.engine.idle()
            state = (await client.get("/kavach/ladder", headers=ADMIN)).json()
            assert [row["to_mode"] for row in state["ladder"]] == ["NORMAL", "L3_RISK_REDUCING"]  # newest first
            assert [row["kind"] for row in state["actions"]] == ["cancel_risk_increasing"]
