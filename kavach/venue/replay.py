"""An exchange simulator for the crash replay: one Delta account, answering Delta's REST shapes on a replayed market.

- Market and IOC orders fill at the current path price, worse by a share of the minute's range (perpetuals) or of the
  option mark (options); GTC limit orders rest and fill when the price crosses them; post-only orders that would cross
  are refused; reduce_only orders never open or grow a position.
- Margin: perpetuals need notional / leverage to open and 0.5% of notional to stay; short options need mark + 10% (to
  open) or mark + 5% (to stay) of the underlying. When equity falls under the maintenance margin the account is
  liquidated at once: every position closes at a worse price with a 1% fee, and later orders are refused.
- A timeout window makes the venue answer 504 to orders it nevertheless filled: the retry bug's trigger.
Fees and margin rates are parameters; the defaults are round numbers, not Delta's fee schedule.
"""

from __future__ import annotations

import itertools
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from kavach.delta.models import CALL, PERPETUAL, PUT, Product, cancel_all_covers
from kavach.venue.base import VenueReply
from kavach.venue.dryrun import product_json
from kavach.venue.replay_market import ReplayMarket


def _ok(result: Any) -> VenueReply:
    return VenueReply(200, {"success": True, "result": result})


def _error(status: int, code: str) -> VenueReply:
    return VenueReply(status, {"success": False, "error": {"code": code}})


@dataclass(frozen=True)
class Fill:
    ts: float
    order_id: int
    symbol: str
    side: str
    size: int
    price: float
    fee: float
    liquidation: bool = False


@dataclass
class _Position:
    size: int = 0
    entry: float = 0.0


@dataclass
class ReplayConfig:
    capital_usd: float = 5_000.0
    taker_fee: float = 0.0005
    maker_fee: float = 0.0002
    perp_slippage: float = 0.1  # share of the minute's range
    option_slippage: float = 0.03  # share of the option mark
    leverage: float = 10.0
    perp_maintenance: float = 0.005
    option_initial: float = 0.10
    option_maintenance: float = 0.05
    liquidation_fee: float = 0.01
    timeouts: Sequence[tuple[float, float]] = field(default_factory=tuple)


