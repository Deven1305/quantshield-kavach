"""Market data for the risk maths: marks, Delta's option greeks and implied vol, and Black-76 as the fallback.

Option delta comes from Delta's ticker greeks when present. Without them it is computed with Black-76 from the mark IV;
that is an approximation and is labelled so wherever it is shown. All exposures are expressed in BTC so a portfolio of
BTC options, BTC perps and alt perps can be compared with one net-delta limit.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from math import erf, log, sqrt

from kavach.delta.models import CALL, FUTURES, PERPETUAL, PUT, Product

SECONDS_PER_YEAR = 365.25 * 24 * 3600
DEFAULT_IV = Decimal("0.6")  # used only when Delta sends neither greeks nor IV; labelled approximate


def norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + erf(x / sqrt(2.0)))


def _d1_d2(forward: float, strike: float, years: float, vol: float) -> tuple[float, float]:
    d1 = (log(forward / strike) + 0.5 * vol * vol * years) / (vol * sqrt(years))
    return d1, d1 - vol * sqrt(years)


def black76_delta(*, forward: float, strike: float, years: float, vol: float, is_call: bool) -> float:
    """Undiscounted Black-76 delta per unit of underlying; intrinsic delta at or after expiry."""
    if forward <= 0 or strike <= 0:
        raise ValueError("forward and strike must be positive")
    if years <= 0 or vol <= 0:
        if is_call:
            return 1.0 if forward > strike else 0.0
        return -1.0 if forward < strike else 0.0
    d1, _ = _d1_d2(forward, strike, years, vol)
    return norm_cdf(d1) if is_call else norm_cdf(d1) - 1.0


def black76_price(*, forward: float, strike: float, years: float, vol: float, is_call: bool) -> float:
    """Undiscounted Black-76 premium per unit of underlying (used to model option marks in the replay)."""
    if forward <= 0 or strike <= 0:
        raise ValueError("forward and strike must be positive")
    if years <= 0 or vol <= 0:
        return max(forward - strike, 0.0) if is_call else max(strike - forward, 0.0)
    d1, d2 = _d1_d2(forward, strike, years, vol)
    if is_call:
        return forward * norm_cdf(d1) - strike * norm_cdf(d2)
    return strike * norm_cdf(-d2) - forward * norm_cdf(-d1)


def years_to_expiry(settlement_time: str | None, now: float) -> float | None:
    if not settlement_time:
        return None
    try:
        expiry = datetime.fromisoformat(settlement_time.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None
    return max(0.0, (expiry - now) / SECONDS_PER_YEAR)


@dataclass(frozen=True)
class MarketView:
    """A frozen copy of the market at one instant, read by one decision."""

    now: float
    marks: Mapping[str, Decimal] = field(default_factory=dict)
    option_deltas: Mapping[str, Decimal] = field(default_factory=dict)
    mark_ivs: Mapping[str, Decimal] = field(default_factory=dict)

    def mark(self, symbol: str) -> Decimal | None:
        return self.marks.get(symbol)

    def underlying_price(self, underlying: str) -> Decimal | None:
        return self.marks.get(f"{underlying}USD")

    def option_delta(self, product: Product) -> tuple[Decimal | None, bool]:
        """(delta per unit of underlying, approximate?) for an option; Delta's greeks first, then Black-76."""
        if product.symbol in self.option_deltas:
            return self.option_deltas[product.symbol], False
        forward = self.underlying_price(product.underlying)
        years = years_to_expiry(product.settlement_time, self.now)
        if forward is None or product.strike_price is None or years is None:
            return None, True
        vol = self.mark_ivs.get(product.symbol) or DEFAULT_IV
        delta = black76_delta(
            forward=float(forward),
            strike=float(product.strike_price),
            years=years,
            vol=float(vol),
            is_call=product.contract_type == CALL,
        )
        return Decimal(str(round(delta, 8))), True

    def unit_delta_btc(self, product: Product) -> Decimal | None:
        """BTC-equivalent delta of one contract, or None when it cannot be computed (missing prices)."""
        if product.contract_type in (PERPETUAL, FUTURES):
            units = product.contract_value
        elif product.contract_type in (CALL, PUT):
            delta, _ = self.option_delta(product)
            if delta is None:
                return None
            units = product.contract_value * delta
        else:
            return None
        if product.underlying == "BTC":
            return units
        price, btc = self.underlying_price(product.underlying), self.underlying_price("BTC")
        if price is None or btc is None or btc == 0:
            return None
        return units * price / btc
