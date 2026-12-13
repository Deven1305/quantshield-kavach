"""The watch log: buffered writes, NULL for missing values, raw telemetry rows."""

from kavach.watch.log import WatchLog

T0 = 1_760_120_000.0


def test_the_log_keeps_missing_values_as_null():
    log = WatchLog()
    calibrating = {"key": "riya", "ts": T0, "p_value": None, "alpha": 0.01, "calibrating": True, "stress": None}
    log.record([calibrating], {"riya": [1, 0, 0, 100, 0.1, 5]})
    assert log.rows("riya") == [calibrating]
    with log._db:  # the raw table: a calibrating tick has a NULL p-value, not NaN
        assert log._conn.execute("SELECT p_value IS NULL, alarm FROM watch_events").fetchall() == [(True, False)]
    assert log.telemetry_count() == 1


def test_flush_writes_only_what_was_buffered():
    log = WatchLog()
    assert log.flush() == 0
    log.record([{"key": "a", "ts": T0, "alarm": True}, {"key": "b", "ts": T0, "alarm": False}])
    assert log.flush() == 2 and log.flush() == 0
    assert sorted(e["key"] for e in log.rows()) == ["a", "b"]  # same tick: either order
    log.close()
