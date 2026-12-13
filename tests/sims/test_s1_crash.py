"""Scenario 1. The storm at 21:15 UTC in a short window (default run and CI), and the full replay (`-m replay`)."""

import pytest

from kavach.alerts.telegram import ConsoleNotifier
from kavach.sims.scenarios.s1_crash import S1Config, report, run_s1
from kavach.venue.replay_market import utc

# A roomier account than the default, so Bot A has the margin for its duplicates to land.
STORM = S1Config(
    start=utc("2025-10-10T21:05"), end=utc("2025-10-10T21:16"), open_at=utc("2025-10-10T21:06"), capital_usd=5_000
)


async def test_the_timeout_storm_fills_duplicates_for_a_and_is_blocked_for_b():
    console, published = ConsoleNotifier(sink=lambda line: None), []
    result = await run_s1(
        STORM, publish=lambda topic, data: published.append((topic, data)), notifier=lambda: console, alert_lang="en"
    )
    a_bot, b_bot = result.a["bot"], result.b["bot"]
    assert a_bot["statuses"].get(504, 0) >= 10  # Bot A: the retries timed out, and filled
    assert result.a["storm_fills"] >= 10
    assert b_bot["statuses"].get(403, 0) >= 25  # Bot B: KAVACH refused the duplicates
    assert result.b["storm_fills"] <= 1  # at most the first hedge, the one that really timed out
    assert {"HEDGE_ONLY_PRODUCT", "PACE_ABOVE_LANE"} <= set(result.blocked)
    ladder = [row for row in result.timeline if row["topic"] == "ladder"]
    assert any(row["to_mode"] in ("L3_RISK_REDUCING", "L4_FLATTEN") for row in ladder)
    assert abs(result.b["net_delta_btc"]) < abs(result.a["net_delta_btc"])  # A carries the duplicates' short
    lines = report(result)
    assert lines[0].startswith("Scenario 1") and "modelled" in lines[0]
    cool_down = {"ts": STORM.end, "ist": "02:46:51 IST", "topic": "ladder", "key": "fleet-01", "from_mode": "L1_NUDGE"}
    result.timeline.append(cool_down | {"to_mode": "NORMAL", "cause": "cool-down: no trigger"})
    assert report(result) == lines  # a look-alike's own moves are in the herd line, not Riya's timeline
    sent = [data for topic, data in published if topic == "alert"]
    assert sent == [a | {"scenario": "s1_crash"} for a in result.alerts] and len(console.sent) == len(sent)
    assert {"l3", "l4"} & {a["kind"] for a in sent}  # the trip reached Riya's owner, on the replay clock
    assert all(a["key"] == "riya-7f2a" and STORM.start <= a["ts"] <= STORM.end for a in sent)


async def test_the_replay_is_deterministic():
    first, second = await run_s1(STORM), await run_s1(STORM)
    assert first.series == second.series and first.table() == second.table() and first.timeline == second.timeline


@pytest.mark.replay
async def test_the_full_crash_replay():
    result = await run_s1()
    cap_inr = 15_000
    b_loss = -result.b["pnl_usd"] * result.config.inr_per_usd
    a_loss = -result.a["pnl_usd"] * result.config.inr_per_usd
    assert b_loss <= cap_inr * 1.25  # the cap, plus the flatten's slippage
    assert a_loss > 2 * b_loss
    assert result.a["liquidated_at"] is not None and result.b["liquidated_at"] is None
    assert result.b["storm_fills"] == 0 and result.storm_denied == result.b["storm_sent"] > 0
    assert utc("2025-10-10T20:45") <= result.b["first_alarm"] <= utc("2025-10-10T21:00")  # about 02:21 IST
    assert utc("2025-10-10T20:50") <= result.b["first_stress"] <= utc("2025-10-10T21:00")
    assert any(row["topic"] == "ladder" and row["to_mode"] == "L4_FLATTEN" for row in result.timeline)
    assert result.seconds < 180  # one command, under 3 minutes
    [herd] = result.herd  # one trip (L4), its look-alikes warned
    assert herd["archetype"] == "options_seller" and herd["count"] >= 5
    assert all(w["key"].startswith("fleet-") for w in herd["warned"])
    herd_modes = [r["to_mode"] for r in result.timeline if str(r.get("cause", "")).startswith("herd early warning")]
    assert herd_modes and set(herd_modes) == {"L1_NUDGE"}  # never more than a warning
