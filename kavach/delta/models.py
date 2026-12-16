"""Typed views of Delta's products, tickers, orders, positions and fills, plus the sizing helpers.

Delta sends decimals as strings; these models keep them as ``Decimal`` so prices and sizes stay exact. Order size is
always an integer number of contracts. ``contracts_from_btc`` and ``round_to_tick`` are the conversions the rest of the
code should use, so rounding is decided in one place.
"""

from __future__ import annotations

from decimal import ROUND_DOWN, ROUND_HALF_UP, ROUND_UP, Decimal, InvalidOperation
from typing import Any

from pydantic import BaseModel, ConfigDict

# Delta's DELETE /v2/orders/all cancels only the kinds whose flag is true: with none set it answers 200 and cancels
# nothing (checked on testnet, 16 Dec 2026). KAVACH's own callers always say what to cancel.
CANCEL_EVERY_KIND: dict[str, bool] = {
    "cancel_limit_orders": True,
    "cancel_stop_orders": True,
    "cancel_reduce_only_orders": True,
}

PERPETUAL = "perpetual_futures"
FUTURES = "futures"
CALL = "call_options"
PUT = "put_options"
_QUOTES = ("USDT", "USD", "INR")


def _decimal(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def underlying_from_symbol(symbol: str) -> str:
    """BTC for ``BTCUSD``, ``C-BTC-90000-310125`` or ``BTCUSD_28Mar25``; the symbol itself if nothing matches."""
    upper = symbol.upper()
    if upper[:2] in ("C-", "P-"):
        return upper.split("-")[1]
    base = upper.split("_")[0]
    for quote in _QUOTES:
        if base.endswith(quote) and len(base) > len(quote):
            return base[: -len(quote)]
    return base


class Product(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: int
    symbol: str
    contract_type: str
    contract_value: Decimal
    tick_size: Decimal
    underlying: str
    state: str = "live"
    strike_price: Decimal | None = None
    settlement_time: str | None = None

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> Product:
        asset = (data.get("underlying_asset") or {}).get("symbol") or ""
        underlying = asset.upper()
        if not underlying or underlying in _QUOTES:  # some docs examples carry the quote asset here
            underlying = underlying_from_symbol(str(data["symbol"]))
        return cls(
            id=int(data["id"]),
            symbol=str(data["symbol"]),
            contract_type=str(data.get("contract_type") or ""),
            contract_value=_decimal(data.get("contract_value")) or Decimal(1),
            tick_size=_decimal(data.get("tick_size")) or Decimal("0.5"),
            underlying=underlying,
            state=str(data.get("state") or "live"),
            strike_price=_decimal(data.get("strike_price")),
            settlement_time=data.get("settlement_time"),
        )

    @property
    def is_option(self) -> bool:
        return self.contract_type in (CALL, PUT)

    @property
    def is_perpetual(self) -> bool:
        return self.contract_type == PERPETUAL


class Ticker(BaseModel):
    symbol: str
    mark_price: Decimal | None = None
    spot_price: Decimal | None = None
    best_bid: Decimal | None = None
    best_ask: Decimal | None = None
    delta: Decimal | None = None
    mark_iv: Decimal | None = None

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> Ticker:
        quotes = data.get("quotes") or {}
        greeks = data.get("greeks") or {}
        bid_iv, ask_iv = _decimal(quotes.get("bid_iv")), _decimal(quotes.get("ask_iv"))
        mark_iv = _decimal(data.get("mark_iv"))
        if mark_iv is None and bid_iv is not None and ask_iv is not None:
            mark_iv = (bid_iv + ask_iv) / 2  # REST tickers name no mark-IV field; mid IV is the documented fallback
        return cls(
            symbol=str(data.get("symbol", "")),
            mark_price=_decimal(data.get("mark_price")),
            spot_price=_decimal(data.get("spot_price")),
            best_bid=_decimal(quotes.get("best_bid")),
            best_ask=_decimal(quotes.get("best_ask")),
            delta=_decimal(greeks.get("delta")),
            mark_iv=mark_iv,
        )


class Order(BaseModel):
    id: int
    product_symbol: str
    side: str
    size: int
    unfilled_size: int
    order_type: str
    state: str
    limit_price: Decimal | None = None
    reduce_only: bool = False
    client_order_id: str | None = None
    product_id: int | None = None

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> Order:
        return cls(
            id=int(data["id"]),
            product_symbol=str(data.get("product_symbol", "")),
            side=str(data.get("side", "")),
            size=int(data.get("size") or 0),
            unfilled_size=int(data.get("unfilled_size") or 0),
            order_type=str(data.get("order_type", "")),
            state=str(data.get("state", "")),
            limit_price=_decimal(data.get("limit_price")),
            reduce_only=str(data.get("reduce_only")).lower() == "true",
            client_order_id=data.get("client_order_id") or None,
            product_id=int(data["product_id"]) if data.get("product_id") is not None else None,
        )


class Position(BaseModel):
    product_symbol: str
    size: int
    entry_price: Decimal | None = None
    product_id: int | None = None

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> Position:
        return cls(
            product_symbol=str(data.get("product_symbol") or (data.get("product") or {}).get("symbol", "")),
            size=int(data.get("size") or 0),
            entry_price=_decimal(data.get("entry_price")),
            product_id=int(data["product_id"]) if data.get("product_id") is not None else None,
        )


class Fill(BaseModel):
    order_id: str
    product_symbol: str
    side: str
    size: int
    price: Decimal

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> Fill:
        return cls(
            order_id=str(data.get("order_id", "")),
            product_symbol=str(data.get("product_symbol", "")),
            side=str(data.get("side", "")),
            size=int(Decimal(str(data.get("size") or 0))),
            price=_decimal(data.get("price")) or Decimal(0),
        )


def contracts_from_btc(product: Product, btc: Decimal | float | str) -> int:
    """Whole contracts for a BTC amount, rounded down so an order never exceeds the intended exposure."""
    contracts = (Decimal(str(btc)) / product.contract_value).to_integral_value(rounding=ROUND_DOWN)
    return int(contracts)


def round_to_tick(product: Product, price: Decimal | float | str, side: str | None = None) -> str:
    """A limit price on the tick grid, as the string Delta expects.

    Buys round down and sells round up, so rounding never makes an order more aggressive than asked.
    """
    rounding = {"buy": ROUND_DOWN, "sell": ROUND_UP}.get(side or "", ROUND_HALF_UP)
    ticks = (Decimal(str(price)) / product.tick_size).to_integral_value(rounding=rounding)
    return format((ticks * product.tick_size).normalize(), "f")


def cancel_all_covers(order: dict[str, Any], request: dict[str, Any]) -> bool:
    """Whether a cancel-all request reaches this open order, as Delta decides it: each kind of order goes only when its
    flag is true. The simulated venues use this, so a caller that forgets the flags fails in tests, as on Delta."""
    if order.get("reduce_only"):
        return request.get("cancel_reduce_only_orders") is True
    if order.get("stop_order_type"):
        return request.get("cancel_stop_orders") is True
    return request.get("cancel_limit_orders") is True
