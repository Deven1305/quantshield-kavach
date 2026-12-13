"""Watch routes on the composed server: status and latest readings, history, and the owner's alpha behind TOTP."""

import httpx
import pyotp
import pytest
from pydantic import SecretStr

from kavach.config import Settings
from kavach.server import create_server_app

SECRET = pyotp.random_base32()
ADMIN = {"kavach-admin": "admin"}
RIYA = "riya-7f2a"
PUT = "P-BTC-112000-171025"


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)


async def test_watch_routes(tmp_path):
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
            assert (await client.get("/kavach/watch")).status_code == 401
            order = {"product_symbol": PUT, "size": 100, "side": "sell", "order_type": "limit_order"}
            placed = await client.post("/v2/orders", json=order, headers={"kavach-key": "tok-riya"})
            assert placed.status_code == 200
            watcher = app.state.watcher
            await watcher.tick_async()  # the server loop ticks every second; tick once now
            status = (await client.get("/kavach/watch", headers=ADMIN)).json()
            assert (status["method"], status["alpha"], status["forecaster"]) == ("w1acas", 0.001, "ewma")
            assert status["latest"][RIYA]["calibrating"] is True
            history = (await client.get(f"/kavach/watch/{RIYA}/history", headers=ADMIN)).json()
            assert [e["key"] for e in history][-1] == RIYA

            now = pyotp.TOTP(SECRET).now()
            wrong = "000000" if now != "000000" else "111111"
            path = f"/kavach/watch/{RIYA}/alpha"
            assert (await client.post(path, json={"alpha": 0.005, "code": wrong}, headers=ADMIN)).status_code == 403
            assert (await client.post(path, json={"alpha": 0.9, "code": now}, headers=ADMIN)).status_code == 400
            assert (await client.post(path, json={"alpha": True, "code": now}, headers=ADMIN)).status_code == 400
            changed = await client.post(path, json={"alpha": 0.005, "code": now}, headers=ADMIN)
            assert changed.json() == {"key": RIYA, "alpha": 0.005, "calibrating": True}
            assert watcher.alpha_for(RIYA) == 0.005