class ReplayVenue:
    name = "replay"

    def __init__(
        self,
        market: ReplayMarket,
        *,
        clock: Callable[[], float],
        config: ReplayConfig | None = None,
        on_fill: Callable[[Fill], None] | None = None,
        defer_fills: bool = False,
    ) -> None:
        self.market = market
        self.config = config or ReplayConfig()
        self._clock = clock
        self.on_fill = on_fill
        # A server books fills by the order's owner, which the gate records only after the venue answers: deliver
        # immediate fills on the next advance instead of inside the order call.
        self._defer = defer_fills
        self._pending: list[Fill] = []
        self._products = list(market.products.values())
        self._by_symbol = dict(market.products)
        self._by_id = {p.id: p for p in self._products}
        self._ids = itertools.count(1)
        self.positions: dict[str, _Position] = {}
        self.realized = 0.0
        self.fees = 0.0
        self.open_orders: dict[int, dict[str, Any]] = {}
        self.fills: list[Fill] = []
        self.orders_received = 0
        self.rejected: dict[str, int] = {}
        self.liquidated_at: float | None = None
        self.leverage: dict[str, float] = {}

    # ------------------------------------------------------------------ accounting

    def _value(self, product: Product, t: float) -> tuple[float, float]:
        """(mark, BTC delta per contract) for a product at time t."""
        mark = self.market.mark(product.symbol, t) or 0.0
        delta = self.market.delta(product.symbol, t) or 0.0
        return mark, float(product.contract_value) * delta

    def equity(self, t: float | None = None) -> float:
        t = self._clock() if t is None else t
        unrealized = 0.0
        for symbol, pos in self.positions.items():
            product = self._by_symbol[symbol]
            mark, _ = self._value(product, t)
            unrealized += pos.size * float(product.contract_value) * (mark - pos.entry)
        return self.config.capital_usd + self.realized - self.fees + unrealized

    def net_delta_btc(self, t: float | None = None) -> float:
        t = self._clock() if t is None else t
        return sum(pos.size * self._value(self._by_symbol[s], t)[1] for s, pos in self.positions.items())

    def _margin(self, positions: Mapping[str, _Position], t: float, *, initial: bool) -> float:
        cfg = self.config
        spot = self.market.price(t)
        total = 0.0
        for symbol, pos in positions.items():
            if pos.size == 0:
                continue
            product = self._by_symbol[symbol]
            units = abs(pos.size) * float(product.contract_value)
            mark, _ = self._value(product, t)
            if product.contract_type == PERPETUAL:
                rate = 1.0 / self.leverage.get(symbol, cfg.leverage) if initial else cfg.perp_maintenance
                total += units * mark * rate
            elif pos.size < 0:  # short option
                total += units * (mark + (cfg.option_initial if initial else cfg.option_maintenance) * spot)
        return total

    @property
    def liquidated(self) -> bool:
        return self.liquidated_at is not None

    def summary(self, t: float | None = None) -> dict[str, Any]:
        t = self._clock() if t is None else t
        return {
            "equity_usd": round(self.equity(t), 2),
            "pnl_usd": round(self.equity(t) - self.config.capital_usd, 2),
            "net_delta_btc": round(self.net_delta_btc(t), 4),
            "positions": {s: p.size for s, p in self.positions.items() if p.size},
            "liquidated_at": self.liquidated_at,
            "orders_received": self.orders_received,
            "fills": len(self.fills),
            "rejected": dict(self.rejected),
        }

    # ------------------------------------------------------------------ execution

    def _book(self, product: Product, side: str, size: int, price: float, fee_rate: float, t: float, order_id: int,
              *, liquidation: bool = False) -> Fill:  # fmt: skip
        signed = size if side == "buy" else -size
        pos = self.positions.setdefault(product.symbol, _Position())
        cv = float(product.contract_value)
        if pos.size and (pos.size > 0) != (signed > 0):
            closed = min(abs(signed), abs(pos.size))
            direction = 1 if pos.size > 0 else -1
            self.realized += closed * cv * (price - pos.entry) * direction
        new = pos.size + signed
        if new == 0:
            pos.size, pos.entry = 0, 0.0
        elif pos.size == 0 or (pos.size > 0) != (new > 0):
            pos.size, pos.entry = new, price
        elif abs(new) > abs(pos.size):
            pos.entry = (pos.entry * abs(pos.size) + price * size) / abs(new)
            pos.size = new
        else:
            pos.size = new
        fee = size * cv * price * fee_rate
        self.fees += fee
        fill = Fill(t, order_id, product.symbol, side, size, price, fee, liquidation)
        self.fills.append(fill)
        if self.on_fill is not None:
            if self._defer:
                self._pending.append(fill)
            else:
                self.on_fill(fill)
        return fill

    def now(self) -> float:
        return self._clock()

    def deliver_fills(self) -> None:
        pending, self._pending = self._pending, []
        for fill in pending:
            if self.on_fill is not None:
                self.on_fill(fill)

    def _taker_price(self, product: Product, side: str, t: float) -> float:
        sign = 1 if side == "buy" else -1
        mark = self.market.mark(product.symbol, t) or 0.0
        if product.contract_type == PERPETUAL:
            return mark + sign * self.config.perp_slippage * self.market.minute_range(t)
        return max(float(product.tick_size), mark * (1 + sign * self.config.option_slippage))

    def _reject(self, code: str, status: int = 400) -> VenueReply:
        self.rejected[code] = self.rejected.get(code, 0) + 1
        return _error(status, code)

    def _in_timeout(self, t: float) -> bool:
        return any(start <= t < end for start, end in self.config.timeouts)

    def _place(self, body: Mapping[str, Any], t: float) -> VenueReply:
        self.orders_received += 1
        if self.liquidated:
            return self._reject("account_liquidated")
        product = self._by_symbol.get(str(body.get("product_symbol"))) or self._by_id.get(
            int(body.get("product_id") or -1)
        )
        if product is None or product.contract_type not in (PERPETUAL, CALL, PUT):
            return self._reject("invalid_product")
        side, size = str(body.get("side")), int(body.get("size") or 0)
        if side not in ("buy", "sell") or size <= 0:
            return self._reject("invalid_order")
        current = self.positions.get(product.symbol, _Position()).size
        if body.get("reduce_only"):
            closing = current < 0 if side == "buy" else current > 0
            if not closing:
                return self._reject("reduce_only_would_open")
            size = min(size, abs(current))
        order_type = body.get("order_type", "limit_order")
        price = self._taker_price(product, side, t)
        limit = float(body["limit_price"]) if body.get("limit_price") is not None else None
        marketable = order_type == "market_order" or (
            limit is not None and (price <= limit if side == "buy" else price >= limit)
        )
        if body.get("post_only") and marketable:
            return self._reject("post_only_would_cross")
        order_id = next(self._ids)
        order = {
            "id": order_id,
            "product_id": product.id,
            "product_symbol": product.symbol,
            "size": size,
            "side": side,
            "order_type": order_type,
            "limit_price": body.get("limit_price"),
            "reduce_only": bool(body.get("reduce_only")),
            "client_order_id": body.get("client_order_id"),
        }
        if marketable:
            if not body.get("reduce_only") and not self._margin_ok(product, side, size, price, t):
                return self._reject("insufficient_margin")
            fill = self._book(product, side, size, price, self.config.taker_fee, t, order_id)
            order |= {"state": "closed", "unfilled_size": 0, "average_fill_price": str(round(fill.price, 4))}
        elif body.get("time_in_force") == "ioc":
            order |= {"state": "cancelled", "unfilled_size": size}
        else:
            order |= {"state": "open", "unfilled_size": size}
            self.open_orders[order_id] = order
        if self._in_timeout(t):
            return _error(504, "upstream_timeout")  # it filled, but the answer never came back
        return _ok(order)

    def _margin_ok(self, product: Product, side: str, size: int, price: float, t: float) -> bool:
        after = {s: _Position(p.size, p.entry) for s, p in self.positions.items()}
        pos = after.setdefault(product.symbol, _Position())
        signed = size if side == "buy" else -size
        if abs(pos.size + signed) <= abs(pos.size):
            return True  # it only shrinks the position
        pos.size += signed
        return self.equity(t) >= self._margin(after, t, initial=True)

    def advance(self, t: float) -> list[Fill]:
        """Fill resting limit orders the price crossed, then liquidate if equity is under the maintenance margin."""
        self.deliver_fills()
        fills = []
        for order_id, order in list(self.open_orders.items()):
            if self.liquidated:
                break
            product = self._by_symbol[order["product_symbol"]]
            mark = self.market.mark(product.symbol, t)
            if mark is None:  # no price for it yet (a live feed that has not sent this symbol): it keeps resting
                continue
            limit = float(order["limit_price"])
            if (order["side"] == "buy" and mark <= limit) or (order["side"] == "sell" and mark >= limit):
                del self.open_orders[order_id]
                fills.append(
                    self._book(product, order["side"], order["size"], limit, self.config.maker_fee, t, order_id)
                )
        if not self.liquidated and any(p.size for p in self.positions.values()):
            if self.equity(t) < self._margin(self.positions, t, initial=False):
                fills.extend(self._liquidate(t))
        return fills

    def _liquidate(self, t: float) -> list[Fill]:
        self.liquidated_at = t
        self.open_orders.clear()
        fills = []
        for symbol, pos in list(self.positions.items()):
            if pos.size:
                product = self._by_symbol[symbol]
                side = "sell" if pos.size > 0 else "buy"
                price = self._taker_price(product, side, t)
                fee_rate = self.config.taker_fee + self.config.liquidation_fee
                fills.append(self._book(product, side, abs(pos.size), price, fee_rate, t, 0, liquidation=True))
        return fills

    # ------------------------------------------------------------------ Delta's routes

    async def load_products(self) -> list[Product]:
        return list(self._products)

    async def aclose(self) -> None:
        return None

    def _ticker(self, symbol: str, t: float) -> dict[str, Any]:
        product = self._by_symbol[symbol]
        mark, _ = self._value(product, t)
        out: dict[str, Any] = {
            "symbol": symbol,
            "mark_price": str(round(mark, 4)),
            "modelled": product.contract_type != PERPETUAL,
        }
        if product.contract_type in (CALL, PUT):
            out["greeks"] = {"delta": str(round(self.market.delta(symbol, t) or 0.0, 6))}
            out["quotes"] = {"mark_iv": str(round(self.market.iv(t), 4))}
        return out

    def _cancel_all(self, data: Mapping[str, Any]) -> VenueReply:
        """As Delta: only the kinds whose flag is true go; with no flag set nothing does, though the reply is 200."""
        types = {s.strip() for s in str(data.get("contract_types") or "").split(",") if s.strip()}
        for order_id, order in list(self.open_orders.items()):
            product = self._by_symbol[order["product_symbol"]]
            if data.get("product_id") is not None and int(data["product_id"]) != product.id:
                continue
            if types and product.contract_type not in types:
                continue
            if not cancel_all_covers(order, dict(data)):
                continue
            del self.open_orders[order_id]
        return VenueReply(200, {"success": True})

    async def forward(
        self, method: str, path: str, *, query: Mapping[str, Any] | None = None, body: Any = None
    ) -> VenueReply:
        t = self._clock()
        verb = method.upper()
        data: Mapping[str, Any] = body if isinstance(body, Mapping) else {}
        params: Mapping[str, Any] = query or {}
        if verb == "POST" and path == "/v2/orders":
            return self._place(data, t)
        if verb == "DELETE" and path == "/v2/orders":
            order = self.open_orders.pop(int(data.get("id") or -1), None)
            return _ok(order | {"state": "cancelled"}) if order else self._reject("order_not_open")
        if verb == "DELETE" and path == "/v2/orders/all":
            return self._cancel_all(data)
        if verb == "GET" and path == "/v2/orders":
            return _ok(list(self.open_orders.values()))
        if verb == "GET" and path == "/v2/positions":
            product = self._by_id.get(int(params.get("product_id") or -1))
            pos = self.positions.get(product.symbol, _Position()) if product else _Position()
            return _ok({"size": pos.size, "entry_price": str(pos.entry) if pos.size else None})
        if verb == "GET" and path == "/v2/positions/margined":
            rows = [
                {"product_symbol": s, "product_id": self._by_symbol[s].id, "size": p.size, "entry_price": str(p.entry)}
                for s, p in self.positions.items()
                if p.size
            ]
            return _ok(rows)
        if verb == "GET" and path == "/v2/products":
            return _ok([product_json(p) for p in self._products])
        if verb == "GET" and path.startswith("/v2/tickers"):
            parts = path.split("/")
            if len(parts) == 4:
                return _ok(self._ticker(parts[3], t)) if parts[3] in self._by_symbol else _error(404, "not_found")
            return _ok([self._ticker(p.symbol, t) for p in self._products])
        if verb == "POST" and path.startswith("/v2/products/") and path.endswith("/orders/leverage"):
            product = self._by_id.get(int(path.split("/")[3]))
            if product is None:
                return _error(404, "not_found")
            self.leverage[product.symbol] = float(data.get("leverage") or self.config.leverage)
            return _ok({"leverage": data.get("leverage"), "product_id": product.id})
        if verb == "POST" and path == "/v2/positions/close_all":
            for symbol, pos in list(self.positions.items()):
                if pos.size:
                    product = self._by_symbol[symbol]
                    side = "sell" if pos.size > 0 else "buy"
                    self._book(
                        product, side, abs(pos.size), self._taker_price(product, side, t), self.config.taker_fee, t, 0
                    )
            return _ok({"skipped_products": []})
        return _error(404, "not_found")


def principal_fills(principal: str, state_apply: Callable[..., Any]) -> Callable[[Fill], None]:
    """An ``on_fill`` that books every fill in KAVACH's state for one principal (the replay has one key per venue)."""
    from decimal import Decimal

    def apply(fill: Fill) -> None:
        state_apply(
            principal, fill.symbol, fill.side, fill.size, Decimal(str(fill.price)), fee_usd=Decimal(str(fill.fee))
        )

    return apply
