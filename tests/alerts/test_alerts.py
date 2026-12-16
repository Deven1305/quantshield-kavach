"""Alerts: the deck's Hinglish L4 card word for word, every kind in every language from the event's numbers only,
Indian digit grouping, one message per incident, Telegram's buttons, and a resume that needs a verified code."""

import asyncio
import json

import httpx
import jinja2
import pytest
import respx

from kavach.alerts.dispatcher import AlertDispatcher
from kavach.alerts.render import BUTTONS, KINDS, LANGS, inr, render
from kavach.alerts.telegram import ConsoleNotifier, TelegramNotifier
from kavach.gateway.bus import Event

DECK_EVENT = {
    "name": "Riya",
    "underlying": "BTC",
    "move_pct": 10,
    "bot": "strangle bot",
    "delta_limit_btc": "0.30",
    "closed": "2 short puts",
    "seconds": "2.1",
    "day_loss_inr": 14620,
    "cap_inr": 15000,
    "since": "02:21",
    "p_value": 0.004,
}
DECK_CARD = (
    "Riya, BTC tezi se 10% se zyada gira. Aapke strangle bot ne apni delta limit (0.30 BTC) chhoo li. Kavach ne kya "
    "kiya: naye risk wale orders band, aur 2 short puts 2.1 sec mein wapas kharide. Aaj ka loss Rs 14,620, aapki limit "
    "Rs 15,000. Bot paused hai. Wajah: 02:21 se market apne normal pattern se bahar tha (p = 0.004)."
)
EVENTS = {
    "l1": {
        "name": "Riya",
        "bot": "strangle bot",
        "since": "02:21",
        "feature": "pace_1m",
        "value": 41,
        "band": "3 to 9",
        "p_value": 0.0007,
    },
    "l2": {"name": "Riya", "bot": "strangle bot", "pace": 43, "lane_pace": 20, "cause": "pace"},
    "l3": {"name": "Riya", "bot": "strangle bot", "reasons": "HEDGE_ONLY_PRODUCT, PACE_ABOVE_LANE"},
    "frozen": {"name": "agent-01", "bot": "AI agent", "reasons": "leaked key pattern: an order in SOL"},
    "l4": DECK_EVENT,
    "held": {"name": "agent-01", "action": "close all positions"},
    "mandate": {"strategy": "btc-3x-trend", "diff": "leverage 3x -> 20x; underlying BTC -> PEPE"},
    "herd": {"count": 10, "archetype": "options_seller", "tripped": "riya-7f2a"},
}


def test_the_hinglish_l4_alert_is_the_decks_card():
    assert render("l4", DECK_EVENT, "hinglish") == DECK_CARD
    assert BUTTONS["hinglish"] == ("Resume (2FA)", "Paused rakho", "Report dekho")


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("kind", KINDS)
def test_every_kind_renders_in_every_language_from_the_events_numbers(kind, lang):
    text = render(kind, EVENTS[kind], lang)
    assert text and "{{" not in text
    for value in EVENTS[kind].values():
        if isinstance(value, int) and value >= 1000:
            assert inr(value) in text
        elif isinstance(value, int | float):
            assert str(value) in text


@pytest.mark.parametrize("lang", LANGS)
def test_an_l2_from_drift_says_drift_not_pace(lang):
    fields = {"name": "Riya", "bot": "strangle bot", "pace": 0, "lane_pace": 20, "cause": "drift"}
    text = render("l2", fields | {"strong_ticks": 3, "window": 10}, lang)
    assert "alpha/10" in text and "3" in text and "10" in text and "20" in text
    assert render("l2", EVENTS["l2"], lang) != text


def test_a_missing_field_fails_instead_of_printing_a_blank():
    with pytest.raises(jinja2.UndefinedError):
        render("l4", {k: v for k, v in DECK_EVENT.items() if k != "day_loss_inr"}, "en")
    with pytest.raises(ValueError):
        render("l9", DECK_EVENT, "en")
    with pytest.raises(ValueError):
        render("l4", DECK_EVENT, "fr")


