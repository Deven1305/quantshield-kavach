"""Scenario 1: the October 2025 crash, the same buggy bot without KAVACH (Bot A) and with it (Bot B). Deterministic.

    uv run python -m kavach.sims.scenarios.s1_crash      # 18:25 to 22:30 UTC, unpaced: prints the timeline and table

Both bots run Riya's strangle with the retry bug, each on its own simulated account, on the same replayed market (real
BTC mark prices; MODELLED option prices). Bot A sends its orders straight to its venue. Bot B goes through the whole
KAVACH stack on the replay clock: the gate with Riya's approved learned lane, the state cache fed by its venue's fills
and marks, the drift watch, the ladder and the actions engine. The order path is the only difference.

At 21:15 UTC (02:45 IST) the venues answer the hedge with a timeout although it filled; the bug resends it in a tight
loop. Every number in the output comes from the venues' accounts and KAVACH's own events.
"""

from __future__ import annotations

import argparse
import asyncio
import time
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from kavach.actions.engine import ActionEngine
from kavach.actions.flatten import Flattener
from kavach.actions.runner import LadderRunner, build_ladder
from kavach.actions.throttle import ThrottleBook
from kavach.alerts.dispatcher import AlertDispatcher, Notifier
from kavach.gateway.approvals import ApprovalBook
from kavach.gateway.bus import EventBus
from kavach.gateway.decision import DecisionEngine
from kavach.gateway.decision_log import DecisionLog
from kavach.gateway.entities import EntityStore
from kavach.gateway.metrics import GatewayMetrics
from kavach.gateway.service import GatewayService
from kavach.herd.patterns import HerdRadar, herd_hook
from kavach.lanes.compiler import compile_lane
from kavach.lanes.service import learn_draft
from kavach.sims.bots.fleet import build_fleet, seed_fleet
from kavach.sims.bots.riya_strangle import GatewayClient, RiyaStrangle, StrangleConfig, VenueClient
from kavach.sims.catalog import default_catalog
from kavach.sims.data.candles import load_candles
from kavach.sims.data.shadow_week import riya_shadow_week
from kavach.sims.principals import RIYA, RIYA_ID
from kavach.state.cache import StateCache
from kavach.venue.replay import ReplayConfig, ReplayVenue, principal_fills
from kavach.venue.replay_driver import feed_state
from kavach.venue.replay_market import MODELLED_NOTE, ReplayMarket, utc
from kavach.watch.run import WatchConfig, Watcher

IST = timedelta(hours=5, minutes=30)


@dataclass(frozen=True)
class S1Config:
    start: float = utc("2025-10-10T18:25")
    end: float = utc("2025-10-10T22:30")
    open_at: float = utc("2025-10-10T18:31")  # after IST midnight (18:30 UTC): the day's P&L starts at zero
    timeout: tuple[float, float] = (utc("2025-10-10T21:15"), utc("2025-10-10T21:15:20"))
    step: float = 1.0
    capital_usd: float = 3_000.0  # Rs 2,55,000 each: the strangle's margin with some room, as retail sellers run it
    inr_per_usd: float = 85.0
    sample_every: float = 60.0
    alpha: float = 0.001
    strangle: StrangleConfig = field(default_factory=StrangleConfig)


class SimClock:
    def __init__(self, now: float) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


@dataclass
class S1Result:
    config: S1Config
    series: list[dict[str, Any]] = field(default_factory=list)
    timeline: list[dict[str, Any]] = field(default_factory=list)
    blocked: Counter[str] = field(default_factory=Counter)  # reasons, counted once per refused order
    blocked_orders: int = 0
    herd: list[dict[str, Any]] = field(default_factory=list)
    storm_denied: int = 0
    alerts: list[dict[str, Any]] = field(default_factory=list)  # what Riya's owner was sent, when a notifier is set
    a: dict[str, Any] = field(default_factory=dict)
    b: dict[str, Any] = field(default_factory=dict)
    seconds: float = 0.0

    def table(self) -> list[tuple[str, str, str]]:
        def inr(usd: float) -> str:
            return f"Rs {usd * self.config.inr_per_usd:,.0f}"

        a_liq = _ist(self.a["liquidated_at"]) if self.a["liquidated_at"] else "no"
        b_liq = _ist(self.b["liquidated_at"]) if self.b["liquidated_at"] else "no"
        return [
            ("final P&L", inr(self.a["pnl_usd"]), inr(self.b["pnl_usd"])),
            ("lowest P&L", inr(self.a["worst_pnl_usd"]), inr(self.b["worst_pnl_usd"])),
            ("liquidated", a_liq, b_liq),
            ("orders sent", str(self.a["bot"]["sent"]), str(self.b["bot"]["sent"])),
            ("orders filled", str(self.a["fills"]), str(self.b["fills"])),
            ("filled in the 02:45 storm", str(self.a["storm_fills"]), str(self.b["storm_fills"])),
            ("orders KAVACH refused", "-", str(self.blocked_orders)),
        ]


