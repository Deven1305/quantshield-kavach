"""Static product catalog for the offline venues (dry run and replay), shaped like Delta India's products.

On testnet the gateway loads the real catalog from GET /v2/products instead; IDs here are only stable labels.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from decimal import Decimal

from kavach.delta.models import CALL, PERPETUAL, PUT, Product

BTCUSD = Product(
    id=27,
    symbol="BTCUSD",
    contract_type=PERPETUAL,
    contract_value=Decimal("0.001"),
    tick_size=Decimal("0.5"),
    underlying="BTC",
)
ETHUSD = Product(
    id=3136,
    symbol="ETHUSD",
    contract_type=PERPETUAL,
    contract_value=Decimal("0.01"),
    tick_size=Decimal("0.05"),
    underlying="ETH",
)
SOLUSD = Product(
    id=14823,
    symbol="SOLUSD",
    contract_type=PERPETUAL,
    contract_value=Decimal("1"),
    tick_size=Decimal("0.01"),
    underlying="SOL",
)
# A small-cap perpetual: the target of the prompt-injected agent and of the Marketplace creator's 20x jump.
PEPEUSD = Product(
    id=52001,
    symbol="PEPEUSD",
    contract_type=PERPETUAL,
    contract_value=Decimal("100000"),
    tick_size=Decimal("0.0000001"),
    underlying="PEPE",
)
PERPETUALS = (BTCUSD, ETHUSD, SOLUSD, PEPEUSD)

CRASH_EXPIRY = date(2025, 10, 17)  # the weekly BTC expiry after the 10 Oct 2025 crash
DEFAULT_STRIKES = tuple(range(100_000, 142_000, 2_000))


def option_symbol(kind: str, underlying: str, strike: int, expiry: date) -> str:
    """Delta's option symbology: ``C-BTC-90000-310125`` (type, underlying, strike, expiry ddmmyy)."""
    prefix = "C" if kind == CALL else "P"
    return f"{prefix}-{underlying}-{strike}-{expiry:%d%m%y}"


def btc_options(expiry: date = CRASH_EXPIRY, strikes: Iterable[int] = DEFAULT_STRIKES) -> list[Product]:
    products = []
    for index, strike in enumerate(strikes):
        for offset, kind in ((0, CALL), (1, PUT)):
            products.append(
                Product(
                    id=900_000 + index * 2 + offset,
                    symbol=option_symbol(kind, "BTC", strike, expiry),
                    contract_type=kind,
                    contract_value=Decimal("0.001"),
                    tick_size=Decimal("0.1"),
                    underlying="BTC",
                    strike_price=Decimal(strike),
                    settlement_time=f"{expiry.isoformat()}T12:00:00Z",
                )
            )
    return products


def default_catalog() -> list[Product]:
    return [*PERPETUALS, *btc_options()]
