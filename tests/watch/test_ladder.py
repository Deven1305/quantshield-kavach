"""The ladder's transitions on fake events: escalation, hysteresis, sticky levels, the L4 opt-in and the owner."""

import pytest

from kavach.gateway import reasons as R
from kavach.sims.principals import AGENT_ID, DEMO_PRINCIPALS, RIYA_ID
from kavach.watch.ladder import FROZEN, L1, L2, L3, L4, NORMAL, Ladder, LadderConfig

PRINCIPALS = {p.id: p for p in DEMO_PRINCIPALS}
T0 = 1_760_129_000.0


def ladder(**kwargs) -> Ladder:
    underlyings = {"BTCUSD": "BTC", "PEPEUSD": "PEPE", "ETHUSD": "ETH"}
    return Ladder(PRINCIPALS.get, underlying_of=underlyings.get, config=LadderConfig(**kwargs))


def watch(key=RIYA_ID, ts=T0, p=0.5, alpha=0.001, alarm=None, stress=None, delta=0.0):
    return {
        "key": key,
        "ts": ts,
        "p_value": p,
        "threshold": alpha,
        "alarm": (p is not None and p < alpha) if alarm is None else alarm,
        "top_feature": "pace_1m",
        "features": {"pace_1m": {"value": 90.0, "p90": 12.0}, "net_delta_btc": {"value": delta}},
        "stress": stress,
    }


def deny(*reasons, key=RIYA_ID, ts=T0, symbol="BTCUSD"):
    return {"principal": key, "ts": ts, "decision": "deny", "reasons": list(reasons), "symbol": symbol, "size": 400}


def test_an_alarm_nudges_and_a_quiet_cool_down_steps_back():
    lad = ladder(cooldown_seconds=300)
    t = lad.on_watch(watch(p=0.0002))
    assert (t.from_mode, t.to_mode) == (NORMAL, L1)
    assert t.numbers["top_feature"] == "pace_1m" and t.numbers["value"] == 90.0  # the numbers behind the alert
    assert lad.on_watch(watch(ts=T0 + 200, p=0.0001)) is None  # still L1, cool-down restarted
    assert lad.on_tick(T0 + 450) == []  # only 250 s quiet
    back = lad.on_tick(T0 + 501)
    assert [(b.to_mode, b.cause) for b in back] == [(NORMAL, "cool-down: no trigger")]


def test_persistent_strong_alarms_throttle():
    lad = ladder()
    modes = [lad.on_watch(watch(ts=T0 + i, p=0.0)) for i in range(3)]
    assert [m.to_mode if m else None for m in modes] == [L1, None, L2]  # p < alpha/10 on 3 of the last 10 ticks


def test_pace_denial_throttles_and_hard_limits_restrict():
    lad = ladder()
    assert lad.on_decision(deny(R.PACE_ABOVE_LANE)).to_mode == L2
    l3 = lad.on_decision(deny(R.SIZE_ABOVE_LANE, R.PACE_ABOVE_LANE, ts=T0 + 1))
    assert l3.to_mode == L3 and l3.cause == "hard-limit denial: SIZE_ABOVE_LANE"
    assert lad.on_watch(watch(ts=T0 + 2, p=0.0)) is None  # a lower trigger never lowers the mode
    assert lad.on_tick(T0 + 10_000) == []  # L3 is sticky
    assert lad.resume(RIYA_ID, T0 + 10_001).to_mode == NORMAL
    assert lad.on_decision({"principal": RIYA_ID, "decision": "allow", "reasons": []}) is None


def test_day_loss_flattens_only_with_the_opt_in():
    lad = ladder(breach_seconds=5)
    assert lad.on_risk(RIYA_ID, T0, -15_000) is None  # the breach must last
    assert lad.on_risk(RIYA_ID, T0 + 3, -14_999) is None  # recovered: the clock restarts
    assert lad.on_risk(RIYA_ID, T0 + 4, -15_500) is None
    flatten = lad.on_risk(RIYA_ID, T0 + 9, -16_000)
    assert flatten.to_mode == L4 and flatten.numbers == {
        "day_pnl_inr": -16_000,
        "cap_inr": 15_000,
        "breach_seconds": 5.0,
    }
    assert PRINCIPALS[AGENT_ID].l4_enabled is False
    lad.on_risk(AGENT_ID, T0, -6_000)
    assert lad.on_risk(AGENT_ID, T0 + 6, -6_000).to_mode == L3  # no opt-in: restrict, never flatten


def test_a_leaked_key_freezes_and_freezing_is_not_undone_by_l3():
    lad = ladder()
    frozen = lad.on_decision(deny(R.SYMBOL_NOT_IN_LANE, symbol="PEPEUSD"))
    assert frozen.to_mode == FROZEN and "PEPE" in frozen.cause
    assert lad.on_decision(deny(R.SIZE_ABOVE_LANE, ts=T0 + 1)) is None  # stays frozen
    lad.on_risk(RIYA_ID, T0, -20_000)
    assert lad.on_risk(RIYA_ID, T0 + 6, -20_000).to_mode == L4  # but a day-loss breach still flattens


def test_an_unseen_underlying_with_a_position_is_a_hard_limit_not_a_leak():
    lad = Ladder(PRINCIPALS.get, underlying_of={"ETHUSD": "ETH"}.get, has_position_in=lambda key, u: u == "ETH")
    assert lad.on_decision(deny(R.SYMBOL_NOT_IN_LANE, symbol="ETHUSD")).to_mode == L3


def test_stress_with_delta_near_the_cap_restricts():
    lad = ladder()
    calm = watch(stress={"stressed": True, "flags": ["VOL_SPIKE"]}, delta=0.10)
    assert lad.on_watch(calm) is None  # 100 of a 300 milli-BTC cap
    near = lad.on_watch(watch(ts=T0 + 1, stress={"stressed": True, "flags": ["VOL_SPIKE"]}, delta=-0.25))
    assert near.to_mode == L3 and near.numbers["net_delta_milli"] == 250


def test_force_and_modes():
    lad = ladder()
    assert lad.force(RIYA_ID, FROZEN).to_mode == FROZEN
    assert lad.force(RIYA_ID, FROZEN) is None
    assert lad.modes()[RIYA_ID]["mode"] == FROZEN
    with pytest.raises(ValueError):
        lad.force(RIYA_ID, "PANIC")
    assert lad.resume(AGENT_ID) is None  # nothing to resume
