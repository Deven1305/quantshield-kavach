"""One clear alert per incident: bus events become messages in the owner's language, every number from the events
and the state cache (rule 4).

- A ladder move to L1, L2, L3 or FROZEN_2FA alerts at once; L4 alerts when the flatten has finished, with what it
  closed and how long it took. The "since" time and p-value come from the incident's first drift alarm (an L4
  within ``INCIDENT_WINDOW`` of it is the same incident, even after a cool-down), and the underlying's move is
  measured from the mark at that alarm.
- A call held for 2FA (its approval is created pending), a mandate breach and a herd warning alert too.
- At most one message per incident per key: the same (key, kind) within ``window`` seconds is not sent again.
Each alert is published on the ``alert`` topic for the dashboard, with where it went.
"""

from __future__ import annotations

import contextlib
import logging
import math
import re
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from kavach.alerts.render import BUTTONS, render
from kavach.gateway.bus import Event
from kavach.gateway.service import GatewayService

log = logging.getLogger("kavach.alerts")
IST = timedelta(hours=5, minutes=30)
BOT_NAMES = {
    "options_seller": "strangle bot",
    "perp_grid": "grid bot",
    "trend_follower": "trend bot",
    "market_maker_lite": "market-making bot",
    "agent_default": "AI agent",
}
INCIDENT_WINDOW = 3600.0  # seconds from a drift alarm in which an L4 is explained by it
LEVEL_KINDS = {"L1_NUDGE": "l1", "L2_THROTTLE": "l2", "L3_RISK_REDUCING": "l3", "FROZEN_2FA": "frozen"}


class Notifier(Protocol):
    channel: str

    async def send(self, text: str, buttons: tuple[str, ...], *, key: str, kind: str) -> dict[str, Any]: ...


def _hhmm(ts: float) -> str:
    return (datetime.fromtimestamp(ts, UTC) + IST).strftime("%H:%M")


FEATURES = {
    "upnl_slope_inr_min": "P&L slope (Rs/min)",
    "net_delta_btc": "net delta (BTC)",
    "pace_1m": "pace (orders/min)",
    "mean_size": "order size",
    "cancel_ratio": "cancel ratio",
    "error_rate": "error rate",
}


def _num(value: Any) -> str:
    """A measured value as a person reads it on a phone: -14.4, not -14.368466."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return str(value)
    if isinstance(value, int) or abs(value) >= 100:
        return f"{value:.0f}"
    return f"{value:.1f}" if abs(value) >= 1 else f"{value:.3f}"


def _p(value: Any) -> str:
    """A p-value with the digits that matter: 0.004, 0.0002, < 0.0001."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return str(value)
    if value >= 0.001:
        return f"{value:.3f}"
    return f"{value:.4f}" if value >= 0.0001 else "< 0.0001"


def _words(action: str) -> str:
    """A Cedar action name as the owner reads it: 'CloseAllPositions' -> 'close all positions'."""
    return re.sub(r"(?<!^)(?=[A-Z])", " ", action).lower()


def _plain(value: Any) -> str:
    """A mandate value as text: a list of underlyings reads 'BTC, ETH', not "['BTC', 'ETH']"."""
    return ", ".join(str(v) for v in value) if isinstance(value, list | tuple) else str(value)


def _closed(orders: list[dict[str, Any]], gateway: GatewayService) -> str:
    """What a flatten bought or sold back, by instrument: '2 short puts', '1 short put and 1 short call'."""
    totals: dict[str, int] = {}
    for order in orders:
        if not order.get("allowed"):
            continue
        product = gateway.store.product(str(order.get("symbol")))
        kind = {"put_options": "put", "call_options": "call"}.get(product.contract_type if product else "", "perp")
        totals[kind] = totals.get(kind, 0) + int(order.get("size") or 0)
    parts = []
    for kind, contracts in totals.items():
        if kind == "perp":
            parts.append(f"the {contracts * 0.001:.3f} BTC hedge")
        else:
            lots = contracts / 100
            count = f"{lots:g}" if lots == int(lots) else f"{contracts} contracts of"
            parts.append(f"{count} short {kind}{'s' if lots != 1 else ''}")
    return " and ".join(parts) or "nothing"


