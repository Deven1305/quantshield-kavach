"""Compiled lanes validate against the real policies; the store versions lanes; the card shows the deck's numbers."""

import pytest

from kavach.gateway.entities import Lane
from kavach.lanes.card import lane_card
from kavach.lanes.compiler import LaneCompileError, compile_lane, validate_record
from kavach.lanes.features import compute_features
from kavach.lanes.fitter import fit_lane
from kavach.lanes.store import LaneStore, lane_diff
from kavach.sims.data.shadow_week import riya_shadow_week
from kavach.sims.principals import RIYA


@pytest.fixture(scope="module")
def learned():
    return fit_lane(compute_features(riya_shadow_week()), day_loss_cap_inr=15_000, archetype="options_seller")


def test_a_learned_lane_compiles_into_an_approved_entity(learned):
    record = compile_lane(RIYA, learned.lane, version=2)
    assert (record.lane_version, record.approved, record.lane) == (2, True, learned.lane)


def test_a_lane_that_makes_policies_error_is_refused():
    broken = RIYA.model_copy(update={"lane_mode": "NORMAL"})
    object.__setattr__(broken, "lane_mode", "NOT_A_MODE")  # bypass validation to simulate a corrupted record
    with pytest.raises((LaneCompileError, ValueError)):
        validate_record(broken)


def test_store_versions_drafts_and_supersedes_the_old_approval(learned):
    clock = [100.0]
    store = LaneStore(clock=lambda: clock[0])
    seed = store.save_draft("riya", RIYA.lane, source="seed")
    store.approve("riya", seed.version, approved_by="seed")
    clock[0] = 200.0
    draft = store.save_draft("riya", learned.lane, source="learned", evidence=learned.evidence)
    assert (draft.version, draft.status) == (2, "draft")
    assert store.approved("riya").version == 1  # drafts never take effect on their own
    store.approve("riya", 2, approved_by="owner")
    assert [v.status for v in store.history("riya")] == ["superseded", "approved"]
    assert store.approved("riya").approved_by == "owner"
    with pytest.raises(ValueError):
        store.approve("riya", 1, approved_by="owner")
    assert store.keys() == ["riya"]


def test_diff_lists_only_changed_fields():
    narrower = RIYA.lane.model_copy(update={"max_size": 100, "max_pace_1m": 10})
    assert lane_diff(RIYA.lane, narrower) == {"max_size": (200, 100), "max_pace_1m": (20, 10)}


def test_card_reads_like_the_deck_and_shows_changes(learned):
    store = LaneStore()
    store.approve("riya", store.save_draft("riya", RIYA.lane, source="seed").version, approved_by="seed")
    draft = store.save_draft("riya", learned.lane, source="learned", evidence=learned.evidence)
    card = lane_card(draft, approved=store.approved("riya"))
    values = {item["label"]: item["value"] for item in card["items"]}
    assert values["Underlyings"] == "BTC"
    assert values["Products"] == "weekly options; perpetuals only to hedge"
    assert values["Size"] == "at most 2 lots (200 contracts) per order"
    assert values["Net delta"] == "at most 0.30 BTC"
    assert values["Pace"] == "at most 20 orders a minute"
    assert values["Day-loss cap"] == "Rs 15,000 (set by the owner)"
    assert values["Active hours (IST)"] == "any hour"
    assert card["changes"]["max_leverage_x100"] == {"from": 1000, "to": 625}


def test_card_formats_limited_hours():
    lane = Lane(
        allowed_underlyings=("BTC",),
        allowed_kinds=("perpetual_futures",),
        max_size=50,
        max_leverage_x100=300,
        max_pace_1m=5,
        max_net_delta_milli=100,
        day_loss_cap_inr=1000,
        active_hours_ist=(9, 10, 11, 20, 21),
    )
    store = LaneStore()
    card = lane_card(store.save_draft("k", lane, source="template"))
    values = {item["label"]: item["value"] for item in card["items"]}
    assert values["Active hours (IST)"] == "09:00-12:00, 20:00-22:00"
    assert values["Size"] == "at most 50 contracts per order"


class _FailOnApprove:
    """A connection that fails on the second approval update, as a full disk would."""

    def __init__(self, conn):
        self._conn = conn

    def execute(self, sql, *args):
        if "SET status = 'approved'" in sql:
            raise RuntimeError("disk full")
        return self._conn.execute(sql, *args)

    def __getattr__(self, name):
        return getattr(self._conn, name)


def test_a_failed_approval_keeps_the_previous_lane():
    store = LaneStore()
    seed = store.save_draft(RIYA.id, RIYA.lane, source="seed")
    store.approve(RIYA.id, seed.version, approved_by="seed")
    edit = store.save_draft(RIYA.id, RIYA.lane.model_copy(update={"max_size": 100}), source="edit")
    real, store._conn = store._conn, _FailOnApprove(store._conn)
    with pytest.raises(RuntimeError, match="disk full"):
        store.approve(RIYA.id, edit.version, approved_by="owner")
    store._conn = real
    assert store.approved(RIYA.id).version == seed.version  # rolled back: never left without an approved lane
    assert store.get(RIYA.id, edit.version).status == "draft"
