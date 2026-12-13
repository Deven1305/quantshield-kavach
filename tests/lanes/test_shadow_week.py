"""The synthetic shadow week is deterministic and behaves like the deck's bot."""

from kavach.delta.models import PERPETUAL
from kavach.sims.data.shadow_week import creator_history, fleet_keys, fleet_shadow_week, riya_shadow_week


def test_same_seed_same_log():
    assert riya_shadow_week(seed=7) == riya_shadow_week(seed=7)
    assert riya_shadow_week(seed=7) != riya_shadow_week(seed=8)


def test_riya_week_looks_like_a_strangle_bot():
    places = [r for r in riya_shadow_week() if r.event == "place"]
    assert 1300 <= len(places) <= 1500
    assert {r.underlying for r in places} == {"BTC"}
    assert {r.size for r in places if r.kind != PERPETUAL} <= {100, 200}
    perps = [r for r in places if r.kind == PERPETUAL]
    assert perps and all(abs(r.delta_after_milli) < abs(r.delta_before_milli) for r in perps)


def test_fleet_has_fifty_keys_and_three_quiet_ones():
    keys = list(fleet_keys())
    assert len([k for k, _ in keys if k.startswith("fleet")]) == 50
    logs = fleet_shadow_week()
    assert all(len(logs[k]) < 30 for k, _ in keys if k.startswith("quiet"))


def test_creator_history_is_btc_only_two_to_three_x_and_two_to_eight_hour_holds():
    trades = creator_history()
    assert len(trades) > 100
    assert {t.symbol for t in trades} == {"BTCUSD"}
    assert {t.leverage_x100 for t in trades} <= {200, 250, 300}
    assert all(2 * 3600 <= t.closed - t.opened <= 8 * 3600 for t in trades)
