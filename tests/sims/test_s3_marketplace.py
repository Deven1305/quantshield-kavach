"""Scenario 3 end to end: the diff, a pause within a second, and the subscribers' choices in the copy log."""

from kavach.sims.scenarios.s3_marketplace import report, run_s3


async def test_scenario_three():
    result = await run_s3()
    breach = result.breach
    assert breach["diff"] == {
        "underlying": {"mandate": ["BTC"], "order": "PEPE"},
        "leverage": {"mandate": "3x", "order": "20x"},
    }
    assert breach["pause_ms"] < 1000 and set(breach["paused"]) == {"subscriber-1", "subscriber-2", "subscriber-3"}
    decisions = {(row["subscriber"], row["decision"]) for row in result.log}
    assert ("subscriber-1", "exit: closed with reduce_only") in decisions
    assert ("subscriber-2", "chose to follow the new style") in decisions
    assert ("subscriber-2", "copied (follows the new style)") in decisions
    assert result.subscribers["subscriber-3"] == {"status": "paused", "positions": {"BTCUSD": 125}}
    assert any("open copies {'BTCUSD': 125}" in line for line in report(result))
