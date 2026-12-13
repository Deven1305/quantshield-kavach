"""The herd radar: similarity maths, same-archetype matching, and warnings that never go above L1."""

from decimal import Decimal

import numpy as np
import pytest

from kavach.actions.engine import ActionEngine
from kavach.actions.flatten import Flattener
from kavach.actions.runner import LadderRunner
from kavach.actions.throttle import ThrottleBook
from kavach.gateway.approvals import ApprovalBook
from kavach.gateway.bus import EventBus
from kavach.gateway.decision import DecisionEngine
from kavach.gateway.decision_log import DecisionLog
from kavach.gateway.entities import EntityStore, PrincipalRecord
from kavach.gateway.metrics import GatewayMetrics
from kavach.gateway.service import GatewayService
from kavach.herd.patterns import HerdRadar, cosine_scores, herd_hook
from kavach.lanes.templates import TEMPLATES
from kavach.sims.catalog import default_catalog
from kavach.state.cache import StateCache
from kavach.venue.dryrun import DryRunVenue
from kavach.watch.ladder import L1, L3, L4, NORMAL, Ladder, Transition

T0 = 1_760_120_000.0


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> float:
        return self.now


def test_cosine_scores():
    target = np.array([1.0, 0.0])
    scores = cosine_scores(target, np.array([[2.0, 0.0], [0.0, 1.0], [-1.0, 0.0], [0.0, 0.0]]))
    assert scores.tolist() == pytest.approx([1.0, 0.0, -1.0, 0.0])


def key(name, archetype):
    return PrincipalRecord(id=name, lane=TEMPLATES[archetype], archetype=archetype)


@pytest.fixture
def world():
    clock = Clock()
    products = {p.symbol: p for p in default_catalog()}
    records = [
        key("tripper", "options_seller"),
        key("twin", "options_seller"),
        key("opposite", "options_seller"),
        key("grid", "perp_grid"),
    ]
    store = EntityStore(records, list(products.values()))
    state = StateCache(clock=clock, product_lookup=products.get)
    state.set_mark("BTCUSD", Decimal("100000"))
    # tripper and twin are long the perpetual, opposite is short, grid is long but of another archetype
    for name, size in (("tripper", 50), ("twin", 30), ("opposite", -40), ("grid", 50)):
        state.set_position(name, "BTCUSD", size, Decimal("100000"))
    radar = HerdRadar(state, store.principal, every=10, window=6, clock=clock)
    for i in range(30):  # the price falls: the longs lose together
        clock.now = T0 + 10 * i
        state.set_mark("BTCUSD", Decimal(str(100000 - 300 * i)))
        radar.observe()
    return clock, store, state, radar


def test_only_same_archetype_look_alikes_are_warned(world):
    _, _, _, radar = world
    warning = radar.on_trip("tripper")
    assert warning.archetype == "options_seller" and warning.checked == 2  # grid is another archetype
    assert [k for k, _ in warning.warned] == ["twin"]  # opposite moves the other way
    assert warning.as_dict()["count"] == 1
    assert radar.observe(T0 + 290) is False  # sampled at most every 10 s


async def test_the_runner_warns_with_l1_only_and_never_lowers_a_mode(world):
    clock, store, state, radar = world
    gateway = GatewayService(
        store=store, engine=DecisionEngine(), state=state, venue=DryRunVenue(default_catalog()),
        bus=EventBus(clock=clock), decision_log=DecisionLog(), metrics=GatewayMetrics(), approvals=ApprovalBook(),
        tokens={}, clock=clock,
    )  # fmt: skip
    engine = ActionEngine(gateway, throttles=ThrottleBook(clock=clock), flattener=Flattener(gateway), clock=clock)
    ladder = Ladder(store.principal, clock=clock)
    published = []
    runner = LadderRunner(
        ladder, engine, gateway, clock=clock, on_trip=herd_hook(radar, lambda t, d: published.append(d))
    )
    runner._apply(Transition("tripper", clock(), NORMAL, L3, "test"))
    assert ladder.mode("twin") == L1 and store.principal("twin").lane_mode == L1
    assert published[0]["tripped"] == "tripper" and published[0]["count"] == 1
    ladder.force("twin", L4, clock())  # already higher: a new trip must not lower it
    runner._apply(Transition("tripper", clock(), L3, L4, "test"))
    assert ladder.mode("twin") == L4
    await engine.idle()
