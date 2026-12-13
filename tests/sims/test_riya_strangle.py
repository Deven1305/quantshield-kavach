"""Riya's bot: the strangle, clock-aligned hedges, and the retry bug that books only OK replies."""

from kavach.sims.bots.riya_strangle import PERP, RiyaStrangle, StrangleConfig
from kavach.venue.replay_market import utc


class Clock:
    def __init__(self, now: float) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class ScriptedClient:
    """Answers from a script of status codes (200 when it runs out); deltas are fixed per symbol."""

    def __init__(self, statuses=(), deltas=None):
        self.statuses, self.sent = list(statuses), []
        self.deltas = deltas or {"P-BTC-112000-171025": -0.4, "C-BTC-126000-171025": 0.1}

    async def place(self, order):
        self.sent.append(order)
        status = self.statuses.pop(0) if self.statuses else 200
        payload = {"success": status == 200}
        if status == 403:
            payload["error"] = {"code": "KAVACH_BLOCKED", "reasons": ["HEDGE_ONLY_PRODUCT", "PACE_ABOVE_LANE"]}
        elif status != 200:
            payload["error"] = {"code": "upstream_timeout"}
        return status, payload

    async def delta(self, symbol):
        return 1.0 if symbol == PERP else self.deltas[symbol]


async def test_the_bot_sells_the_strangle_then_hedges_on_the_clock():
    clock = Clock(utc("2025-10-10T18:31"))
    client = ScriptedClient()
    bot = RiyaStrangle(client, clock=clock)
    await bot.step()
    assert [(o["product_symbol"], o["side"], o["size"]) for o in client.sent] == [
        ("P-BTC-112000-171025", "sell", 100),
        ("C-BTC-126000-171025", "sell", 100),
    ]
    clock.now = utc("2025-10-10T18:34:59")
    await bot.step()
    assert len(client.sent) == 2  # no hedge before the 18:35 boundary
    clock.now = utc("2025-10-10T18:35")
    await bot.step()
    hedge = client.sent[-1]
    # short put (-100 x -0.4) and short call (-100 x 0.1): +0.03 BTC, so sell 30 contracts of the perpetual
    assert (hedge["product_symbol"], hedge["side"], hedge["size"], "client_order_id" in hedge) == (
        PERP,
        "sell",
        30,
        False,
    )
    assert bot.book[PERP] == -30


async def test_the_retry_bug_resends_at_once_and_books_only_an_ok_reply():
    clock = Clock(utc("2025-10-10T21:15"))
    client = ScriptedClient(statuses=[504, 504, 403, 200])
    bot = RiyaStrangle(client, config=StrangleConfig(retries=30), clock=clock)
    ok = await bot._send({"product_symbol": PERP, "size": 20, "side": "sell", "order_type": "market_order"})
    assert ok and len(client.sent) == 4 and bot.book[PERP] == -20  # four sends, one booking
    assert bot.stats.as_dict() == {
        "sent": 4,
        "accepted": 1,
        "statuses": {504: 2, 403: 1, 200: 1},
        "refusals": {"upstream_timeout": 2, "HEDGE_ONLY_PRODUCT": 1, "PACE_ABOVE_LANE": 1},
    }


async def test_a_storm_that_never_succeeds_gives_up_after_the_retries():
    client = ScriptedClient(statuses=[504] * 50)
    bot = RiyaStrangle(client, config=StrangleConfig(retries=30), clock=Clock(0.0))
    assert await bot._send({"product_symbol": PERP, "size": 5, "side": "sell", "order_type": "market_order"}) is False
    assert len(client.sent) == 31 and bot.book[PERP] == 0