def test_indian_digit_grouping():
    assert [inr(v) for v in (999, 14620, 15000, 255000, 10_000_000, -71811)] == [
        "999", "14,620", "15,000", "2,55,000", "1,00,00,000", "-71,811",
    ]  # fmt: skip


class FakeGateway:
    """Enough of the gateway for the dispatcher: a bus and an empty store and state."""

    def __init__(self):
        from kavach.gateway.bus import EventBus

        self.bus = EventBus()
        self.store = type(
            "S", (), {"principal": staticmethod(lambda key: None), "product": staticmethod(lambda s: None)}
        )()
        view = type("V", (), {"mark": staticmethod(lambda symbol: None)})()
        self.state = type("St", (), {"market_view": staticmethod(lambda: view)})()


async def test_one_message_per_incident_per_key():
    console = ConsoleNotifier(sink=lambda line: None)
    dispatcher = AlertDispatcher(FakeGateway(), console, lang="en", window=600, clock=lambda: 1000.0)
    herd = Event(1, "herd", 1000.0, {"count": 10, "archetype": "options_seller", "tripped": "riya-7f2a"})
    first, again = await dispatcher.handle(herd), await dispatcher.handle(herd)
    assert first["channel"] == "console" and first["delivered"] and again is None
    assert first["buttons"] == ["Resume (2FA)", "Keep paused", "Show report"]  # what the dashboard's phone draws
    assert len(console.sent) == 1 and "10 options_seller keys look like riya-7f2a" in console.sent[0]
    breach = Event(
        2,
        "mandate",
        1000.0,
        {"kind": "breach", "strategy": "btc-3x-trend", "diff": {"leverage": {"mandate": "3x", "order": "20x"}}},
    )
    assert (await dispatcher.handle(breach))["kind"] == "mandate"
    assert [e.data["kind"] for e in dispatcher._gateway.bus.recent("alert")] == ["herd", "mandate"]


async def test_live_events_held_frozen_and_a_list_in_a_mandate_diff():
    """The shapes the gateway, the ladder and the copy engine really publish (seen on the dashboard)."""
    console = ConsoleNotifier(sink=lambda line: None)
    dispatcher = AlertDispatcher(FakeGateway(), console, lang="en", window=600, clock=lambda: 1000.0)
    pending = {"id": "a1", "principal": "agent-01", "action": "CloseAllPositions", "symbol": "*", "status": "pending"}
    held = await dispatcher.handle(Event(1, "approval", 1000.0, pending))
    assert held["kind"] == "held" and "a close all positions request is held for your 2FA" in held["text"]
    done = Event(2, "approval", 1000.0, {**pending, "status": "approved"})
    assert await dispatcher.handle(done) is None  # resolving it is not a new alert

    def ladder(seq, mode, cause, reasons):
        data = {"key": "agent-01", "to_mode": mode, "cause": cause, "ts": 1000.0, "numbers": {"reasons": reasons}}
        return Event(seq, "ladder", 1000.0, data)

    l3 = await dispatcher.handle(ladder(3, "L3_RISK_REDUCING", "lane broken", ["LEVERAGE_ABOVE_LANE"]))
    pattern = "leaked-key pattern: an order in SOL, which this key never traded"
    frozen = await dispatcher.handle(ladder(4, "FROZEN_2FA", pattern, ["SYMBOL_NOT_IN_LANE"]))
    assert l3["kind"] == "l3" and "broke its lane: LEVERAGE_ABOVE_LANE. Only risk-reducing" in l3["text"]
    assert frozen["kind"] == "frozen" and "Every order is refused" in frozen["text"]  # not hidden behind the L3 one
    assert f"key is frozen: {pattern} (SYMBOL_NOT_IN_LANE)." in frozen["text"]
    diff = {"underlying": {"mandate": ["BTC"], "order": "PEPE"}, "leverage": {"mandate": "3x", "order": "20x"}}
    breach = Event(5, "mandate", 1000.0, {"kind": "breach", "strategy": "btc-3x-trend", "diff": diff})
    assert "left its mandate: underlying BTC -> PEPE; leverage 3x -> 20x." in (await dispatcher.handle(breach))["text"]


