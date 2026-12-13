"""Append-only decision log in DuckDB.

The gate never waits for the disk: ``record`` only appends to an in-memory buffer, and a background task writes the
buffer in batches from a worker thread, so a slow disk cannot slow down a decision. Every number the dashboard shows
about decisions comes from this table.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import duckdb

COLUMNS: tuple[tuple[str, str], ...] = (
    ("ts", "DOUBLE"),
    ("principal", "VARCHAR"),
    ("action", "VARCHAR"),
    ("symbol", "VARCHAR"),
    ("side", "VARCHAR"),
    ("size", "BIGINT"),
    ("leverage_x100", "BIGINT"),
    ("decision", "VARCHAR"),
    ("reasons", "VARCHAR"),
    ("lane_version", "BIGINT"),
    ("lane_mode", "VARCHAR"),
    ("cedar_us", "BIGINT"),
    ("kavach_overhead_us", "BIGINT"),
    ("upstream_ms", "DOUBLE"),
    ("delta_order_id", "VARCHAR"),
    ("client_order_id", "VARCHAR"),
    ("fail_safe", "BOOLEAN"),
    ("venue", "VARCHAR"),
)
NAMES = tuple(name for name, _ in COLUMNS)


class DecisionLog:
    def __init__(self, path: str | Path = ":memory:", *, flush_interval: float = 0.5) -> None:
        target = str(path)
        if target != ":memory:":
            Path(target).parent.mkdir(parents=True, exist_ok=True)
        self._conn = duckdb.connect(target)
        columns = ", ".join(f"{name} {kind}" for name, kind in COLUMNS)
        self._conn.execute(f"CREATE TABLE IF NOT EXISTS decisions ({columns})")
        # Identifiers come from the COLUMNS constant above, never from input; values are bound parameters.
        self._insert = f"INSERT INTO decisions ({', '.join(NAMES)}) VALUES ({', '.join('?' for _ in NAMES)})"  # noqa: S608
        self._flush_interval = flush_interval
        self._buffer: list[tuple[Any, ...]] = []
        self._buffer_lock = threading.Lock()  # record() runs on the event loop, flush() on a worker thread
        self._lock = threading.Lock()

    def record(self, row: Mapping[str, Any]) -> None:
        values = []
        for name in NAMES:
            value = row.get(name)
            values.append(",".join(value) if name == "reasons" and isinstance(value, list | tuple) else value)
        with self._buffer_lock:
            self._buffer.append(tuple(values))

    def flush(self) -> int:
        with self._buffer_lock:
            rows, self._buffer = self._buffer, []
        if not rows:
            return 0
        with self._lock:
            self._conn.executemany(self._insert, rows)
        return len(rows)

    async def run(self) -> None:
        """Background writer: flush the buffer every ``flush_interval`` seconds from a worker thread."""
        while True:
            await asyncio.sleep(self._flush_interval)
            await asyncio.to_thread(self.flush)

    def query(self, sql: str, params: Sequence[Any] = ()) -> list[tuple[Any, ...]]:
        with self._lock:
            return self._conn.execute(sql, list(params)).fetchall()

    def close(self) -> None:
        self.flush()
        with self._lock:
            self._conn.close()
