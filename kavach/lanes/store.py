"""Versioned lanes in DuckDB: every draft, approval and edit is a new row, so a lane's history is auditable.

A key has at most one approved version at a time; approving a newer version marks the previous one superseded. Drafts
never reach the gate until the owner approves them with TOTP.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import duckdb

from kavach.gateway.entities import Lane

_COLUMNS = (
    "key VARCHAR, version BIGINT, status VARCHAR, source VARCHAR, lane_json VARCHAR, evidence_json VARCHAR, "
    "created_at DOUBLE, approved_at DOUBLE, approved_by VARCHAR"
)
_SELECT = (
    "SELECT key, version, status, source, lane_json, evidence_json, created_at, approved_at, approved_by FROM lanes"
)


@dataclass(frozen=True)
class LaneVersion:
    key: str
    version: int
    status: str  # draft | approved | superseded
    source: str  # seed | learned | template | edit
    lane: Lane
    created_at: float
    approved_at: float | None = None
    approved_by: str | None = None
    evidence: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "version": self.version,
            "status": self.status,
            "source": self.source,
            "lane": self.lane.model_dump(mode="json"),
            "created_at": self.created_at,
            "approved_at": self.approved_at,
            "approved_by": self.approved_by,
            "evidence": self.evidence,
        }


def _row(row: tuple[Any, ...]) -> LaneVersion:
    key, version, status, source, lane_json, evidence_json, created_at, approved_at, approved_by = row
    return LaneVersion(
        key=key,
        version=int(version),
        status=status,
        source=source,
        lane=Lane.model_validate(json.loads(lane_json)),
        created_at=created_at,
        approved_at=approved_at,
        approved_by=approved_by,
        evidence=json.loads(evidence_json or "{}"),
    )


def lane_diff(old: Lane, new: Lane) -> dict[str, tuple[Any, Any]]:
    """Field -> (old, new) for every field that changed."""
    before, after = old.model_dump(mode="json"), new.model_dump(mode="json")
    return {name: (before[name], after[name]) for name in after if before[name] != after[name]}


class LaneStore:
    def __init__(self, path: str | Path = ":memory:", *, clock: Callable[[], float] = time.time) -> None:
        target = str(path)
        if target != ":memory:":
            Path(target).parent.mkdir(parents=True, exist_ok=True)
        self._conn = duckdb.connect(target)
        self._conn.execute(f"CREATE TABLE IF NOT EXISTS lanes ({_COLUMNS})")
        self._clock = clock
        self._lock = threading.Lock()

    def _query(self, sql: str, params: list[Any]) -> list[LaneVersion]:
        with self._lock:
            return [_row(r) for r in self._conn.execute(sql, params).fetchall()]

    def history(self, key: str) -> list[LaneVersion]:
        return self._query(f"{_SELECT} WHERE key = ? ORDER BY version", [key])

    def get(self, key: str, version: int) -> LaneVersion | None:
        rows = self._query(f"{_SELECT} WHERE key = ? AND version = ?", [key, version])
        return rows[0] if rows else None

    def latest(self, key: str) -> LaneVersion | None:
        rows = self.history(key)
        return rows[-1] if rows else None

    def approved(self, key: str) -> LaneVersion | None:
        rows = self._query(f"{_SELECT} WHERE key = ? AND status = 'approved'", [key])
        return rows[0] if rows else None

    def keys(self) -> list[str]:
        with self._lock:
            return [r[0] for r in self._conn.execute("SELECT DISTINCT key FROM lanes ORDER BY key").fetchall()]

    def save_draft(self, key: str, lane: Lane, *, source: str, evidence: dict[str, Any] | None = None) -> LaneVersion:
        with self._lock:
            current = self._conn.execute("SELECT max(version) FROM lanes WHERE key = ?", [key]).fetchall()[0][0]
            version = int(current or 0) + 1
            self._conn.execute(
                "INSERT INTO lanes VALUES (?, ?, 'draft', ?, ?, ?, ?, NULL, NULL)",
                [
                    key,
                    version,
                    source,
                    json.dumps(lane.model_dump(mode="json")),
                    json.dumps(evidence or {}),
                    self._clock(),
                ],
            )
        found = self.get(key, version)
        if found is None:  # pragma: no cover - the row was just written
            raise RuntimeError("lane draft was not stored")
        return found

    def approve(self, key: str, version: int, *, approved_by: str) -> LaneVersion:
        """Make ``version`` the approved lane; the previously approved version becomes superseded."""
        target = self.get(key, version)
        if target is None:
            raise KeyError(f"{key} v{version}")
        if target.status == "approved":
            return target
        if target.status == "superseded":
            raise ValueError(f"{key} v{version} was superseded; approve a newer draft instead")
        with self._lock:
            # One transaction: a failure between the two updates must never leave the key with no approved lane.
            self._conn.execute("BEGIN TRANSACTION")
            try:
                self._conn.execute(
                    "UPDATE lanes SET status = 'superseded' WHERE key = ? AND status = 'approved'", [key]
                )
                self._conn.execute(
                    "UPDATE lanes SET status = 'approved', approved_at = ?, approved_by = ? "
                    "WHERE key = ? AND version = ?",
                    [self._clock(), approved_by, key, version],
                )
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            self._conn.execute("COMMIT")
        approved = self.get(key, version)
        if approved is None:  # pragma: no cover
            raise RuntimeError("approved lane vanished")
        return approved

    def close(self) -> None:
        with self._lock:
            self._conn.close()
