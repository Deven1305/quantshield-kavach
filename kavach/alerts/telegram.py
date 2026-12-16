"""Alert delivery: Telegram's Bot API with three buttons (Resume (2FA), Keep paused, Show report), or the console when
no bot token is set. The token lives in .env only. The Bot API puts the token in the request path, so this module keeps
httpx's request logging quiet: an INFO log line would print the token.

Buttons answer through ``poll``: Resume asks for the owner's 6-digit code in the chat and resumes only if it verifies;
only the configured chat is listened to.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

log = logging.getLogger("kavach.alerts")
CODE = re.compile(r"^\s*(\d{6})\s*$")
POLL_SECONDS = 25  # Telegram holds a getUpdates call this long when nothing happens; the HTTP timeout must outlast it


class ConsoleNotifier:
    channel = "console"

    def __init__(self, sink: Callable[[str], None] | None = None) -> None:
        self._sink = sink or (lambda line: log.warning("%s", line))
        self.sent: list[str] = []

    async def send(self, text: str, buttons: tuple[str, ...], *, key: str, kind: str) -> dict[str, Any]:
        line = f"ALERT [{kind} {key}] {text}  [{' | '.join(buttons)}]"
        self.sent.append(line)
        self._sink(line)
        return {"channel": self.channel, "delivered": True}


class TelegramNotifier:
    channel = "telegram"

    def __init__(
        self,
        token: str,
        chat_id: str,
        *,
        client: httpx.AsyncClient | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        logging.getLogger("httpx").setLevel(logging.WARNING)  # its INFO lines carry the URL, and so the token
        self._base = f"https://api.telegram.org/bot{token}"
        self.chat_id = str(chat_id)
        self._client = client or httpx.AsyncClient(timeout=15)
        self._sleep = sleep
        self._offset = 0
        self.awaiting_code: dict[str, str] = {}  # chat id -> key waiting for a resume code

    async def _call(self, method: str, payload: dict[str, Any], *, wait: float | None = None) -> dict[str, Any]:
        """One Bot API call (``wait``: its HTTP timeout, when longer than usual). A reply that is not JSON (a proxy's
        error page) reads as a refused call, not a crash."""
        options: dict[str, Any] = {} if wait is None else {"timeout": wait}
        response = await self._client.post(f"{self._base}/{method}", json=payload, **options)
        try:
            return response.json() if response.content else {}
        except ValueError:
            return {"ok": False, "description": f"HTTP {response.status_code}, not JSON"}

    async def check(self) -> dict[str, Any]:
        """Whether the token works and the bot can reach the chat (the owner must have pressed Start once)."""
        try:
            me = await self._call("getMe", {})
            if not me.get("ok"):
                return {"ok": False, "error": str(me.get("description") or "the bot token was refused")}
            bot = "@" + str((me.get("result") or {}).get("username") or "?")
            chat = await self._call("getChat", {"chat_id": self.chat_id})
            if not chat.get("ok"):
                reason = str(chat.get("description") or "refused")
                return {"ok": False, "bot": bot, "error": f"the bot cannot reach chat {self.chat_id}: {reason}"}
            return {"ok": True, "bot": bot}
        except httpx.HTTPError as exc:
            return {"ok": False, "error": f"Telegram did not answer ({type(exc).__name__})"}

    async def aclose(self) -> None:
        await self._client.aclose()

    async def send(self, text: str, buttons: tuple[str, ...], *, key: str, kind: str) -> dict[str, Any]:
        actions = ("resume", "keep", "report")
        keyboard = [
            [
                {"text": label, "callback_data": f"{action}:{key}"}
                for label, action in zip(buttons, actions, strict=True)
            ]
        ]
        try:
            reply = await self._call(
                "sendMessage", {"chat_id": self.chat_id, "text": text, "reply_markup": {"inline_keyboard": keyboard}}
            )
        except httpx.HTTPError as exc:
            log.warning("telegram send failed: %s", type(exc).__name__)
            return {"channel": self.channel, "delivered": False}
        ok = bool(reply.get("ok"))
        return {"channel": self.channel, "delivered": ok, "message_id": (reply.get("result") or {}).get("message_id")}

    async def say(self, text: str) -> None:
        await self._call("sendMessage", {"chat_id": self.chat_id, "text": text})

    async def handle(
        self,
        update: dict[str, Any],
        *,
        resume: Callable[[str, str], Awaitable[bool]],
        report: Callable[[str], str],
    ) -> str | None:
        """One update from getUpdates: a button press or a code. Returns what was done (for logs and tests)."""
        query = update.get("callback_query")
        if query is not None:
            chat = str(((query.get("message") or {}).get("chat") or {}).get("id"))
            await self._call("answerCallbackQuery", {"callback_query_id": query.get("id")})
            if chat != self.chat_id:
                return None
            action, _, key = str(query.get("data", "")).partition(":")
            if action == "resume":
                self.awaiting_code[chat] = key
                await self.say(f"Send your 6-digit 2FA code to resume {key}.")
                return f"asked for a code for {key}"
            if action == "keep":
                await self.say(f"{key} stays paused.")
                return f"kept {key} paused"
            if action == "report":
                await self.say(report(key))
                return f"sent the report for {key}"
            return None
        message = update.get("message") or {}
        chat = str((message.get("chat") or {}).get("id"))
        match = CODE.match(str(message.get("text", "")))
        if chat != self.chat_id or match is None or chat not in self.awaiting_code:
            return None
        key = self.awaiting_code.pop(chat)
        ok = await resume(key, match.group(1))
        await self.say(f"{key} resumed." if ok else "That code did not verify. Nothing changed.")
        return f"resume {key}: {'ok' if ok else 'refused'}"

    async def poll(self, *, resume: Callable[[str, str], Awaitable[bool]], report: Callable[[str], str]) -> None:
        """Long-poll for button presses and codes. It never stops: a failure waits and tries again, and is logged once
        while it lasts. A refused call (a wrong token, or a second KAVACH polling the same bot) would otherwise come
        back at once and spin."""
        last_error: str | None = None
        while True:
            try:
                ask = {"offset": self._offset, "timeout": POLL_SECONDS}
                reply = await self._call("getUpdates", ask, wait=POLL_SECONDS + 10)
                if not reply.get("ok"):
                    error = str(reply.get("description") or "refused")
                    if error != last_error:
                        log.warning("telegram poll refused: %s", error)
                    last_error = error
                    await self._sleep(60 if reply.get("error_code") == 401 else 10)
                    continue
                last_error = None
                for update in reply.get("result") or []:
                    self._offset = max(self._offset, int(update.get("update_id", 0)) + 1)
                    await self.handle(update, resume=resume, report=report)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # the chat's buttons must keep working: wait and try again
                error = type(exc).__name__
                if error != last_error:
                    log.warning("telegram poll failed: %s", error)
                last_error = error
                await self._sleep(5)
