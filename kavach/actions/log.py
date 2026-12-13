"""Ladder transitions and actions in DuckDB (tables ``ladder`` and ``actions``, as in the build guide's data model),
each with the numbers that caused it. Transitions are rare, so rows are written as they come."""

from __future__ import annotations

import json
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import duckdb

_LADDER = "ts DOUBLE, key VARCHAR, from_mode VARCHAR, to_mode VARCHAR, cause VARCHAR, numbers VARCHAR"
_ACTIONS = "ts DOUBLE, key VARCHAR, kind VARCHAR, detail VARCHAR, result VARCHAR"
_INSERT_LADDER = "INSERT INTO ladder VALUES (?, ?, ?, ?, ?, ?)"
_INSERT_ACTION = "INSERT INTO actions VALUES (?, ?, ?, ?, ?)"
_RECENT_LADDER = "SELECT ts, key, from_mode, to_mode, cause, numbers FROM ladder ORDER BY ts DESC LIMIT ?"
_RECENT_ACTIONS = "SELECT ts, key, kind, detail, result FROM actions ORDER BY ts DESC LIMIT ?"


class ActionLog:
    def __init__(self, path: str | Path = ":memory:") -> None:
        target = str(path)
        if target != ":memory:":
            Path(target).parent.mkdir(parents=True, exist_ok=True)
        self._conn = duckdb.connect(target)
        self._conn.execute(f"CREATE TABLE IF NOT EXISTS ladder ({_LADDER})")
        self._conn.execute(f"CREATE TABLE IF NOT EXISTS actions ({_ACTIONS})")
        self._lock = threading.Lock()

    def transition(self, row: Mapping[str, Any]) -> None:
        values = (row["ts"], row["key"], row["from_mode"], row["to_mode"], row["cause"], json.dumps(row.get("numbers")))
        with self._lock:
            self._conn.execute(_INSERT_LADDER, values)

    def action(self, row: Mapping[str, Any]) -> None:
        values = (
            row["ts"],
            row["key"],
            row["kind"],
            json.dumps(row.get("detail"), default=str),
            json.dumps(row.get("result"), default=str),
        )
        with self._lock:
            self._conn.execute(_INSERT_ACTION, values)

    def recent(self, limit: int = 50) -> dict[str, list[dict[str, Any]]]:
        with self._lock:
            ladder = self._conn.execute(_RECENT_LADDER, [limit]).fetchall()
            actions = self._conn.execute(_RECENT_ACTIONS, [limit]).fetchall()
        return {
            "ladder": [
                {"ts": t, "key": k, "from_mode": f, "to_mode": m, "cause": c, "numbers": json.loads(n)}
                for t, k, f, m, c, n in ladder
            ],
            "actions": [
                {"ts": t, "key": k, "kind": kind, "detail": json.loads(d), "result": json.loads(r)}
                for t, k, kind, d, r in actions
            ],
        }

    def close(self) -> None:
        with self._lock:
            self._conn.close()
