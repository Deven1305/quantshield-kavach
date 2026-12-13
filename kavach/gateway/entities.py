"""Entity store for the gate: principals (with their lanes) and products, swapped atomically.

The gate reads one immutable snapshot per decision, so a lane change from the ladder or an owner approval never leaves
a decision half-old, half-new. Each snapshot carries a pre-built cedarpy ``Entities`` handle, so nothing is parsed on
the hot path.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from types import MappingProxyType
from typing import Any, Literal

import cedarpy
from pydantic import BaseModel, ConfigDict, Field, field_validator

from kavach.delta.models import Product
from kavach.gateway.reasons import LANE_MODES

# Account-wide actions (CancelAll without a product, CloseAllPositions) are checked against this resource.
ACCOUNT_RESOURCE = "*"
ACCOUNT_PRODUCT = Product(
    id=0,
    symbol=ACCOUNT_RESOURCE,
    contract_type="account",
    contract_value=Decimal(1),
    tick_size=Decimal(1),
    underlying=ACCOUNT_RESOURCE,
)


class Lane(BaseModel):
    """A principal's normal behaviour, in Cedar units (integers only)."""

    model_config = ConfigDict(frozen=True)

    allowed_underlyings: tuple[str, ...]
    allowed_kinds: tuple[str, ...]
    perp_hedge_only: bool = False
    allowed_order_types: tuple[str, ...] = ("limit_order", "market_order")
    max_size: int = Field(ge=0)
    max_leverage_x100: int = Field(ge=0)
    max_pace_1m: int = Field(ge=0)
    max_net_delta_milli: int = Field(ge=0)
    day_loss_cap_inr: int = Field(ge=0)
    active_hours_ist: tuple[int, ...] = ()  # empty means any hour; Python turns this into in_lane_hours

    @field_validator("allowed_underlyings", "allowed_kinds", "allowed_order_types", "active_hours_ist", mode="after")
    @classmethod
    def _as_sorted_set(cls, value: tuple[Any, ...]) -> tuple[Any, ...]:
        """These are sets: store them sorted and de-duplicated so equal lanes always compare (and diff) as equal."""
        return tuple(sorted(set(value)))

    def cedar_record(self) -> dict[str, Any]:
        return {
            "allowed_underlyings": list(self.allowed_underlyings),
            "allowed_kinds": list(self.allowed_kinds),
            "perp_hedge_only": self.perp_hedge_only,
            "allowed_order_types": list(self.allowed_order_types),
            "max_size": self.max_size,
            "max_leverage_x100": self.max_leverage_x100,
            "max_pace_1m": self.max_pace_1m,
            "max_net_delta_milli": self.max_net_delta_milli,
            "day_loss_cap_inr": self.day_loss_cap_inr,
        }


class PrincipalRecord(BaseModel):
    """An API key or a Marketplace strategy, with the lane the gate enforces for it."""

    model_config = ConfigDict(frozen=True)

    id: str
    kind: Literal["ApiKey", "Strategy"] = "ApiKey"
    approved: bool = True
    lane: Lane
    lane_mode: str = "NORMAL"
    lane_version: int = 1
    l4_enabled: bool = False
    archetype: str = "generic"
    label: str = ""

    def cedar_uid(self) -> str:
        return f'Kavach::{self.kind}::"{self.id}"'

    def cedar_entity(self) -> dict[str, Any]:
        if self.lane_mode not in LANE_MODES:
            raise ValueError(f"unknown lane mode {self.lane_mode}")
        attrs: dict[str, Any] = {
            "approved": self.approved,
            "lane": self.lane.cedar_record(),
            "lane_mode": self.lane_mode,
            "lane_version": self.lane_version,
        }
        if self.kind == "ApiKey":
            attrs["l4_enabled"] = self.l4_enabled
        return {"uid": {"type": f"Kavach::{self.kind}", "id": self.id}, "attrs": attrs, "parents": []}


def product_entity(product: Product) -> dict[str, Any]:
    return {
        "uid": {"type": "Kavach::Product", "id": product.symbol},
        "attrs": {"symbol": product.symbol, "kind": product.contract_type, "underlying": product.underlying},
        "parents": [],
    }


@dataclass(frozen=True)
class StoreSnapshot:
    """What one decision sees: never mutated after it is built."""

    version: int
    principals: Mapping[str, PrincipalRecord]
    products: Mapping[str, Product]
    products_by_id: Mapping[int, Product]
    entities: cedarpy.Entities


class EntityStore:
    """Holds the current snapshot; writers build a new one and swap it in one assignment."""

    def __init__(self, principals: Iterable[PrincipalRecord] = (), products: Iterable[Product] = ()) -> None:
        self._write_lock = threading.Lock()
        self._snapshot = self._build(0, {p.id: p for p in principals}, {p.symbol: p for p in products})

    @staticmethod
    def _build(version: int, principals: dict[str, PrincipalRecord], products: dict[str, Product]) -> StoreSnapshot:
        products = {k: v for k, v in products.items() if k != ACCOUNT_RESOURCE}
        records = [p.cedar_entity() for p in principals.values()]
        records += [product_entity(p) for p in products.values()]
        records.append(product_entity(ACCOUNT_PRODUCT))
        return StoreSnapshot(
            version=version,
            principals=MappingProxyType(dict(principals)),
            products=MappingProxyType({**products, ACCOUNT_RESOURCE: ACCOUNT_PRODUCT}),
            products_by_id=MappingProxyType({p.id: p for p in products.values()}),
            entities=cedarpy.Entities.from_json_str(json.dumps(records)),
        )

    def snapshot(self) -> StoreSnapshot:
        return self._snapshot

    def principal(self, principal_id: str) -> PrincipalRecord | None:
        return self._snapshot.principals.get(principal_id)

    def product(self, symbol: str) -> Product | None:
        return self._snapshot.products.get(symbol)

    def product_by_id(self, product_id: int) -> Product | None:
        return self._snapshot.products_by_id.get(product_id)

    def upsert_principal(self, record: PrincipalRecord) -> PrincipalRecord:
        with self._write_lock:
            current = self._snapshot
            principals = {**current.principals, record.id: record}
            self._snapshot = self._build(current.version + 1, principals, dict(current.products))
        return record

    def update_principal(self, principal_id: str, **changes: Any) -> PrincipalRecord:
        """Copy a principal with ``changes`` (for example ``lane_mode="L3_RISK_REDUCING"``) and swap it in."""
        with self._write_lock:
            current = self._snapshot
            existing = current.principals.get(principal_id)
            if existing is None:
                raise KeyError(principal_id)
            updated = existing.model_copy(update=changes)
            updated.cedar_entity()  # validate before publishing
            principals = {**current.principals, principal_id: updated}
            self._snapshot = self._build(current.version + 1, principals, dict(current.products))
        return updated

    def set_products(self, products: Iterable[Product]) -> None:
        with self._write_lock:
            current = self._snapshot
            self._snapshot = self._build(current.version + 1, dict(current.principals), {p.symbol: p for p in products})
