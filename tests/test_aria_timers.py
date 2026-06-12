"""test_aria_timers.py — Phase ARIA-ACTION timers engine tests."""

from __future__ import annotations

import time


def test_parse_natural_minutes(aria_isolated):
    from assistant.timers import parse_natural

    label, dur = parse_natural("set a 20 minute focus timer")
    assert label == "Focus"
    assert dur == 20 * 60


def test_parse_natural_seconds(aria_isolated):
    from assistant.timers import parse_natural

    label, dur = parse_natural("start a 30 second timer")
    assert dur == 30


def test_parse_natural_label(aria_isolated):
    from assistant.timers import parse_natural

    label, dur = parse_natural("start a pomodoro timer for 25 minutes")
    assert label == "Pomodoro"
    assert dur == 25 * 60


def test_start_list_cancel(aria_isolated):
    from assistant.timers import TimerEngine

    eng = TimerEngine()
    rec = eng.start_timer("focus", 60)
    assert rec["id"]
    assert rec["status"] == "running"
    assert rec["remaining_seconds"] > 50

    listed = eng.list_timers()
    assert any(t["id"] == rec["id"] for t in listed)

    res = eng.cancel_timer(rec["id"])
    assert res["cancelled"] is True


def test_tick_fires_when_due(aria_isolated):
    from assistant.timers import TimerEngine

    eng = TimerEngine()
    rec = eng.start_timer("breath", 1)
    time.sleep(1.1)
    fired = eng.tick()
    assert any(t["id"] == rec["id"] for t in fired)
    # After firing, status moves to 'done'
    again = [t for t in eng.list_timers() if t["id"] == rec["id"]]
    assert again and again[0]["status"] == "done"


def test_persistence_across_restart(aria_isolated):
    from assistant import aria_db
    from assistant.timers import TimerEngine

    rec = TimerEngine().start_timer("long", 3600)

    aria_db.reset_connection()

    after = TimerEngine().list_timers(status="running")
    assert any(t["id"] == rec["id"] for t in after)
