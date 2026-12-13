"""The committed crash candles, and the fetcher that made them (unsigned, public, production market data only)."""

import hashlib

import httpx
import pytest
import respx

from kavach.delta.rest import DeltaRest
from kavach.sims.data.candles import (
    CRASH_CANDLES,
    CRASH_CANDLES_SHA256,
    WINDOW_END,
    WINDOW_START,
    fetch_candles,
    load_candles,
    write_parquet,
)

PUBLIC = "https://api.india.delta.exchange"


@pytest.mark.parametrize("symbol", ["BTCUSD", "MARK:BTCUSD"])
def test_the_committed_window_is_complete(symbol):
    frame = load_candles(symbol)
    assert (int(frame["time"].iloc[0]), int(frame["time"].iloc[-1])) == (WINDOW_START, WINDOW_END)
    assert len(frame) == (WINDOW_END - WINDOW_START) // 60 + 1
    assert set(frame["time"].diff().dropna()) == {60}  # every minute, no gaps


def test_the_crash_is_in_the_data():
    frame = load_candles("BTCUSD")
    before = frame[(frame["ts"] >= "2025-10-10 20:00") & (frame["ts"] < "2025-10-10 20:30")]["close"].max()
    crash = frame[(frame["ts"] >= "2025-10-10 20:30") & (frame["ts"] < "2025-10-10 23:00")]
    bottom = crash.loc[crash["low"].idxmin()]
    assert str(bottom["ts"]) == "2025-10-10 21:20:00+00:00"
    assert 1 - bottom["low"] / before > 0.12  # a 13% fall inside an hour


@respx.mock
async def test_the_fetcher_reads_unsigned_and_writes_parquet(tmp_path):
    route = respx.get(f"{PUBLIC}/v2/history/candles").mock(
        return_value=httpx.Response(
            200,
            json={
                "success": True,
                "result": [{"time": 60, "open": 1, "high": 2, "low": 0.5, "close": 1.5, "volume": 7}],
            },
        )
    )
    async with DeltaRest(PUBLIC) as rest:
        rows = await fetch_candles(rest, ["BTCUSD"], 0, 120)
    request = route.calls.last.request
    assert "api-key" not in request.headers and "signature" not in request.headers
    assert request.headers["user-agent"].startswith("kavach/")
    assert rows == [("BTCUSD", 60, 1.0, 2.0, 0.5, 1.5, 7.0)]
    path = tmp_path / "it's.parquet"  # a quote in the path must not break the COPY statement
    assert write_parquet(rows, path) == 1
    assert load_candles("BTCUSD", path)["close"].tolist() == [1.5]


def test_the_committed_file_is_unchanged():
    assert hashlib.sha256(CRASH_CANDLES.read_bytes()).hexdigest() == CRASH_CANDLES_SHA256
