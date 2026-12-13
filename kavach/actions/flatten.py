"""L4 flatten: cancel the key's open orders, then close each position with reduce_only IOC limit orders priced inside
a band around the mark, in slices, re-pricing every slice from the latest mark.

Every order goes through the gate as the key's own order: it is checked (a reduce_only close is risk-reducing, so it
passes every lane limit and L4 itself), logged as a decision, and updates the state like any other order. The band
caps slippage (default 1.5% from mark for perpetuals, 10% for options, whose books are wider); slices (default 4,
300 ms apart) keep one order from sweeping a thin book. Options close first and the perpetual hedge only once they are
gone: closing a hedge while the options it hedges stay open would leave the key naked. It stops when the key is flat
or after a few rounds, and reports the orders and any residual.
"""

from __future__ import annotations

import asyncio
import itertools
import math
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from kavach.delta.models import FUTURES, PERPETUAL, round_to_tick
from kavach.gateway.service import GatewayService


@dataclass(frozen=True)
class FlattenConfig:
    band: float = 0.015
    option_band: float = 0.10
    slices: int = 4
    pause_seconds: float = 0.3
    rounds: int = 3


@dataclass
class FlattenReport:
    key: str
    started: float
    orders: list[dict[str, Any]] = field(default_factory=list)
    residual: dict[str, int] = field(default_factory=dict)
    cancel_status: int | None = None
    finished: float | None = None

    @property
    def flat(self) -> bool:
        return not self.residual

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "started": self.started,
            "finished": self.finished,
            "flat": self.flat,
            "cancel_status": self.cancel_status,
            "orders": self.orders,
            "residual": self.residual,
        }


class Flattener:
    def __init__(
        self,
        gateway: GatewayService,
        *,
        config: FlattenConfig | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._gateway = gateway
        self.config = config or FlattenConfig()
        self._sleep = sleep
        self._clock = clock
        self._ids = itertools.count(1)

    def _positions(self, key: str) -> dict[str, int]:
        return {s: p.size for s, p in self._gateway.state.snapshot(key).positions.items() if p.size != 0}

    def _price(self, symbol: str, side: str) -> str | None:
        mark = self._gateway.state.market_view().mark(symbol)
        product = self._gateway.store.product(symbol)
        if mark is None or product is None:
            return None
        is_perp = product.contract_type in (PERPETUAL, FUTURES)
        band = Decimal(str(self.config.band if is_perp else self.config.option_band))
        target = mark * (1 - band) if side == "sell" else mark * (1 + band)
        return round_to_tick(product, target, side)

    async def _cancel_open_orders(self, key: str, report: FlattenReport) -> None:
        principal = self._gateway.store.principal(key)
        kinds = ",".join(principal.lane.allowed_kinds) if principal is not None else ""
        body = {"cancel_limit_orders": True, "cancel_stop_orders": True, "cancel_reduce_only_orders": True}
        if kinds:
            body["contract_types"] = kinds
        result = await self._gateway.cancel_all(key, body)
        report.cancel_status = result.status_code

    def _is_perp(self, symbol: str) -> bool:
        product = self._gateway.store.product(symbol)
        return product is not None and product.contract_type in (PERPETUAL, FUTURES)

    async def _close(self, key: str, symbol: str, size: int, report: FlattenReport) -> None:
        slice_size = math.ceil(abs(size) / self.config.slices)
        for _ in range(self.config.slices):
            current = self._positions(key).get(symbol, 0)
            if current == 0:
                return
            side = "sell" if current > 0 else "buy"
            price = self._price(symbol, side)
            if price is None:
                report.orders.append({"symbol": symbol, "skipped": "no mark price"})
                return
            body = {
                "product_symbol": symbol,
                "size": min(slice_size, abs(current)),
                "side": side,
                "order_type": "limit_order",
                "limit_price": price,
                "time_in_force": "ioc",
                "reduce_only": True,
                "client_order_id": f"kv-flat-{int(self._clock())}-{next(self._ids)}"[:32],
            }
            result = await self._gateway.place_order(key, body)
            decision = result.decision
            report.orders.append(
                {
                    "symbol": symbol,
                    "side": side,
                    "size": body["size"],
                    "limit_price": price,
                    "status": result.status_code,
                    "allowed": bool(decision and decision.allow),
                    "reasons": list(decision.reasons) if decision else [],
                }
            )
            await self._sleep(self.config.pause_seconds)

    async def run(self, key: str) -> FlattenReport:
        report = FlattenReport(key, self._clock())
        await self._cancel_open_orders(key, report)
        for _ in range(self.config.rounds):
            positions = self._positions(key)
            if not positions:
                break
            options = {s: n for s, n in positions.items() if not self._is_perp(s)}
            # Options first; the perpetual hedge goes only once no option is left to hedge.
            targets = options or positions
            for symbol, size in targets.items():
                await self._close(key, symbol, size, report)
        report.residual = self._positions(key)
        report.finished = self._clock()
        return report
