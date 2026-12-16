"""Connect KAVACH's alerts to your Telegram in one step, once you have a bot token from @BotFather.

    uv run python -m kavach.tools.telegram_setup

1. In Telegram, open @BotFather and send /newbot. Pick a name, then a username ending in "bot". Paste the token it
   gives you into .env as TELEGRAM_BOT_TOKEN=...
2. Run this. It checks the token, asks you to open your new bot and press Start, finds your chat, writes
   TELEGRAM_CHAT_ID into .env and sends a test message there.
3. Restart KAVACH. Alerts now reach your phone, with Resume (2FA), Paused rakho and Report dekho buttons.

Run it while KAVACH is stopped, or before Telegram is set up: Telegram lets only one program read a bot's messages.
The token is never printed.
"""

from __future__ import annotations

import asyncio
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from kavach.config import REPO_ROOT, Settings
from kavach.tools.setup_env import _set

POLL_SECONDS = 20
TEST_MESSAGE = (
    "KAVACH is connected. Alerts about your bots will arrive here, each with three buttons: "
    "Resume (2FA), Paused rakho and Report dekho."
)
BOTFATHER = """No TELEGRAM_BOT_TOKEN in .env yet. To make one (about a minute):
  1. In Telegram, search for @BotFather (the blue tick one) and open it.
  2. Send /newbot. Give it a name, such as KAVACH alerts, then a username ending in "bot", such as kavach_deven_bot.
  3. Copy the token it sends you and paste it into .env as TELEGRAM_BOT_TOKEN=<the token>.
  4. Run this again."""


@dataclass
class Connected:
    bot: str
    chat_id: str
    name: str


class SetupError(Exception):
    """A step failed; the message says what to do."""


async def call(client: httpx.AsyncClient, base: str, method: str, payload: dict[str, Any], wait: float = 15) -> dict:
    response = await client.post(f"{base}/{method}", json=payload, timeout=wait)
    try:
        return response.json()
    except ValueError:
        return {"ok": False, "description": f"HTTP {response.status_code}, not JSON"}


def save_chat(env_path: Path, chat_id: str) -> None:
    """Write TELEGRAM_CHAT_ID into .env in place, keeping every other line and comment."""
    if not env_path.exists():
        raise SetupError(f"{env_path.name} not found: run uv run python -m kavach.tools.setup_env first")
    lines = env_path.read_text(encoding="utf-8").splitlines()
    _set(lines, "TELEGRAM_CHAT_ID", chat_id)
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


async def connect(
    token: str,
    env_path: Path,
    *,
    client: httpx.AsyncClient | None = None,
    wait_seconds: float = 180,
    clock: Callable[[], float] = time.monotonic,
    say: Callable[[str], None] = print,
) -> Connected:
    """Check the token, find the owner's private chat, save its id in ``env_path`` and send a test message."""
    base = f"https://api.telegram.org/bot{token}"
    own = client is None
    http = client or httpx.AsyncClient()
    try:
        me = await call(http, base, "getMe", {})
        if not me.get("ok"):
            reason = me.get("description") or "refused"
            raise SetupError(f"Telegram refused the token ({reason}): copy it again from @BotFather")
        username = str((me.get("result") or {}).get("username") or "")
        say(f"Bot: @{username}")
        say(f"Open https://t.me/{username} in Telegram and press Start (or send it any message).")
        say(f"Waiting up to {int(wait_seconds)} seconds ...")
        found, offset = None, 0
        deadline = clock() + wait_seconds
        while found is None and clock() < deadline:
            ask = {"offset": offset, "timeout": POLL_SECONDS, "allowed_updates": ["message"]}
            reply = await call(http, base, "getUpdates", ask, wait=POLL_SECONDS + 10)
            if not reply.get("ok"):
                if reply.get("error_code") == 409:
                    raise SetupError("another program reads this bot's messages (a running KAVACH?): stop it first")
                raise SetupError(f"Telegram refused: {reply.get('description') or 'unknown error'}")
            for update in reply.get("result") or []:
                offset = max(offset, int(update.get("update_id", 0)) + 1)
                chat = (update.get("message") or {}).get("chat") or {}
                if chat.get("type") == "private":
                    found = (str(chat.get("id")), str(chat.get("first_name") or ""))
        if found is None:
            raise SetupError("no message reached the bot in time: open the bot, press Start, and run this again")
        await call(http, base, "getUpdates", {"offset": offset, "timeout": 0})  # mark them read for KAVACH's poller
        chat_id, name = found
        await asyncio.to_thread(save_chat, env_path, chat_id)
        sent = await call(http, base, "sendMessage", {"chat_id": chat_id, "text": TEST_MESSAGE})
        if not sent.get("ok"):
            raise SetupError(f"saved the chat, but the test message failed: {sent.get('description')}")
        return Connected(bot=f"@{username}", chat_id=chat_id, name=name)
    finally:
        if own:
            await http.aclose()


def main(argv: list[str] | None = None) -> int:
    del argv
    settings = Settings()
    if settings.telegram_bot_token is None:
        print(BOTFATHER)
        return 1
    if not (REPO_ROOT / ".env").exists():
        print("No .env yet: run uv run python -m kavach.tools.setup_env first.")
        return 1
    try:
        done = asyncio.run(connect(settings.telegram_bot_token.get_secret_value(), REPO_ROOT / ".env"))
    except SetupError as problem:
        print(f"Not connected: {problem}")
        return 1
    except httpx.HTTPError as exc:
        print(f"Not connected: Telegram did not answer ({type(exc).__name__}); check the internet and try again")
        return 1
    print(f"Connected {done.bot} to {done.name or 'your'} chat (id {done.chat_id}); saved TELEGRAM_CHAT_ID in .env.")
    print("A test message is in your Telegram. Restart KAVACH to send its alerts there.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
