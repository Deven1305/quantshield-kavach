"""A gateway over the dry-run venue, with a fill hook, for the actions tests."""

from decimal import Decimal

import pyotp
import pytest

from kavach.actions.throttle import ThrottleBook
from kavach.gateway.approvals import ApprovalBook
from kavach.gateway.bus import EventBus
from kavach.gateway.decision import DecisionEngine
from kavach.gateway.decision_log import DecisionLog
from kavach.gateway.entities import EntityStore
from kavach.gateway.metrics import GatewayMetrics
from kavach.gateway.service import GatewayService
from kavach.sims.catalog import default_catalog
from kavach.sims.principals import DEMO_PRINCIPALS, RIYA_ID
from kavach.state.cache import StateCache
from kavach.venue.dryrun import DryRunVenue

SECRET = pyotp.random_base32()
T0 = 1_760_129_000.0


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> float:
        return self.now


class FillingVenue(DryRunVenue):
    """Fills every accepted order at its limit price for the key the test names (the dry run never fills)."""

    def __init__(self, products, state: StateCache, key: str, *, fill: bool = True) -> None:
        super().__init__(products)
        self._state, self._key, self.fill = state, key, fill

    async def forward(self, method, path, *, query=None, body=None):
        reply = await super().forward(method, path, query=query, body=body)
        if self.fill and method.upper() == "POST" and path == "/v2/orders" and reply.ok:
            self._state.apply_fill(
                self._key, body["product_symbol"], body["side"], int(body["size"]), Decimal(body["limit_price"])
            )
        return reply


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def gateway(clock):
    catalog = default_catalog()
    products = {p.symbol: p for p in catalog}
    state = StateCache(clock=clock, product_lookup=products.get)
    throttles = ThrottleBook(clock=clock)
    service = GatewayService(
        store=EntityStore(list(DEMO_PRINCIPALS), catalog),
        engine=DecisionEngine(),
        state=state,
        venue=FillingVenue(catalog, state, RIYA_ID),
        bus=EventBus(clock=clock),
        decision_log=DecisionLog(),
        metrics=GatewayMetrics(),
        approvals=ApprovalBook(),
        tokens={},
        totp_secret=SECRET,
        throttle=throttles.exceeded,
    )
    service.throttles = throttles  # the same book the engine configures
    state.set_mark("BTCUSD", Decimal("100000"))
    return service


async def no_wait(_seconds):
    return None


@pytest.fixture
def flattener(gateway):
    from kavach.actions.flatten import FlattenConfig, Flattener

    return Flattener(gateway, config=FlattenConfig(slices=4, rounds=3), sleep=no_wait)


@pytest.fixture
def engine(gateway, flattener):
    from kavach.actions.engine import ActionEngine
    from kavach.actions.log import ActionLog

    return ActionEngine(gateway, throttles=gateway.throttles, flattener=flattener, action_log=ActionLog())
