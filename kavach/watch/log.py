"""Watch events and telemetry in DuckDB, in the same file as the decision log, so a run can be audited later.

Tables follow the data model in the build guide: ``watch_events`` (p-value, alpha, the band of the feature that moved
most, stress) and ``telemetry`` (the raw vector per key per tick). ``record`` only buffers; ``flush`` writes, and the
watcher calls it every couple of seconds off the event loop (a DuckDB insert costs milliseconds, the order path's
whole budget is fifty).
"""

from __future__ import annotations

import json
import threading
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd

from kavach.watch.telemetry import FEATURES

_WATCH_COLUMNS = (
    "ts DOUBLE, key VARCHAR, p_value DOUBLE, alpha DOUBLE, threshold DOUBLE, alarm BOOLEAN, calibrating BOOLEAN, "
    "method VARCHAR, forecaster VARCHAR, score DOUBLE, top_feature VARCHAR, value DOUBLE, band_lo DOUBLE, "
    "band_hi DOUBLE, stress_z DOUBLE, drawdown DOUBLE, spread_ratio DOUBLE, stress_flags VARCHAR, payload VARCHAR"
)
_TELEMETRY_COLUMNS = "ts DOUBLE, key VARCHAR, " + ", ".join(f"{name} DOUBLE" for name in FEATURES)
# Column name -> pandas dtype for the batch frames (nullable types keep a missing value as SQL NULL, not NaN).
_WATCH_DTYPES = {
    "ts": "Float64", "key": "object", "p_value": "Float64", "alpha": "Float64", "threshold": "Float64",
    "alarm": "boolean", "calibrating": "boolean", "method": "object", "forecaster": "object", "score": "Float64",
    "top_feature": "object", "value": "Float64", "band_lo": "Float64", "band_hi": "Float64", "stress_z": "Float64",
    "drawdown": "Float64", "spread_ratio": "Float64", "stress_flags": "object", "payload": "object",
}  # fmt: skip
_TELEMETRY_DTYPES = {"ts": "Float64", "key": "object"} | dict.fromkeys(FEATURES, "Float64")
# A batch insert scans a DataFrame in one pass; executemany costs about half a millisecond per row.
_INSERT_WATCH = "INSERT INTO watch_events SELECT * FROM watch_batch"
_INSERT_TELEMETRY = "INSERT INTO telemetry SELECT * FROM telemetry_batch"
_NEWEST = "SELECT payload FROM watch_events ORDER BY ts DESC LIMIT ?"
_NEWEST_FOR_KEY = "SELECT payload FROM watch_events WHERE key = ? ORDER BY ts DESC LIMIT ?"
_TELEMETRY_COUNT = "SELECT count(*) FROM telemetry"


def _watch_row(e: Mapping[str, Any]) -> tuple:
    stress = e.get("stress") or {}
    top = (e.get("features") or {}).get(e.get("top_feature") or "", {})
    return (
        e["ts"],
        e["key"],
        e.get("p_value"),
        e.get("alpha"),
        e.get("threshold"),
        bool(e.get("alarm")),
        bool(e.get("calibrating")),
        e.get("method"),
        e.get("forecaster"),
        e.get("score"),
        e.get("top_feature"),
        top.get("value"),
        top.get("p10"),
        top.get("p90"),
        stress.get("vol_z"),
        stress.get("drawdown"),
        stress.get("spread_ratio"),
        ",".join(stress.get("flags") or []),
        json.dumps(e, default=str),
    )


class WatchLog:
    def __init__(self, path: str | Path = ":memory:") -> None:
        target = str(path)
        if target != ":memory:":
            Path(target).parent.mkdir(parents=True, exist_ok=True)
        self._conn = duckdb.connect(target)
        self._conn.execute(f"CREATE TABLE IF NOT EXISTS watch_events ({_WATCH_COLUMNS})")
        self._conn.execute(f"CREATE TABLE IF NOT EXISTS telemetry ({_TELEMETRY_COLUMNS})")
        self._lock = threading.Lock()  # guards the buffers
        self._db = threading.Lock()  # guards the connection
        self._events: list[tuple] = []
        self._telemetry: list[tuple] = []

    def record(
        self, events: Sequence[Mapping[str, Any]], telemetry: Mapping[str, Sequence[float]] | None = None
    ) -> None:
        """Buffer one tick: its watch events and, optionally, the raw telemetry vector per key."""
        watch_rows = [_watch_row(e) for e in events]
        ts = events[0]["ts"] if events else None
        tele_rows = [(ts, key, *map(float, v)) for key, v in (telemetry or {}).items()] if ts is not None else []
        with self._lock:
            self._events.extend(watch_rows)
            self._telemetry.extend(tele_rows)

    def flush(self) -> int:
        """Write everything buffered; returns the number of watch events written."""
        with self._lock:
            events, self._events = self._events, []
            telemetry, self._telemetry = self._telemetry, []
        with self._db:
            self._insert("watch_batch", _INSERT_WATCH, events, _WATCH_DTYPES)
            self._insert("telemetry_batch", _INSERT_TELEMETRY, telemetry, _TELEMETRY_DTYPES)
        return len(events)

    def _insert(self, name: str, statement: str, rows: list[tuple], dtypes: dict[str, str]) -> None:
        if not rows:
            return
        frame = pd.DataFrame(rows, columns=list(dtypes)).astype(dtypes)
        self._conn.register(name, frame)
        try:
            self._conn.execute(statement)
        finally:
            self._conn.unregister(name)

    def rows(self, key: str | None = None, *, limit: int = 1000) -> list[dict[str, Any]]:
        """The newest ``limit`` events, oldest first (for one key, or all)."""
        self.flush()
        with self._db:
            if key is None:
                found = self._conn.execute(_NEWEST, [limit]).fetchall()
            else:
                found = self._conn.execute(_NEWEST_FOR_KEY, [key, limit]).fetchall()
        return [json.loads(r[0]) for r in reversed(found)]

    def telemetry_count(self) -> int:
        self.flush()
        with self._db:
            return self._conn.execute(_TELEMETRY_COUNT).fetchall()[0][0]

    def close(self) -> None:
        self.flush()
        with self._db:
            self._conn.close()