class AlertDispatcher:
    def __init__(
        self,
        gateway: GatewayService,
        notifier: Notifier,
        *,
        lang: str = "hinglish",
        names: dict[str, str] | None = None,
        window: float = 600.0,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._gateway = gateway
        self.notifier = notifier
        self.lang = lang
        self._names = dict(names or {})
        self._window = window
        self._clock = clock
        self._last_sent: dict[tuple[str, str], float] = {}
        self._incident: dict[str, dict[str, Any]] = {}  # key -> first drift alarm: ts, p, mark
        self.sent: list[dict[str, Any]] = []

    def _who(self, key: str) -> dict[str, Any]:
        principal = self._gateway.store.principal(key)
        archetype = principal.archetype if principal else ""
        return {"name": self._names.get(key, key), "bot": BOT_NAMES.get(archetype, "bot")}

    def _remember_alarm(self, key: str, data: dict[str, Any]) -> None:
        numbers, known = data.get("numbers") or {}, self._incident.get(key)
        if numbers.get("p_value") is not None and (known is None or data["ts"] - known["ts"] > INCIDENT_WINDOW):
            mark = self._gateway.state.market_view().mark("BTCUSD")
            self._incident[key] = {
                "ts": data["ts"],
                "p_value": numbers["p_value"],
                "mark": float(mark) if mark else None,
            }

    def compose(self, event: Event) -> tuple[str, str, dict[str, Any]] | None:
        data = event.data
        if event.topic == "ladder":
            key, mode = str(data["key"]), str(data["to_mode"])
            if mode == "L1_NUDGE" and not str(data.get("cause", "")).startswith("herd"):
                self._remember_alarm(key, data)
            kind = LEVEL_KINDS.get(mode)
            if kind is None or str(data.get("cause", "")).startswith("herd"):
                return None  # L4 alerts when its flatten is done; herd warnings alert from the herd topic
            numbers = data.get("numbers") or {}
            fields = self._who(key)
            if kind == "l1":
                band = f"{_num(numbers.get('p10', '?'))} to {_num(numbers.get('p90', '?'))}"
                feature = str(numbers.get("top_feature"))
                fields |= {
                    "since": _hhmm(data["ts"]),
                    "feature": FEATURES.get(feature, feature),
                    "value": _num(numbers.get("value")),
                    "band": band,
                    "p_value": _p(numbers.get("p_value")),
                }
            elif kind == "l2":
                principal = self._gateway.store.principal(key)
                pace = self._gateway.state.snapshot(key).pace_1m
                fields |= {"pace": pace, "lane_pace": principal.lane.max_pace_1m if principal else "?"}
                if "pace" in str(data.get("cause", "")):
                    fields |= {"cause": "pace"}
                else:  # persistent drift
                    fields |= {"cause": "drift", "strong_ticks": numbers.get("strong_ticks", "?"),
                               "window": numbers.get("window", "?")}  # fmt: skip
            elif kind == "frozen":  # the pattern that froze it, then the codes of the order that showed it
                codes = ", ".join(numbers.get("reasons") or [])
                fields |= {"reasons": f"{data.get('cause')} ({codes})" if codes else str(data.get("cause"))}
            else:
                fields |= {"reasons": ", ".join(numbers.get("reasons") or [str(data.get("cause"))])}
            return kind, key, fields
        if event.topic == "action" and data.get("kind") == "flatten":
            key = str(data["key"])
            principal = self._gateway.store.principal(key)
            report = data.get("detail") or {}
            incident = self._incident.get(key) or {}
            if incident and data["ts"] - incident["ts"] > INCIDENT_WINDOW:
                incident = {}  # an old alarm does not explain this flatten
            mark = self._gateway.state.market_view().mark("BTCUSD")
            start_mark = incident.get("mark")
            move = 0.0 if not (start_mark and mark) else max(0.0, (start_mark - float(mark)) / start_mark * 100)
            seconds = (report.get("finished") or data["ts"]) - (report.get("started") or data["ts"])
            fields = self._who(key) | {
                "underlying": (principal.lane.allowed_underlyings[0] if principal else "BTC"),
                "move_pct": math.floor(move),
                "delta_limit_btc": f"{(principal.lane.max_net_delta_milli if principal else 0) / 1000:.2f}",
                "closed": _closed(report.get("orders") or [], self._gateway),
                "seconds": f"{seconds:.1f}",
                "day_loss_inr": max(0, -self._gateway.state.snapshot(key).day_pnl_inr),
                "cap_inr": principal.lane.day_loss_cap_inr if principal else 0,
                "since": _hhmm(incident["ts"]) if incident else _hhmm(data["ts"]),
                "p_value": _p(incident.get("p_value", "n/a")),
            }
            return "l4", key, fields
        if event.topic == "approval" and data.get("status") == "pending":
            key = str(data.get("principal"))
            return "held", key, self._who(key) | {"action": _words(str(data.get("action", "CloseAllPositions")))}
        if event.topic == "mandate" and data.get("kind") == "breach":
            diff = "; ".join(
                f"{k} {_plain(v['mandate'])} -> {_plain(v['order'])}" for k, v in (data.get("diff") or {}).items()
            )
            return "mandate", str(data["strategy"]), {"strategy": data["strategy"], "diff": diff}
        if event.topic == "herd" and data.get("count"):
            fields = {"count": data["count"], "archetype": data["archetype"], "tripped": data["tripped"]}
            return "herd", str(data["tripped"]), fields
        return None

    async def handle(self, event: Event) -> dict[str, Any] | None:
        composed = self.compose(event)
        if composed is None:
            return None
        kind, key, fields = composed
        now = self._clock()
        last = self._last_sent.get((key, kind))
        if last is not None and now - last < self._window:
            return None  # one message per incident per key
        self._last_sent[(key, kind)] = now
        text = render(kind, fields, self.lang)
        outcome = await self.notifier.send(text, BUTTONS[self.lang], key=key, kind=kind)
        buttons = list(BUTTONS[self.lang])  # as the owner's phone shows them under the message
        alert = {
            "ts": now,
            "key": key,
            "kind": kind,
            "lang": self.lang,
            "text": text,
            "buttons": buttons,
            "fields": fields,
        }
        alert |= outcome
        self.sent.append(alert)
        self._gateway.bus.publish("alert", alert)
        return alert

    async def run(self) -> None:
        async with contextlib.aclosing(self._gateway.bus.subscribe()) as feed:
            async for event in feed:
                if event is None:
                    continue
                try:
                    await self.handle(event)
                except Exception:  # one bad alert must not stop the others
                    log.exception("alert for a %s event failed", event.topic)
