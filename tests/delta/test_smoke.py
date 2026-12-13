"""The smoke order is tiny and cannot fill; the live run is a testnet test you start on purpose."""

from decimal import Decimal

import pytest

from kavach.config import Settings
from kavach.delta.models import Product
from kavach.tools import delta_smoke

BTCUSD = Product(
    id=27,
    symbol="BTCUSD",
    contract_type="perpetual_futures",
    contract_value=Decimal("0.001"),
    tick_size=Decimal("0.5"),
    underlying="BTC",
)


def test_smoke_order_is_one_post_only_contract_far_below_mark():
    order = delta_smoke.smoke_order(BTCUSD, Decimal("90000"), "kv-smoke-1")
    assert order["size"] == 1
    assert order["post_only"] is True
    assert order["side"] == "buy"
    assert Decimal(order["limit_price"]) <= Decimal("63000")
    assert len(order["client_order_id"]) <= 32


def test_smoke_order_refuses_a_missing_mark():
    with pytest.raises(ValueError):
        delta_smoke.smoke_order(BTCUSD, Decimal("0"), "kv-smoke-1")


@pytest.mark.testnet
def test_live_smoke_run_on_testnet():
    settings = Settings()
    if settings.delta_api_key is None or settings.delta_api_secret is None:
        pytest.skip("needs a testnet Trading key in .env and a whitelisted Indian IP")
    assert delta_smoke.main() == 0
