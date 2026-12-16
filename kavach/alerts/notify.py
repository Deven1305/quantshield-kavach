"""Alert delivery: every alert is written to the server's log and published to the console, where the owner reads
it and acts on it (resume with a 2FA code, keep paused, see the report)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

log = logging.getLogger("kavach.alerts")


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
