"""The October 2025 crash as 1-minute candles, fetched once from Delta India's public candle endpoint.

Production is used only for this unsigned public GET of market data (the testnet-only rule). The result is committed
as one Parquet file, so the stress detector, its tests and the replay venue never need the network.

    uv run python -m kavach.sims.data.candles      # refetch and rewrite CRASH_CANDLES (prints row counts)

The window runs from 7 Oct 2025 00:00 UTC (calm days, and a 24-hour baseline before the crash) to 11 Oct 2025 06:00 UTC.
The crash itself is on 10 Oct between about 20:50 and 21:30 UTC (02:20 to 03:00 IST on 11 Oct).
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from pathlib import Path

import duckdb
import pandas as pd

from kavach.config import get_settings
from kavach.delta.rest import DeltaRest

CRASH_CANDLES = Path(__file__).with_name("btc_oct2025_1m.parquet")
# SHA-256 of the committed file: a test fails if the data ever changes silently.
CRASH_CANDLES_SHA256 = "8b158d2737b648ee965be9bb537a088a775400e872470bdaf38aa79ea3292707"
SYMBOLS = ("BTCUSD", "MARK:BTCUSD")
WINDOW_START = int(datetime(2025, 10, 7, tzinfo=UTC).timestamp())
WINDOW_END = int(datetime(2025, 10, 11, 6, tzinfo=UTC).timestamp())
COLUMNS = ("symbol", "time", "open", "high", "low", "close", "volume")


async def fetch_candles(
    rest: DeltaRest, symbols: Sequence[str] = SYMBOLS, start: int = WINDOW_START, end: int = WINDOW_END
) -> list[tuple[str, int, float, float, float, float, float]]:
    """Unsigned candle reads (the client pages past 2,000 candles per call); one row per symbol and minute."""
    rows = []
    for symbol in symbols:
        for candle in await rest.get_candles(symbol, "1m", start, end):
            rows.append(
                (
                    symbol,
                    int(candle["time"]),
                    float(candle["open"]),
                    float(candle["high"]),
                    float(candle["low"]),
                    float(candle["close"]),
                    float(candle.get("volume") or 0.0),
                )
            )
    return rows


def write_parquet(rows: Iterable[tuple[str, int, float, float, float, float, float]], path: Path) -> int:
    con = duckdb.connect()
    try:
        con.execute(
            "CREATE TABLE candles (symbol VARCHAR, time BIGINT, open DOUBLE, high DOUBLE, low DOUBLE, close DOUBLE, "
            "volume DOUBLE)"
        )
        con.executemany("INSERT INTO candles VALUES (?, ?, ?, ?, ?, ?, ?)", list(rows))
        target = str(path).replace("'", "''")
        # The path is ours and quoted above; COPY takes no parameter for the file name.
        copy = f"COPY (SELECT * FROM candles ORDER BY symbol, time) TO '{target}' (FORMAT PARQUET, COMPRESSION ZSTD)"  # noqa: S608
        con.execute(copy)
        return con.execute("SELECT count(*) FROM candles").fetchall()[0][0]
    finally:
        con.close()


def load_candles(symbol: str = "BTCUSD", path: Path = CRASH_CANDLES) -> pd.DataFrame:
    """One symbol's candles, oldest first, with a UTC ``ts`` column next to the Unix ``time``."""
    con = duckdb.connect()
    try:
        frame = con.execute(
            "SELECT time, open, high, low, close, volume FROM read_parquet(?) WHERE symbol = ? ORDER BY time",
            [str(path), symbol],
        ).df()
    finally:
        con.close()
    frame["ts"] = pd.to_datetime(frame["time"], unit="s", utc=True)
    return frame


async def _main() -> int:
    base_url = get_settings().public_data_base_url
    async with DeltaRest(base_url) as rest:  # no keys: unsigned public reads only
        rows = await fetch_candles(rest)
    count = write_parquet(rows, CRASH_CANDLES)
    for symbol in SYMBOLS:
        print(f"{symbol}: {sum(1 for r in rows if r[0] == symbol)} candles")
    print(f"wrote {count} rows to {CRASH_CANDLES.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_main()))
