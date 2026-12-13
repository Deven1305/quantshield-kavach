"""Features from order logs, and the fitter: the learned card matches the deck; quiet keys get a template."""

import numpy as np
import pytest

from kavach.delta.models import CALL, PERPETUAL, PUT
from kavach.lanes.features import compute_features
from kavach.lanes.fitter import FitParams, fit_lane
from kavach.lanes.records import OrderRecord
from kavach.sims.data.shadow_week import fleet_shadow_week, riya_shadow_week


def record(ts, size=100, side="sell", kind=PERPETUAL, before=0, after=0, event="place", order_type="limit_order"):
    return OrderRecord(
        ts=ts,
        key="k",
        event=event,
        symbol="BTCUSD",
        kind=kind,
        underlying="BTC",
        side=side,
        size=size,
        order_type=order_type,
        leverage_x100=300,
        reduce_only=False,
        delta_before_milli=before,
        delta_after_milli=after,
    )


def test_pace_is_a_rolling_sixty_second_count_of_orders_placed():
    features = compute_features([record(t) for t in (0, 10, 20, 70, 71)] + [record(30, event="cancel")])
    assert features.pace_1m.tolist() == [1, 2, 3, 2, 3]
    assert features.cancel_ratio == pytest.approx(1 / 5)


def test_holding_time_and_perp_hedges():
    features = compute_features(
        [record(0, side="buy", before=0, after=100), record(3600, side="sell", before=100, after=0)]
    )
    assert features.holding_seconds.tolist() == [3600.0]
    assert features.perps_only_reduced_delta is False  # the opening buy grew the delta


def test_riya_learned_card_matches_the_deck():
    fitted = fit_lane(compute_features(riya_shadow_week()), day_loss_cap_inr=15_000, archetype="options_seller")
    lane = fitted.lane
    assert fitted.source == "learned"
    assert lane.allowed_underlyings == ("BTC",)
    assert set(lane.allowed_kinds) == {CALL, PUT, PERPETUAL}
    assert lane.perp_hedge_only is True  # perps only to hedge
    assert lane.max_size == 200  # 2 lots of 100 contracts per leg
    assert lane.max_net_delta_milli == 300  # 0.30 BTC
    assert lane.max_pace_1m == 20  # 20 orders a minute
    assert lane.day_loss_cap_inr == 15_000  # set by the owner
    assert lane.active_hours_ist == ()  # trades around the clock
    assert fitted.evidence["median_days_to_expiry"] < 8  # weekly options


def test_bounds_contain_the_expected_share_of_history_and_apply_the_margin():
    features = compute_features(riya_shadow_week())
    lane = fit_lane(features, day_loss_cap_inr=15_000).lane
    assert np.mean(features.pace_1m <= lane.max_pace_1m) >= 0.99
    assert np.mean(features.abs_net_delta_milli <= lane.max_net_delta_milli) >= 0.99
    tight = fit_lane(features, day_loss_cap_inr=15_000, params=FitParams(margin=1.0)).lane
    assert tight.max_pace_1m < lane.max_pace_1m
    assert tight.max_net_delta_milli < lane.max_net_delta_milli


def test_quiet_keys_start_from_their_archetype_template():
    quiet = fleet_shadow_week()["quiet-3"]
    fitted = fit_lane(compute_features(quiet), day_loss_cap_inr=5_000, archetype="agent_default")
    assert fitted.source == "template"
    assert fitted.lane.max_size == 10
    assert fitted.lane.day_loss_cap_inr == 5_000


def test_the_day_loss_cap_is_never_learned():
    with pytest.raises(ValueError):
        fit_lane(compute_features(riya_shadow_week()), day_loss_cap_inr=0)
