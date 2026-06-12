"""test_aria_scheduler.py — Phase ARIA-ACTION scheduler tests."""

from __future__ import annotations

import datetime as _dt
import time


def test_step_fires_due_reminder(aria_isolated):
    from assistant.aria_scheduler import AriaScheduler
    from assistant.reminders import ReminderEngine

    rem = ReminderEngine()
    when = _dt.datetime.now() - _dt.timedelta(seconds=1)
    rec = rem.create_reminder("laundry", when)

    events = []
    sched = AriaScheduler(reminders=rem, on_event=events.append)
    sched.step()

    assert any(e["type"] == "reminder_due" and e["reminder"]["id"] == rec["id"] for e in events)


def test_step_fires_due_timer(aria_isolated):
    from assistant.aria_scheduler import AriaScheduler
    from assistant.timers import TimerEngine

    timers = TimerEngine()
    rec = timers.start_timer("breath", 1)
    time.sleep(1.1)

    events = []
    sched = AriaScheduler(timers=timers, on_event=events.append)
    sched.step()
    assert any(e["type"] == "timer_done" and e["timer"]["id"] == rec["id"] for e in events)


def test_thread_start_stop(aria_isolated):
    from assistant.aria_scheduler import AriaScheduler

    sched = AriaScheduler(interval_seconds=0.2)
    sched.start()
    assert sched.running is True
    sched.stop()
    assert sched.running is False


def test_callback_receives_real_events(aria_isolated):
    from assistant.aria_scheduler import AriaScheduler
    from assistant.reminders import ReminderEngine

    rem = ReminderEngine()
    rem.create_reminder("ping", _dt.datetime.now() - _dt.timedelta(seconds=1))

    captured = []

    def cb(ev):
        captured.append(ev)

    sched = AriaScheduler(reminders=rem, on_event=cb)
    sched.step()
    assert any(e["type"] == "reminder_due" for e in captured)
    # Truth contract on emitted events
    assert all(e.get("truth") == "real" for e in captured)
