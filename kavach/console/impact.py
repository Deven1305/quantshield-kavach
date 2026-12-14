"""The numbers behind "Impact for Delta", all produced by this KAVACH server (rule 4):
- **live**: what the gate checked and refused, and the exposure the refused orders would have opened, at live prices;
- **backtest**: the last replay of the 10 October 2025 crash on Delta's real BTC prices (the same bot with and without
  KAVACH).

The dashboard turns these into Delta's view (losses avoided, traders kept, fees kept) with assumptions the user can
see and change. This module states no assumption of its own.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from kavach.delta.models import CALL, PUT
from kavach.gateway.service import GatewayService
from kavach.venue.live_market import LiveMarket

OPTION_SYMBOL = re.compile(r"^([CP])-([A-Z]+)-(\d+(?:\.\d+)?)-(\d{2})(\d{2})(\d{2})$")
DECISIONS_KEPT = 20_000


def live_numbers(service: GatewayService, inr_per_usd: float) -> dict[str, Any]:
    """Counts from the gate's metrics; the exposure of refused orders from the decision events and the live marks
    (perpetuals and futures at their mark, options at the underlying's price)."""
    metrics = service.metrics.summary()
    outcomes = metrics.get("outcomes", {})
    market = service.state.market_view()
    notional = Decimal(0)
    priced = 0
    for event in service.bus.recent("decision", limit=DECISIONS_KEPT):
        row = event.data
        if row.get("decision") != "deny" or not row.get("size"):
            continue
        product = service.store.product(str(row.get("symbol")))
        if product is None:
            continue
        price = market.underlying_price(product.underlying) if product.is_option else market.mark(product.symbol)
        if price is None:
            continue
        notional += Decimal(int(row["size"])) * product.contract_value * price
        priced += 1
    allowed, denied, held = outcomes.get("allowed", 0), outcomes.get("denied", 0), outcomes.get("held", 0)
    return {
        "checked": allowed + denied + held,
        "allowed": allowed,
        "blocked": denied,
        "held": held,
        "fail_safe": outcomes.get("fail_safe", 0),
        "blocked_by_reason": metrics.get("reasons", {}),
        "blocked_notional_usd": float(round(notional, 2)),
        "blocked_notional_inr": int(notional * Decimal(str(inr_per_usd))),
        "blocked_priced": priced,
    }


def backtest_numbers(runs: dict[str, list[dict[str, Any]]]) -> dict[str, Any] | None:
    """The last crash replay's own result (None until one has run on this server)."""
    events = runs.get("s1_crash") or []
    result = next((e["data"] for e in reversed(events) if e.get("data", {}).get("kind") == "result"), None)
    if result is None or "summary" not in result:
        return None
    s = result["summary"]
    return {
        "loss_without_inr": -s["a_pnl_inr"],
        "loss_with_inr": -s["b_pnl_inr"],
        "loss_avoided_inr": s["b_pnl_inr"] - s["a_pnl_inr"],
        "liquidated_without": s["a_liquidated_at"] is not None,
        "liquidated_with": s["b_liquidated_at"] is not None,
        "orders_refused": s["blocked_orders"],
        "storm": s["storm"],
        "capital_inr": s["capital_inr"],
    }


def option_chain(market: LiveMarket | None, underlying: str) -> dict[str, Any]:
    """The live option chain KAVACH follows, for the check page's contract picker."""
    contracts = []
    for quote in market.quotes() if market is not None else []:
        match = OPTION_SYMBOL.match(quote.symbol)
        if quote.kind not in (CALL, PUT) or match is None or match.group(2) != underlying:
            continue
        day, month, year = match.group(4), match.group(5), match.group(6)
        contracts.append(
            {
                "symbol": quote.symbol,
                "kind": "call" if quote.kind == CALL else "put",
                "strike": float(match.group(3)),
                "expiry": f"20{year}-{month}-{day}",
                "mark": quote.mark,
                "mark_iv": quote.mark_iv,
                "bid": quote.bid,
                "ask": quote.ask,
                "delta": quote.delta,
            }
        )
    contracts.sort(key=lambda c: (c["expiry"], c["strike"], c["kind"]))
    return {"underlying": underlying, "expiries": sorted({c["expiry"] for c in contracts}), "contracts": contracts}
