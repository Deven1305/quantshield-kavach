"""In-process event bus: decisions, state, ladder moves and alerts, streamed to the dashboard over SSE (or polled,
where a tunnel holds streams back).

Publishing never blocks the order path: each subscriber has a bounded queue, and a slow subscriber loses its oldest
events instead of slowing the gate down. A short history lets a dashboard that reconnects catch up.
"""

from __future__ import annotations

import asyncio
import itertools
import time
from collections import deque
from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

TOPICS = frozenset(
    {
        "decision",
        "state",
        "watch",
        "ladder",
        "action",
        "alert",
        "approval",
        "herd",
        "mandate",
        "scenario",
        "metrics",
        "market",
    }
)

# Rare events a new dashboard gets even from before its replay window: prices, state and drift points arrive several
# times a second, so the last few hundred events cover well under a minute, and a reloaded console would forget the
# orders, alerts and mode changes it showed.
KEPT_ON_REPLAY = frozenset({"decision", "ladder", "action", "alert", "approval", "mandate"})
KEPT_COUNT = 200


@dataclass(frozen=True)
class Event:
    seq: int
    topic: str
    ts: float
    data: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"seq": self.seq, "topic": self.topic, "ts": self.ts, "data": self.data}


class EventBus:
    def __init__(self, *, history: int = 2000, queue_size: int = 2000, clock: Callable[[], float] = time.time) -> None:
        self._history: deque[Event] = deque(maxlen=history)
        self._queue_size = queue_size
        self._subscribers: set[asyncio.Queue[Event]] = set()
        self._seq = itertools.count(1)
        self._clock = clock

    def publish(self, topic: str, data: Mapping[str, Any]) -> Event:
        if topic not in TOPICS:
            raise ValueError(f"unknown topic {topic}")
        event = Event(next(self._seq), topic, self._clock(), dict(data))
        self._history.append(event)
        for queue in list(self._subscribers):
            if queue.full():
                queue.get_nowait()  # drop the oldest event for this slow subscriber
            queue.put_nowait(event)
        return event

    def recent(self, topic: str | None = None, limit: int = 200) -> list[Event]:
        events = [e for e in self._history if topic is None or e.topic == topic]
        return events[-limit:]

    def backlog(self, *, replay: int = 0, after: int | None = None) -> list[Event]:
        """What a new subscriber gets first. A dashboard that reconnects says the last ``seq`` it saw (``after``) and
        gets only what it missed; one that is new, or whose ``after`` this bus never reached (the server restarted
        and counts from 1 again), gets the last ``replay`` events, preceded by the last ``KEPT_COUNT`` rare events
        (decisions, alerts, mode changes) from before them, oldest first."""
        history = list(self._history)
        if after is not None and history and after <= history[-1].seq:
            return [e for e in history if e.seq > after]
        if not replay:
            return []
        recent = history[-replay:]
        earlier = [e for e in history[: len(history) - len(recent)] if e.topic in KEPT_ON_REPLAY]
        return earlier[-KEPT_COUNT:] + recent

    async def next_batch(
        self, *, replay: int = 0, after: int | None = None, wait: float = 0.0, limit: int = 500
    ) -> list[Event]:
        """The same feed for a client that polls instead of streaming, because something on its way (a tunnel, a
        proxy) holds back Server-Sent Events. It gets what came after ``after`` (or the last ``replay`` events when
        new), oldest first and at most ``limit``. With nothing new yet it waits up to ``wait`` seconds for the next
        event, so a poll answered as soon as something happens works like a live stream."""
        waiting = self.backlog(replay=replay, after=after)
        if waiting or wait <= 0:
            return waiting[:limit]
        queue: asyncio.Queue[Event] = asyncio.Queue(maxsize=self._queue_size)
        self._subscribers.add(queue)
        try:
            try:
                batch = [await asyncio.wait_for(queue.get(), timeout=wait)]
            except TimeoutError:
                return []
            while not queue.empty() and len(batch) < limit:
                batch.append(queue.get_nowait())
            return batch
        finally:
            self._subscribers.discard(queue)

    async def subscribe(
        self, *, replay: int = 0, after: int | None = None, heartbeat: float | None = None
    ) -> AsyncIterator[Event | None]:
        """Yield the backlog, then events as they arrive. With ``heartbeat``, yield None after that many idle seconds
        (for SSE pings); the wait is cancelled inside the generator, so an idle stream stays open."""
        queue: asyncio.Queue[Event] = asyncio.Queue(maxsize=self._queue_size)
        for event in self.backlog(replay=replay, after=after)[-self._queue_size :]:
            queue.put_nowait(event)
        self._subscribers.add(queue)
        try:
            while True:
                if heartbeat is None:
                    yield await queue.get()
                    continue
                try:
                    yield await asyncio.wait_for(queue.get(), timeout=heartbeat)
                except TimeoutError:
                    yield None
        finally:
            self._subscribers.discard(queue)

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)
