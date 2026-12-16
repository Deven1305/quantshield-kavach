"""The Telegram setup: checks the token, finds the owner's chat, saves it in .env and sends a test message."""

import json
from pathlib import Path

import httpx
import pytest
import respx

from kavach.tools.telegram_setup import TEST_MESSAGE, SetupError, connect

TOKEN = "123:tg-secret"
TG = f"https://api.telegram.org/bot{TOKEN}"
START = {"update_id": 5, "message": {"chat": {"id": 777, "type": "private", "first_name": "Deven"}, "text": "/start"}}


def env_file(tmp_path: Path) -> Path:
    env = tmp_path / ".env"
    env.write_text("TELEGRAM_BOT_TOKEN=123:tg-secret\nTELEGRAM_CHAT_ID=\nALERT_LANG=hinglish   # en | hi | hinglish\n")
    return env


@respx.mock
async def test_the_owner_presses_start_and_alerts_are_connected(tmp_path):
    env = env_file(tmp_path)
    respx.post(f"{TG}/getMe").mock(
        return_value=httpx.Response(200, json={"ok": True, "result": {"username": "kv_bot"}})
    )
    updates = respx.post(f"{TG}/getUpdates").mock(
        side_effect=[
            httpx.Response(200, json={"ok": True, "result": []}),
            httpx.Response(200, json={"ok": True, "result": [START]}),
            httpx.Response(200, json={"ok": True, "result": []}),
        ]
    )
    sent = respx.post(f"{TG}/sendMessage").mock(return_value=httpx.Response(200, json={"ok": True, "result": {}}))
    said = []
    done = await connect(TOKEN, env, say=said.append)
    assert (done.bot, done.chat_id, done.name) == ("@kv_bot", "777", "Deven")
    text = env.read_text()
    assert "TELEGRAM_CHAT_ID=777\n" in text and "ALERT_LANG=hinglish   # en | hi | hinglish" in text
    assert updates.call_count == 3 and json.loads(updates.calls.last.request.content)["offset"] == 6  # marked read
    assert json.loads(sent.calls.last.request.content) == {"chat_id": "777", "text": TEST_MESSAGE}
    assert "https://t.me/kv_bot" in " ".join(said) and TOKEN not in " ".join(said)


@respx.mock
async def test_a_refused_token_or_a_running_kavach_is_explained(tmp_path):
    env = env_file(tmp_path)
    me = respx.post(f"{TG}/getMe").mock(
        return_value=httpx.Response(401, json={"ok": False, "error_code": 401, "description": "Unauthorized"})
    )
    with pytest.raises(SetupError, match="copy it again from @BotFather"):
        await connect(TOKEN, env, say=lambda _: None)
    me.mock(return_value=httpx.Response(200, json={"ok": True, "result": {"username": "kv_bot"}}))
    conflict = {"ok": False, "error_code": 409, "description": "Conflict: terminated by other getUpdates request"}
    respx.post(f"{TG}/getUpdates").mock(return_value=httpx.Response(409, json=conflict))
    with pytest.raises(SetupError, match="stop it first"):
        await connect(TOKEN, env, say=lambda _: None)
    assert "TELEGRAM_CHAT_ID=\n" in env.read_text()  # nothing saved


@respx.mock
async def test_no_message_in_time_saves_nothing(tmp_path):
    env = env_file(tmp_path)
    respx.post(f"{TG}/getMe").mock(
        return_value=httpx.Response(200, json={"ok": True, "result": {"username": "kv_bot"}})
    )
    respx.post(f"{TG}/getUpdates").mock(return_value=httpx.Response(200, json={"ok": True, "result": []}))
    ticks = iter([0, 10, 400])
    with pytest.raises(SetupError, match="no message reached the bot"):
        await connect(TOKEN, env, wait_seconds=180, clock=lambda: next(ticks), say=lambda _: None)
    assert "TELEGRAM_CHAT_ID=\n" in env.read_text()