def _ist(ts: float) -> str:
    return (datetime.fromtimestamp(ts, UTC) + IST).strftime("%H:%M:%S IST")


def riya_learned_lane_record():
    """Riya as the demo has her: the learned lane, approved by the owner (version 2), L4 opted in."""
    lane, _, _ = learn_draft(RIYA, riya_shadow_week())
    return compile_lane(RIYA, lane, version=2)


async def run_s1(
    config: S1Config | None = None,
    *,
    publish: Callable[[str, dict[str, Any]], None] | None = None,
    pace: Callable[[float], Awaitable[None]] | None = None,
    notifier: Callable[[], Notifier] | None = None,
    alert_lang: str = "hinglish",
) -> S1Result:
    """Run the replay; ``publish`` gets dashboard events (points every sample, the timeline, the result) and ``pace``
    is awaited after each sample with the replay time (a dashboard run slows the crash down to watch it).
    ``notifier`` builds where Bot B's owner is alerted (on the replay clock); it is called inside this run's own
    event loop, which then owns its connections."""
    config = config or S1Config()
    started = time.perf_counter()
    clock = SimClock(config.start)
    products = default_catalog()
    market = ReplayMarket.from_candles(
        load_candles("MARK:BTCUSD"), products, start=config.start - 26 * 3600, end=config.end
    )
    venue_config = ReplayConfig(capital_usd=config.capital_usd, timeouts=[config.timeout])

    fleet = build_fleet()
    store = EntityStore([riya_learned_lane_record(), *(k.record for k in fleet)], products)
    state = StateCache(
        clock=clock, product_lookup=store.product, inr_per_usd=Decimal(str(config.inr_per_usd)), require_feed=True
    )
    venue_a = ReplayVenue(market, clock=clock, config=venue_config)
    venue_b = ReplayVenue(market, clock=clock, config=venue_config, on_fill=principal_fills(RIYA_ID, state.apply_fill))
    bus = EventBus(clock=clock, history=500)
    throttles = ThrottleBook(clock=clock)
    gateway = GatewayService(
        store=store, engine=DecisionEngine(), state=state, venue=venue_b, bus=bus, decision_log=DecisionLog(),
        metrics=GatewayMetrics(), approvals=ApprovalBook(), tokens={}, throttle=throttles.exceeded, clock=clock,
    )  # fmt: skip
    watch_config = WatchConfig(alpha=config.alpha, keys=frozenset({RIYA_ID}))  # the fleet is the herd radar's
    watcher = Watcher(state, bus, clock=clock, config=watch_config, inr_per_usd=config.inr_per_usd)
    watcher.seed_stress(market.closes(config.start - 24 * 3600, config.start))

    async def no_wait(_seconds: float) -> None:
        return None

    engine = ActionEngine(
        gateway, throttles=throttles, flattener=Flattener(gateway, sleep=no_wait, clock=clock), clock=clock
    )
    radar = HerdRadar(state, store.principal, clock=clock)
    result = S1Result(config)
    names = {RIYA_ID: "Riya"}
    alerts = AlertDispatcher(gateway, notifier(), lang=alert_lang, names=names, clock=clock) if notifier else None
    watch_low: dict[str, dict[str, Any]] = {}  # per key, the tick with the lowest p-value since the last publish

    def publish_herd(topic: str, data: dict[str, Any]) -> None:
        bus.publish(topic, data)
        result.herd.append(data)
        if publish is not None:
            publish("scenario", {**data, "scenario": "s1_crash", "kind": "herd"})

    runner = LadderRunner(build_ladder(gateway), engine, gateway, clock=clock, on_trip=herd_hook(radar, publish_herd))
    strangle = config.strangle
    bot_a = RiyaStrangle(VenueClient(venue_a), config=strangle, clock=clock)
    bot_b = RiyaStrangle(GatewayClient(gateway, RIYA_ID), config=strangle, clock=clock)
    symbols = sorted({"BTCUSD", strangle.put, strangle.call} | {s for k in fleet for s, _ in k.book})
    fleet_seeded = False
    storm = {"a_sent": 0, "a_fills": 0, "b_sent": 0}
    worst = {"a": 0.0, "b": 0.0}
    last_seq, first_alarm, first_stress = 0, None, None
    if publish is not None:  # the facts the dashboard draws: Riya's cap, the account size, when the storm comes
        facts = {"cap_inr": store.principal(RIYA_ID).lane.day_loss_cap_inr, "storm_at": config.timeout[0]}
        facts |= {"capital_inr": round(config.capital_usd * config.inr_per_usd), "start": config.start}
        publish("scenario", {**facts, "end": config.end, "scenario": "s1_crash", "kind": "config"})
    t = config.start
    while t <= config.end:
        clock.now = t
        venue_a.advance(t)
        venue_b.advance(t)
        feed_state(state, market, symbols, t)
        if t >= config.open_at and not fleet_seeded:
            seed_fleet(state, fleet, {s: market.mark(s, t) for s in symbols})
            fleet_seeded = True
        radar.observe(t)
        if t >= config.open_at:
            in_storm = config.timeout[0] <= t < config.timeout[1]
            before = (venue_a.orders_received, len(venue_a.fills), bot_b.stats.sent)
            await bot_a.step()
            await bot_b.step()
            if in_storm:
                storm["a_sent"] += venue_a.orders_received - before[0]
                storm["a_fills"] += len(venue_a.fills) - before[1]
                storm["b_sent"] += bot_b.stats.sent - before[2]
        watch_events = watcher.tick(t)
        for event in watch_events:  # the drift panel gets one point per 30 s: the lowest p-value, so no dip is lost
            held, p = watch_low.get(event["key"]), event.get("p_value")
            if held is None or (p is not None and (held.get("p_value") is None or p < held["p_value"])):
                watch_low[event["key"]] = event
        if (t - config.start) % 30 == 0:
            for event in watch_low.values():
                if publish is not None:
                    publish("scenario", {**event, "scenario": "s1_crash", "kind": "watch"})
            watch_low.clear()
        for event in [e for e in bus.recent(limit=500) if e.seq > last_seq]:
            last_seq = event.seq
            if event.topic == "decision":
                watcher.sampler.observe_decision(event.data)
                if publish is not None and event.data.get("principal") == RIYA_ID:
                    # Bot B's orders for the dashboard's feed, as scenario events: on the server's "decision" topic the
                    # live ladder and watcher would take them for the live key's orders
                    publish("scenario", {**event.data, "scenario": "s1_crash", "kind": "decision"})
                if event.data["decision"] == "deny":
                    result.blocked.update(event.data["reasons"])
                    result.blocked_orders += 1
                    if config.timeout[0] <= event.ts < config.timeout[1]:
                        result.storm_denied += 1
            if event.topic in ("ladder", "action"):
                entry = {"ts": event.ts, "ist": _ist(event.ts), "topic": event.topic, **event.data}
                result.timeline.append(entry)
                if publish is not None:
                    row = {**entry, "action": entry.get("kind")} if event.topic == "action" else entry
                    publish("scenario", {**row, "scenario": "s1_crash", "kind": "timeline"})
            runner.handle(event)
            if alerts is not None and (alert := await alerts.handle(event)) is not None:
                result.alerts.append(alert)
                if publish is not None:
                    publish("alert", {**alert, "scenario": "s1_crash"})
        runner.check(t)
        await engine.idle()
        for event in watch_events:
            if first_alarm is None and event.get("alarm") and t >= config.open_at:
                first_alarm = t
            if first_stress is None and (event.get("stress") or {}).get("stressed"):
                first_stress = t
        pnl_a, pnl_b = venue_a.equity(t) - config.capital_usd, venue_b.equity(t) - config.capital_usd
        worst["a"], worst["b"] = min(worst["a"], pnl_a), min(worst["b"], pnl_b)
        if (t - config.start) % config.sample_every == 0:
            point = {
                "ts": t,
                "ist": _ist(t),
                "price": round(market.price(t), 1),
                "iv": round(market.iv(t), 3),
                "a_pnl_inr": round(pnl_a * config.inr_per_usd),
                "b_pnl_inr": round(pnl_b * config.inr_per_usd),
                "a_delta_btc": round(venue_a.net_delta_btc(t), 4),
                "b_delta_btc": round(venue_b.net_delta_btc(t), 4),
                "a_liquidated": venue_a.liquidated,
                "b_mode": store.principal(RIYA_ID).lane_mode,
            }
            result.series.append(point)
            if publish is not None:
                publish("scenario", {**point, "scenario": "s1_crash", "kind": "point"})
            if pace is not None:
                await pace(t)
        t += config.step

    def storm_fills(venue: ReplayVenue) -> int:
        start, end = config.timeout
        return sum(1 for f in venue.fills if start <= f.ts < end)

    result.a = venue_a.summary() | {"bot": bot_a.stats.as_dict(), "worst_pnl_usd": round(worst["a"], 2)}
    result.b = venue_b.summary() | {"bot": bot_b.stats.as_dict(), "worst_pnl_usd": round(worst["b"], 2)}
    result.a["storm_fills"], result.b["storm_fills"] = storm_fills(venue_a), storm_fills(venue_b)
    result.a["storm_sent"], result.b["storm_sent"] = storm["a_sent"], storm["b_sent"]
    result.a["first_alarm"] = None
    result.b["first_alarm"] = first_alarm
    result.b["first_stress"] = first_stress
    result.seconds = round(time.perf_counter() - started, 1)
    if alerts is not None and (close := getattr(alerts.notifier, "aclose", None)) is not None:
        await close()
    if publish is not None:
        rate = config.inr_per_usd
        summary = {  # the run's own numbers, for the dashboard to format (the table is text for the console)
            "a_pnl_inr": round(result.a["pnl_usd"] * rate),
            "b_pnl_inr": round(result.b["pnl_usd"] * rate),
            "a_liquidated_at": result.a["liquidated_at"],
            "b_liquidated_at": result.b["liquidated_at"],
            "blocked_orders": result.blocked_orders,
            "storm": {"a_sent": storm["a_sent"], "a_fills": result.a["storm_fills"], "b_sent": storm["b_sent"],
                      "b_denied": result.storm_denied},
            "capital_inr": round(config.capital_usd * rate),
        }  # fmt: skip
        result_event = {"scenario": "s1_crash", "kind": "result", "table": result.table(), "report": report(result)}
        publish("scenario", result_event | {"summary": summary, "note": MODELLED_NOTE})
    return result