async def test_an_l1_alert_reads_like_a_person_wrote_it():
    """The watcher's raw floats become the digits that matter (seen in a dashboard rehearsal)."""
    console = ConsoleNotifier(sink=lambda line: None)
    dispatcher = AlertDispatcher(FakeGateway(), console, lang="en", window=600, clock=lambda: 1000.0)
    numbers = {"p_value": 0.00022035729118883343, "top_feature": "upnl_slope_inr_min", "value": -14.368466,
               "p10": -3.429917, "p90": 4.939314}  # fmt: skip
    data = {"key": "riya-7f2a", "to_mode": "L1_NUDGE", "cause": "drift", "ts": 1760129439.0, "numbers": numbers}
    alert = await dispatcher.handle(Event(1, "ladder", 1000.0, data))
    assert "P&L slope (Rs/min) -14.4 (forecast -3.4 to 4.9), p = 0.0002." in alert["text"]


TOKEN, CHAT = "123:secret-token", "4242"


@respx.mock
async def test_telegram_sends_three_buttons():
    route = respx.post(f"https://api.telegram.org/bot{TOKEN}/sendMessage").mock(
        return_value=httpx.Response(200, json={"ok": True, "result": {"message_id": 7}})
    )
    notifier = TelegramNotifier(TOKEN, CHAT)
    outcome = await notifier.send(DECK_CARD, BUTTONS["hinglish"], key="riya-7f2a", kind="l4")
    assert outcome == {"channel": "telegram", "delivered": True, "message_id": 7}
    sent = json.loads(route.calls.last.request.content)
    assert sent["chat_id"] == CHAT and sent["text"] == DECK_CARD
    buttons = sent["reply_markup"]["inline_keyboard"][0]
    assert [(b["text"], b["callback_data"]) for b in buttons] == [
        ("Resume (2FA)", "resume:riya-7f2a"), ("Paused rakho", "keep:riya-7f2a"), ("Report dekho", "report:riya-7f2a"),
    ]  # fmt: skip


@respx.mock
async def test_resume_from_the_chat_needs_a_code_that_verifies():
    respx.post(url__regex=rf"https://api.telegram.org/bot{TOKEN}/.*").mock(
        return_value=httpx.Response(200, json={"ok": True})
    )
    notifier = TelegramNotifier(TOKEN, CHAT)
    resumed = []

    async def resume(key, code):
        resumed.append((key, code))
        return code == "123456"

    def press(action, chat=CHAT):
        return {"callback_query": {"id": "q", "data": f"{action}:riya-7f2a", "message": {"chat": {"id": int(chat)}}}}

    def text(body, chat=CHAT):
        return {"message": {"chat": {"id": int(chat)}, "text": body}}

    assert await notifier.handle(press("resume", chat="999"), resume=resume, report=str) is None  # someone else's chat
    assert await notifier.handle(press("resume"), resume=resume, report=str) == "asked for a code for riya-7f2a"
    assert await notifier.handle(text("hello"), resume=resume, report=str) is None
    assert await notifier.handle(text("000000"), resume=resume, report=str) == "resume riya-7f2a: refused"
    await notifier.handle(press("resume"), resume=resume, report=str)
    assert await notifier.handle(text(" 123456 "), resume=resume, report=str) == "resume riya-7f2a: ok"
    assert resumed == [("riya-7f2a", "000000"), ("riya-7f2a", "123456")]
    assert await notifier.handle(press("keep"), resume=resume, report=str) == "kept riya-7f2a paused"
    assert (
        await notifier.handle(press("report"), resume=resume, report=lambda k: f"report {k}")
        == "sent the report for riya-7f2a"
    )


