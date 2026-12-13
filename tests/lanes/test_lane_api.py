"""Lane routes on the composed server: card, approve, edit, behind the admin token and the owner's TOTP."""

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


def wrong(code: str) -> str:
    return "000000" if code != "000000" else "111111"


async def test_lane_flow_over_http(tmp_path):
    settings = Settings(
        _env_file=None,
        kavach_client_keys=SecretStr(f"{RIYA}:tok-riya"),
        kavach_admin_token=SecretStr("admin"),
        totp_secret=SecretStr(SECRET),
    )
    app = create_server_app(settings, db=tmp_path / "kavach.duckdb")
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://kavach") as client:
            assert (await client.get(f"/kavach/lanes/{RIYA}/card")).status_code == 401
            card = (await client.get(f"/kavach/lanes/{RIYA}/card", headers=ADMIN)).json()
            assert (card["version"], card["status"], card["source"]) == (2, "draft", "learned")
            assert card["changes"]["max_leverage_x100"] == {"from": 1000, "to": 625}

            now = pyotp.TOTP(SECRET).now()
            refused = await client.post(
                f"/kavach/lanes/{RIYA}/approve", json={"version": 2, "code": wrong(now)}, headers=ADMIN
            )
            assert refused.status_code == 403
            approved = await client.post(
                f"/kavach/lanes/{RIYA}/approve", json={"version": 2, "code": now}, headers=ADMIN
            )
            assert approved.status_code == 200 and approved.json()["status"] == "approved"
            keys = {k["id"]: k for k in (await client.get("/kavach/keys", headers=ADMIN)).json()}
            assert keys[RIYA]["lane_version"] == 2

            edited = await client.post(f"/kavach/lanes/{RIYA}/edit", json={"changes": {"max_size": 100}}, headers=ADMIN)
            assert (edited.json()["version"], edited.json()["status"]) == (3, "draft")
            bad = await client.post(f"/kavach/lanes/{RIYA}/edit", json={"changes": {"max_size": -5}}, headers=ADMIN)
            assert bad.status_code == 400
            overview = {row["key"]: row for row in (await client.get("/kavach/lanes", headers=ADMIN)).json()}
            assert overview[RIYA]["pending"] is True
            assert (await client.get("/kavach/lanes/nobody/card", headers=ADMIN)).status_code == 404