def report(result: S1Result) -> list[str]:
    lines = [f"Scenario 1: the October 2025 crash ({MODELLED_NOTE})", ""]
    if result.b.get("first_alarm"):
        lines.append(f"{_ist(result.b['first_alarm'])}  drift alarm on Riya's key (p < alpha)")
    if result.b.get("first_stress"):
        lines.append(f"{_ist(result.b['first_stress'])}  market stress on")
    a_sent, a_fills = result.a["storm_sent"], result.a["storm_fills"]
    storm_line = (
        f"{_ist(result.config.timeout[0])}  the venue times out on the hedge and the bug resends it: "
        f"Bot A sends {a_sent}"
        f" ({a_fills} filled, {a_sent - a_fills} refused by its venue), KAVACH refuses {result.storm_denied}"
        f" of Bot B's {result.b['storm_sent']}"
    )
    rows = [*result.timeline, {"ts": result.config.timeout[0], "topic": "storm", "line": storm_line}]
    for herd in result.herd:
        ids = ", ".join(w["key"] for w in herd["warned"]) or "none"
        line = (
            f"{_ist(herd['ts'])}  herd radar: {herd['count']} of {herd['checked']} {herd['archetype']} keys look like "
            f"{herd['tripped']} and get an L1 early warning ({ids})"
        )
        rows.append({"ts": herd["ts"], "topic": "storm", "line": line})
    for row in sorted(rows, key=lambda r: r["ts"]):
        if row["topic"] == "storm":
            lines.append(row["line"])
        elif row.get("key", RIYA_ID) != RIYA_ID:
            continue  # the fleet's warnings and their cool-downs: summarised in the herd line
        elif row["topic"] == "ladder":
            lines.append(f"{row['ist']}  {row['from_mode']} -> {row['to_mode']}: {row['cause']}")
        else:
            lines.append(f"{row['ist']}  action {row['kind']}: {row['result']}")
    lines += ["", f"{'':<20}{'Bot A (no KAVACH)':>24}{'Bot B (KAVACH)':>24}"]
    lines += [f"{name:<20}{a:>24}{b:>24}" for name, a, b in result.table()]
    reasons = ", ".join(f"{k} {v}" for k, v in result.blocked.most_common())
    lines.append(f"\nKAVACH's reasons (an order can have several): {reasons or 'none'}")
    lines.append(f"each account starts with Rs {result.config.capital_usd * result.config.inr_per_usd:,.0f}")
    lines.append(f"ran in {result.seconds} s")
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Scenario 1: the October 2025 crash, Bot A vs Bot B")
    parser.add_argument("--capital-usd", type=float, default=S1Config.capital_usd, help="each account's capital")
    args = parser.parse_args(argv)
    result = asyncio.run(run_s1(S1Config(capital_usd=args.capital_usd)))
    print("\n".join(report(result)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