async def test_the_server_alerts_on_the_console_without_a_telegram_token(tmp_path, monkeypatch):
    from pydantic import SecretStr

    from kavach.config import Settings
    from kavach.server import create_server_app

    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    settings = Settings(_env_file=None, kavach_admin_token=SecretStr("admin"), forecaster="ewma", alert_lang="en")
    app = create_server_app(settings, db=tmp_path / "kavach.duckdb")
    async with app.router.lifespan_context(app):
        alerts = app.state.alerts
        assert isinstance(alerts.notifier, ConsoleNotifier) and alerts.lang == "en"
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://kavach") as client:
            assert (await client.get("/kavach/alerts")).status_code == 401
            assert (await client.get("/kavach/alerts", headers={"kavach-admin": "admin"})).json() == []


BASE = f"https://api.telegram.org/bot{TOKEN}"


@respx.mock
async def test_telegram_check_names_the_bot_or_says_what_is_wrong():
    me = respx.post(f"{BASE}/getMe").mock(
        return_value=httpx.Response(200, json={"ok": True, "result": {"username": "kavach_owner_bot"}})
    )
    chat = respx.post(f"{BASE}/getChat").mock(return_value=httpx.Response(200, json={"ok": True, "result": {}}))
    assert await TelegramNotifier(TOKEN, CHAT).check() == {"ok": True, "bot": "@kavach_owner_bot"}
    chat.mock(return_value=httpx.Response(400, json={"ok": False, "description": "Bad Request: chat not found"}))
    missing = await TelegramNotifier(TOKEN, CHAT).check()
    assert missing["ok"] is False and missing["bot"] == "@kavach_owner_bot" and "chat not found" in missing["error"]
    me.mock(return_value=httpx.Response(401, json={"ok": False, "error_code": 401, "description": "Unauthorized"}))
    assert await TelegramNotifier(TOKEN, CHAT).check() == {"ok": False, "error": "Unauthorized"}
    me.mock(side_effect=httpx.ConnectError("no route"))
    assert await TelegramNotifier(TOKEN, CHAT).check() == {
        "ok": False,
        "error": "Telegram did not answer (ConnectError)",
    }


def stop_after(n):
    """A sleep that records its waits and ends the poll after ``n`` of them."""
    waits = []

    async def sleep(seconds):
        waits.append(seconds)
        if len(waits) == n:
            raise asyncio.CancelledError

    return waits, sleep


@respx.mock
async def test_the_poll_waits_instead_of_spinning_when_telegram_refuses(caplog):
    refused = {"ok": False, "error_code": 409, "description": "Conflict: terminated by other getUpdates request"}
    route = respx.post(f"{BASE}/getUpdates").mock(return_value=httpx.Response(409, json=refused))
    waits, sleep = stop_after(3)
    notifier = TelegramNotifier(TOKEN, CHAT, sleep=sleep)
    with caplog.at_level("WARNING", logger="kavach.alerts"), pytest.raises(asyncio.CancelledError):
        await notifier.poll(resume=None, report=str)
    assert waits == [10, 10, 10] and route.call_count == 3
    assert len([r for r in caplog.records if "poll refused" in r.getMessage()]) == 1  # logged once while it lasts
    assert route.calls.last.request.extensions["timeout"]["read"] == 35  # outlasts Telegram's 25 s long poll
    assert TOKEN not in caplog.text


@respx.mock
async def test_the_poll_survives_broken_replies_and_a_wrong_token_waits_longer():
    route = respx.post(f"{BASE}/getUpdates").mock(
        side_effect=[
            httpx.Response(502, text="<html>bad gateway</html>"),
            httpx.ConnectError("down"),
            httpx.Response(401, json={"ok": False, "error_code": 401, "description": "Unauthorized"}),
        ]
    )
    waits, sleep = stop_after(3)
    with pytest.raises(asyncio.CancelledError):
        await TelegramNotifier(TOKEN, CHAT, sleep=sleep).poll(resume=None, report=str)
    assert waits == [10, 5, 60] and route.call_count == 3
