"""The L4 alert from a real flatten: every number from the events and the state, in the owner's language."""

from decimal import Decimal

from kavach.alerts.dispatcher import AlertDispatcher
from kavach.alerts.telegram import ConsoleNotifier
from kavach.gateway.approvals import ApprovalBook
from kavach.gateway.bus import Event, EventBus
from kavach.gateway.decision import DecisionEngine
from kavach.gateway.decision_log import DecisionLog
from kavach.gateway.entities import EntityStore
from kavach.gateway.metrics import GatewayMetrics
from kavach.gateway.service import GatewayService
from kavach.sims.catalog import default_catalog
from kavach.sims.principals import DEMO_PRINCIPALS, RIYA_ID
from kavach.state.cache import StateCache
from kavach.venue.dryrun import DryRunVenue
from kavach.venue.replay_market import utc

T_ALARM, T_DONE = utc("2025-10-10T20:51"), utc("2025-10-10T21:15:02")
PUT = "P-BTC-112000-171025"


class Clock:
    def __init__(self) -> None:
        self.now = T_ALARM

    def __call__(self) -> float:
        return self.now


async def test_the_l4_alert_is_composed_from_the_log():
    clock = Clock()
    catalog = default_catalog()
    products = {p.symbol: p for p in catalog}
    state = StateCache(clock=clock, product_lookup=products.get, inr_per_usd=Decimal(85))
    gateway = GatewayService(
        store=EntityStore(list(DEMO_PRINCIPALS), catalog), engine=DecisionEngine(), state=state,
        venue=DryRunVenue(catalog), bus=EventBus(clock=clock), decision_log=DecisionLog(), metrics=GatewayMetrics(),
        approvals=ApprovalBook(), tokens={}, clock=clock,
    )  # fmt: skip
    console = ConsoleNotifier(sink=lambda line: None)
    dispatcher = AlertDispatcher(gateway, console, lang="hinglish", names={RIYA_ID: "Riya"}, clock=clock)
    state.set_mark("BTCUSD", Decimal("116800"))
    numbers = {"p_value": 0.004, "top_feature": "upnl_slope_inr_min", "value": -900.0, "p10": -40, "p90": 35}
    l1 = {
        "key": RIYA_ID,
        "ts": T_ALARM,
        "from_mode": "NORMAL",
        "to_mode": "L1_NUDGE",
        "cause": "drift",
        "numbers": numbers,
    }
    first = await dispatcher.handle(Event(1, "ladder", T_ALARM, l1))
    assert first["kind"] == "l1" and "02:21" in first["text"] and "p = 0.004" in first["text"]
    calm = {"key": RIYA_ID, "ts": T_ALARM + 330, "from_mode": "L1_NUDGE", "to_mode": "NORMAL", "cause": "cool-down"}
    assert await dispatcher.handle(Event(2, "ladder", T_ALARM + 330, calm)) is None  # the same incident goes on
    # the crash: BTC 11% lower; the short put closed for a loss of Rs 14,620 (with fees)
    clock.now = T_DONE
    state.set_mark("BTCUSD", Decimal("103900"))
    state.apply_fill(RIYA_ID, PUT, "sell", 200, Decimal("1000"))
    state.apply_fill(RIYA_ID, PUT, "buy", 200, Decimal(str(1000 + 14620 / 85 / 0.2)))
    slice_ = {"symbol": PUT, "side": "buy", "size": 100, "allowed": True}
    report = {"started": T_DONE - 2.1, "finished": T_DONE, "orders": [slice_, slice_]}
    flatten = {"ts": T_DONE, "key": RIYA_ID, "kind": "flatten", "detail": report, "result": {"ok": True}}
    alert = await dispatcher.handle(Event(3, "action", T_DONE, flatten))
    assert alert["kind"] == "l4"
    assert alert["text"] == (
        "Riya, BTC tezi se 11% se zyada gira. Aapke strangle bot ne apni delta limit (0.30 BTC) chhoo li. Kavach ne "
        "kya kiya: naye risk wale orders band, aur 2 short puts 2.1 sec mein wapas kharide. Aaj ka loss Rs 14,620, "
        "aapki limit Rs 15,000. Bot paused hai. Wajah: 02:21 se market apne normal pattern se bahar tha (p = 0.004)."
    )
    assert [e.data["kind"] for e in gateway.bus.recent("alert")] == ["l1", "l4"]
