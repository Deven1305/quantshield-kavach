"""The order-log record that lane learning reads: one row per order event of one key.

The shadow-week generator writes these, the feature extractor reads them, and on a live system the decision log and
fills would produce the same rows. ``delta_before_milli`` and ``delta_after_milli`` are the key's net delta in milli-BTC
around the event, which is what lets the fitter tell a hedge (perp that shrinks the delta) from new exposure.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class OrderRecord:
    ts: float  # Unix seconds
    key: str
    event: str  # "place" or "cancel"
    symbol: str
    kind: str  # perpetual_futures, call_options, put_options
    underlying: str
    side: str
    size: int  # contracts
    order_type: str
    leverage_x100: int
    reduce_only: bool
    delta_before_milli: int
    delta_after_milli: int
    days_to_expiry: float | None = None
