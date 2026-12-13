"""Lane life cycle: bootstrap, learn, approve with TOTP, edit; the gate enforces the approved lane at once."""

import pyotp
import pytest

from kavach.gateway import reasons as R
from kavach.gateway.approvals import ApprovalBook
from kavach.gateway.bus import EventBus
from kavach.gateway.decision import DecisionEngine
from kavach.gateway.decision_log import DecisionLog
from kavach.gateway.entities import EntityStore
from kavach.gateway.metrics import GatewayMetrics
from kavach.gateway.service import GatewayService
from kavach.lanes.service import (
    LaneConflict,
    LaneError,
    LaneNotFound,
    LaneService,
    OwnerCodeInvalid,
    bootstrap_lanes,
)
from kavach.lanes.store import LaneStore
from kavach.sims.catalog import BTCUSD, default_catalog
from kavach.sims.data.shadow_week import riya_shadow_week
from kavach.sims.principals import AGENT_ID, DEMO_PRINCIPALS, RIYA_ID
from kavach.state.cache import StateCache
from kavach.venue.dryrun import DryRunVenue

SECRET = pyotp.random_base32()
PUT = "P-BTC-112000-171025"


def code() -> str:
    return pyotp.TOTP(SECRET).now()


def wrong_code() -> str:
    return "000000" if code() != "000000" else "111111"


@pytest.fixture
def lanes():
    store = LaneStore()
    records = bootstrap_lanes(store, DEMO_PRINCIPALS)
    gateway = GatewayService(
        store=EntityStore(records, default_catalog()),
        engine=DecisionEngine(),
        state=StateCache(clock=lambda: 1_760_130_000.0),
        venue=DryRunVenue(default_catalog()),
        bus=EventBus(),
        decision_log=DecisionLog(),
        metrics=GatewayMetrics(),
        approvals=ApprovalBook(),
        tokens={},
        totp_secret=SECRET,
    )
    return LaneService(store, gateway, sources={RIYA_ID: riya_shadow_week})


def gate(lanes):
    return lanes.gateway


def test_bootstrap_approves_each_seed_lane_once():
    store = LaneStore()
    first = bootstrap_lanes(store, DEMO_PRINCIPALS)
    again = bootstrap_lanes(store, DEMO_PRINCIPALS)
    assert [r.lane_version for r in first] == [1] * len(DEMO_PRINCIPALS) == [r.lane_version for r in again]
    assert store.approved(RIYA_ID).approved_by == "seed"


def test_learned_draft_does_not_change_the_gate_until_approved(lanes):
    draft = lanes.learn(RIYA_ID)
    assert (draft.version, draft.status, draft.source) == (2, "draft", "learned")
    assert gate(lanes).store.principal(RIYA_ID).lane_version == 1
    assert lanes.ensure_learned_draft(RIYA_ID) is None  # only one learned draft is created automatically


async def test_approving_with_a_wrong_code_changes_nothing(lanes):
    draft = lanes.learn(RIYA_ID)
    with pytest.raises(LaneError, match="TOTP"):
        lanes.approve(RIYA_ID, draft.version, code=wrong_code())
    assert lanes.store.approved(RIYA_ID).version == 1
    assert gate(lanes).store.principal(RIYA_ID).lane_version == 1


async def test_approved_lane_is_enforced_immediately(lanes):
    hedge_leverage = await gate(lanes).set_leverage(RIYA_ID, BTCUSD.id, {"leverage": "7"})
    assert hedge_leverage.decision.allow  # the seed lane allows 10x
    draft = lanes.learn(RIYA_ID)
    record = lanes.approve(RIYA_ID, draft.version, code=code())
    assert (record.lane_version, record.lane.max_leverage_x100) == (2, 625)
    denied = await gate(lanes).set_leverage(RIYA_ID, BTCUSD.id, {"leverage": "7"})
    assert denied.payload["error"]["reasons"] == [R.LEVERAGE_ABOVE_LANE]
    assert denied.payload["error"]["lane_version"] == 2
    assert gate(lanes).bus.recent("approval")[-1].data["kind"] == "lane"


async def test_owner_edits_are_drafts_until_approved(lanes):
    edit = lanes.edit(RIYA_ID, {"max_size": 100})
    assert (edit.source, edit.lane.max_size) == ("edit", 100)
    order = {"product_symbol": PUT, "size": 200, "side": "sell", "order_type": "limit_order"}
    assert (await gate(lanes).place_order(RIYA_ID, order)).decision.allow
    lanes.approve(RIYA_ID, edit.version, code=code())
    blocked = await gate(lanes).place_order(RIYA_ID, order)
    assert blocked.payload["error"]["reasons"] == [R.SIZE_ABOVE_LANE]
    assert lanes.card(RIYA_ID)["status"] == "approved"


def test_invalid_edits_are_refused(lanes):
    with pytest.raises(LaneError):
        lanes.edit(RIYA_ID, {"max_size": -1})
    with pytest.raises(LaneError):
        lanes.edit(RIYA_ID, {"teleport": True})
    with pytest.raises(LaneError):
        lanes.edit("nobody", {"max_size": 1})


def test_a_key_without_history_learns_its_template(lanes):
    draft = lanes.learn(AGENT_ID)
    assert draft.source == "template"
    assert draft.lane.max_size == 10


def test_overview_flags_pending_drafts(lanes):
    lanes.learn(RIYA_ID)
    rows = {row["key"]: row for row in lanes.overview()}
    assert rows[RIYA_ID] == {"key": RIYA_ID, "approved_version": 1, "latest_version": 2, "pending": True}
    assert rows[AGENT_ID]["pending"] is False


def test_refusals_are_typed(lanes):
    draft = lanes.learn(RIYA_ID)
    with pytest.raises(OwnerCodeInvalid):
        lanes.approve(RIYA_ID, draft.version, code=wrong_code())
    with pytest.raises(LaneNotFound):
        lanes.approve(RIYA_ID, 99, code=code())
    lanes.approve(RIYA_ID, draft.version, code=code())
    with pytest.raises(LaneConflict, match="superseded"):
        lanes.approve(RIYA_ID, 1, code=code())  # the seed lane was replaced; rolling back means a new edit
    assert gate(lanes).store.principal(RIYA_ID).lane_version == draft.version


def test_edit_errors_name_the_field(lanes):
    with pytest.raises(LaneError, match="max_size"):
        lanes.edit(RIYA_ID, {"max_size": -1})
