"""The console's testnet account: Delta's balances, positions and open orders, cached so an open console stays cheap."""

from decimal import Decimal

from kavach.console.account import TestnetAccount
from kavach.state.cache import StateCache


class FakeRest:
    def __init__(self) -> None:
        self.calls = 0
        self.fail = False

    @staticmethod
    def result(payload):
        return payload.get("result")

    async def get_wallet_balances(self):
        self.calls += 1
        if self.fail:
            raise TimeoutError
        return {"result": [{"asset_symbol": "USD", "balance": "1000.5", "available_balance": "900"},
                           {"asset_symbol": "BTC", "balance": "0"}]}  # fmt: skip

    async def get_margined_positions(self):
        return {"result": [{"product_symbol": "BTCUSD", "product_id": 84, "size": 3, "entry_price": "46000",
                            "unrealized_pnl": "2.7"}, {"product_symbol": "ETHUSD", "size": 0}]}  # fmt: skip

    async def get_open_orders(self):
        return {"result": [{"id": 7, "product_symbol": "BTCUSD", "size": 1, "side": "buy", "state": "open"}]}

    async def get_fills(self):
        return {"result": []}


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


async def test_reads_the_account_and_caches_it():
    rest, clock = FakeRest(), Clock()
    state = StateCache()
    state.set_mark("BTCUSD", Decimal("46900"))
    account = TestnetAccount(rest, state, every=10.0, clock=clock)
    view = await account.read(85.0)
    assert view["available"] and view["balance_usd"] == 1000.5 and view["available_usd"] == 900.0
    assert [w["asset"] for w in view["wallets"]] == ["USD"]  # empty wallets are left out
    assert view["positions"] == [{"symbol": "BTCUSD", "size": 3, "entry": 46000.0, "mark": 46900.0, "upl_usd": 2.7}]
    assert view["open_orders"][0]["id"] == 7 and view["unrealized_usd"] == 2.7
    clock.now = 5.0
    await account.read(85.0)
    assert rest.calls == 1  # served from the cache
    clock.now = 11.0
    await account.read(85.0)
    assert rest.calls == 2


async def test_a_failed_read_is_shown_not_raised():
    rest = FakeRest()
    rest.fail = True
    view = await TestnetAccount(rest, StateCache(), clock=Clock()).read(85.0)
    assert view == {"venue": "delta-testnet", "available": False, "error": "TimeoutError", "error_code": None}


async def test_a_refused_read_names_delta_s_own_code():
    from kavach.delta.errors import DeltaIPNotWhitelisted

    class Refused(FakeRest):
        async def get_wallet_balances(self):
            raise DeltaIPNotWhitelisted(
                "GET /v2/wallet/balances failed: HTTP 401", code="ip_not_whitelisted_for_api_key"
            )

    view = await TestnetAccount(Refused(), StateCache(), clock=Clock(), name="delta-india").read(85.0)
    assert view["available"] is False and view["error_code"] == "ip_not_whitelisted_for_api_key"


class FillsRest(FakeRest):
    async def get_fills(self):
        fill = {"product_symbol": "BTCUSD", "side": "buy", "size": 2, "price": "46900", "commission": "0.05",
                "order_id": 9, "created_at": "1797250000"}  # fmt: skip
        return {"result": [fill]}


async def test_the_live_account_is_read_only_and_shows_fills():
    view = await TestnetAccount(FillsRest(), StateCache(), clock=Clock(), name="delta-india").read(85.0)
    assert view["venue"] == "delta-india" and view["read_only"] is True
    assert view["fills"][0] == {"ts": 1797250000.0, "symbol": "BTCUSD", "side": "buy", "size": 2.0, "price": 46900.0,
                                "fee_usd": 0.05, "order_id": 9}  # fmt: skip
