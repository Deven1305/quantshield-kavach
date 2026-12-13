"""Alerts: the deck's Hinglish L4 card word for word, every kind in every language from the event's numbers only,
Indian digit grouping, one message per incident, Telegram's buttons, and a resume that needs a verified code."""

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
    "l2": {"name": "Riya", "bot": "strangle bot", "pace": 43, "lane_pace": 20},
    "l3": {"name": "Riya", "bot": "strangle bot", "reasons": "HEDGE_ONLY_PRODUCT, PACE_ABOVE_LANE"},
    "l4": DECK_EVENT,
    "held": {"name": "agent-01", "action": "close_all_positions"},
    "mandate": {"strategy": "btc-3x-trend", "diff": "leverage 3x -> 20x; underlying ['BTC'] -> PEPE"},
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


async def test_one_message_per_incident_per_key():
    console = ConsoleNotifier(sink=lambda line: None)
    dispatcher = AlertDispatcher(FakeGateway(), console, lang="en", window=600, clock=lambda: 1000.0)
    herd = Event(1, "herd", 1000.0, {"count": 10, "archetype": "options_seller", "tripped": "riya-7f2a"})
    first, again = await dispatcher.handle(herd), await dispatcher.handle(herd)
    assert first["channel"] == "console" and first["delivered"] and again is None
    assert len(console.sent) == 1 and "10 options_seller keys look like riya-7f2a" in console.sent[0]
    breach = Event(
        2,
        "mandate",
        1000.0,
        {"kind": "breach", "strategy": "btc-3x-trend", "diff": {"leverage": {"mandate": "3x", "order": "20x"}}},
    )
    assert (await dispatcher.handle(breach))["kind"] == "mandate"
    assert [e.data["kind"] for e in dispatcher._gateway.bus.recent("alert")] == ["herd", "mandate"]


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
