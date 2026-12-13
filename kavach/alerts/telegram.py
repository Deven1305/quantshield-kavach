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

    def __init__(self, token: str, chat_id: str, *, client: httpx.AsyncClient | None = None) -> None:
        logging.getLogger("httpx").setLevel(logging.WARNING)  # its INFO lines carry the URL, and so the token
        self._base = f"https://api.telegram.org/bot{token}"
        self.chat_id = str(chat_id)
        self._client = client or httpx.AsyncClient(timeout=15)
        self._offset = 0
        self.awaiting_code: dict[str, str] = {}  # chat id -> key waiting for a resume code

    async def _call(self, method: str, payload: dict[str, Any]) -> dict[str, Any]:
        response = await self._client.post(f"{self._base}/{method}", json=payload)
        return response.json() if response.content else {}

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
        while True:
            try:
                reply = await self._call("getUpdates", {"offset": self._offset, "timeout": 25})
                for update in reply.get("result") or []:
                    self._offset = max(self._offset, int(update.get("update_id", 0)) + 1)
                    await self.handle(update, resume=resume, report=report)
            except httpx.HTTPError as exc:
                log.warning("telegram poll failed: %s", type(exc).__name__)
                await asyncio.sleep(5)
