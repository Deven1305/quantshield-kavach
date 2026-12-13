"""Flatten: cancel everything, then banded, sliced reduce_only closes through the gate, with an honest residual."""

from decimal import Decimal

from kavach.sims.principals import RIYA_ID


async def test_flatten_closes_in_banded_slices_through_the_gate(gateway, flattener):
    gateway.state.set_position(RIYA_ID, "BTCUSD", 100, Decimal("100000"))
    report = (await flattener.run(RIYA_ID)).as_dict()
    assert report["flat"] is True and report["cancel_status"] == 200
    orders = report["orders"]
    assert [o["size"] for o in orders] == [25, 25, 25, 25]
    assert {o["limit_price"] for o in orders} == {"98500"}  # 1.5% under a 100,000 mark
    assert all(o["allowed"] and o["side"] == "sell" for o in orders)
    assert gateway.state.snapshot(RIYA_ID).positions == {}
    decisions = [e.data for e in gateway.bus.recent("decision") if e.data["action"] == "PlaceOrder"]
    assert len(decisions) == 4 and all(d["risk_reducing"] for d in decisions)  # logged like any order
    cancel = next(c for c in gateway.venue.calls if c.path == "/v2/orders/all")
    assert cancel.body["cancel_reduce_only_orders"] is True  # flatten clears every open order first


async def test_flatten_reports_the_residual_when_nothing_fills(gateway, flattener):
    gateway.venue.fill = False
    gateway.state.set_position(RIYA_ID, "BTCUSD", -40, Decimal("100000"))
    report = (await flattener.run(RIYA_ID)).as_dict()
    assert report["flat"] is False and report["residual"] == {"BTCUSD": -40}
    assert len(report["orders"]) == 12 and {o["side"] for o in report["orders"]} == {"buy"}  # 3 rounds of 4 slices
    assert {o["limit_price"] for o in report["orders"]} == {"101500"}


async def test_options_close_first_and_the_hedge_goes_last(gateway, flattener):
    put = "P-BTC-112000-171025"
    gateway.state.set_mark(put, Decimal("2000"))
    gateway.state.set_position(RIYA_ID, put, -100, Decimal("1500"))
    gateway.state.set_position(RIYA_ID, "BTCUSD", -30, Decimal("100000"))
    report = (await flattener.run(RIYA_ID)).as_dict()
    symbols = [o["symbol"] for o in report["orders"]]
    assert report["flat"] and symbols.index("BTCUSD") > max(i for i, s in enumerate(symbols) if s == put)
    put_prices = {o["limit_price"] for o in report["orders"] if o["symbol"] == put}
    assert put_prices == {"2200"}  # options get a 10% band: their books are wider


async def test_the_hedge_stays_while_an_option_cannot_close(gateway, flattener):
    put = "P-BTC-112000-171025"
    gateway.venue.fill = False
    gateway.state.set_mark(put, Decimal("2000"))
    gateway.state.set_position(RIYA_ID, put, -100, Decimal("1500"))
    gateway.state.set_position(RIYA_ID, "BTCUSD", -30, Decimal("100000"))
    report = (await flattener.run(RIYA_ID)).as_dict()
    assert {o["symbol"] for o in report["orders"]} == {put}  # never closes the hedge of an open option
    assert report["residual"] == {put: -100, "BTCUSD": -30}
