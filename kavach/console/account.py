"""The account the console shows: the paper account, or the testnet account read from Delta.

On testnet the balances, positions and open orders come from Delta's signed reads (testnet only, rule 1). They are
cached for ``TESTNET_READ_SECONDS`` so a console left open costs about 1% of the 5-minute weight budget; the gate itself
never waits on these reads (it follows the private socket).
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import Any

from kavach.delta.models import Position
from kavach.delta.rest import DeltaRest
from kavach.state.cache import StateCache
from kavach.venue.base import Venue
from kavach.venue.delta_testnet import DeltaTestnetVenue
from kavach.venue.paper import PaperVenue

TESTNET_READ_SECONDS = 10.0


def _num(value: Any) -> float | None:
    try:
        return None if value is None or value == "" else float(value)
    except (TypeError, ValueError):
        return None


class TestnetAccount:
    """Delta's view of an account, read at most every ``every`` seconds: the testnet account KAVACH trades on, or (with
    ``name="delta-india"`` and a read-only client) the trader's real Delta India account, which it only reads."""

    __test__ = False  # not a pytest class

    def __init__(
        self,
        rest: DeltaRest,
        state: StateCache,
        *,
        every: float = TESTNET_READ_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        name: str = "delta-testnet",
    ) -> None:
        self.name = name
        self._rest = rest
        self._state = state
        self._every = every
        self._clock = clock
        self._cached: dict[str, Any] | None = None
        self._read_at = float("-inf")
        self._lock = asyncio.Lock()

    async def aclose(self) -> None:
        await self._rest.aclose()

    async def read(self, inr_per_usd: float) -> dict[str, Any]:
        async with self._lock:
            if self._cached is None or self._clock() - self._read_at >= self._every:
                self._cached = await self._fetch(inr_per_usd)
                self._read_at = self._clock()
            return self._cached

    async def _fetch(self, inr_per_usd: float) -> dict[str, Any]:
        rest = self._rest
        try:
            balances, positions, orders, fills = await asyncio.gather(
                rest.get_wallet_balances(), rest.get_margined_positions(), rest.get_open_orders(), rest.get_fills()
            )
        except Exception as exc:  # shown on the console; the gate is not affected
            code = getattr(exc, "code", None)  # Delta's own code, such as ip_not_whitelisted_for_api_key
            return {"venue": self.name, "available": False, "error": type(exc).__name__, "error_code": code}
        marks, owner = self._state.market_view(), self._state.owner_of
        rows = []
        for item in rest.result(positions) or []:
            position = Position.from_api(item)
            if not position.size:
                continue
            mark = marks.mark(position.product_symbol)
            rows.append(
                {
                    "symbol": position.product_symbol,
                    "size": position.size,
                    "entry": None if position.entry_price is None else float(position.entry_price),
                    "mark": None if mark is None else float(mark),
                    "upl_usd": _num(item.get("unrealized_pnl")),
                }
            )
        wallets = [
            {
                "asset": (b.get("asset_symbol") or (b.get("asset") or {}).get("symbol") or "?"),
                "balance": _num(b.get("balance")),
                "available": _num(b.get("available_balance")),
            }
            for b in rest.result(balances) or []
            if _num(b.get("balance"))
        ]
        usd = next((w for w in wallets if w["asset"] in ("USD", "USDT")), None)
        recent = [
            {
                "ts": _num(f.get("created_at_ts")) or _num(f.get("created_at")),
                "symbol": f.get("product_symbol") or (f.get("product") or {}).get("symbol"),
                "side": f.get("side"),
                "size": _num(f.get("size")),
                "price": _num(f.get("price")),
                "fee_usd": _num(f.get("commission")),
                "order_id": f.get("order_id"),
            }
            for f in rest.result(fills) or []
        ]
        return {
            "venue": self.name,
            "available": True,
            "read_only": self.name == "delta-india",
            "currency": "USD",
            "inr_per_usd": inr_per_usd,
            "wallets": wallets,
            "balance_usd": usd["balance"] if usd else None,
            "available_usd": usd["available"] if usd else None,
            "unrealized_usd": sum(r["upl_usd"] or 0.0 for r in rows),
            "positions": rows,
            "open_orders": [{**o, "principal": owner(str(o.get("id")))} for o in rest.result(orders) or []],
            "fills": recent,
        }


async def account_view(
    venue: Venue, testnet: TestnetAccount | None, inr_per_usd: float, state: StateCache | None = None
) -> dict[str, Any]:
    """The account for the console; each open order carries the key that sent it, when KAVACH placed it."""
    if isinstance(venue, PaperVenue):
        return {"available": True, **venue.account(inr_per_usd, state.owner_of if state is not None else None)}
    if isinstance(venue, DeltaTestnetVenue) and testnet is not None:
        return await testnet.read(inr_per_usd)
    return {"venue": venue.name, "available": False}
