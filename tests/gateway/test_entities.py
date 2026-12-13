"""The entity store swaps whole snapshots, so a decision never sees half an update."""

import pytest

from kavach.gateway.entities import ACCOUNT_RESOURCE, EntityStore
from kavach.sims.catalog import BTCUSD, default_catalog
from kavach.sims.principals import DEMO_PRINCIPALS, RIYA_ID


@pytest.fixture
def store():
    return EntityStore(DEMO_PRINCIPALS, default_catalog())


def test_lookup_by_symbol_and_id(store):
    assert store.product("BTCUSD") == BTCUSD
    assert store.product_by_id(BTCUSD.id) == BTCUSD
    assert store.product(ACCOUNT_RESOURCE) is not None  # the account-wide resource for cancel-all and close-all
    assert store.principal(RIYA_ID).lane.max_size == 200


def test_update_swaps_a_new_snapshot_and_leaves_the_old_one_intact(store):
    before = store.snapshot()
    updated = store.update_principal(RIYA_ID, lane_mode="L3_RISK_REDUCING")
    after = store.snapshot()
    assert updated.lane_mode == "L3_RISK_REDUCING"
    assert before.principals[RIYA_ID].lane_mode == "NORMAL"
    assert after.principals[RIYA_ID].lane_mode == "L3_RISK_REDUCING"
    assert after.version == before.version + 1
    assert after.entities is not before.entities


def test_an_invalid_lane_mode_is_rejected_before_it_is_published(store):
    with pytest.raises(ValueError):
        store.update_principal(RIYA_ID, lane_mode="PANIC")
    assert store.principal(RIYA_ID).lane_mode == "NORMAL"


def test_unknown_principal_update_raises(store):
    with pytest.raises(KeyError):
        store.update_principal("nobody", lane_mode="L1_NUDGE")


def test_set_products_replaces_the_catalog(store):
    store.set_products([BTCUSD])
    assert store.product("ETHUSD") is None
    assert store.product("BTCUSD") == BTCUSD
