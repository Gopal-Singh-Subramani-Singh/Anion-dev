"""test_aria_reminders.py — Phase ARIA-ACTION reminders engine tests."""

from __future__ import annotations

import datetime as _dt


def test_parse_natural_in_minutes(aria_isolated):
    from assistant.reminders import parse_natural

    text, when = parse_natural("remind me about laundry in 5 minutes")
    assert text.lower() == "laundry"
    assert when is not None
    delta = (when - _dt.datetime.now()).total_seconds()
    assert 4 * 60 < delta < 6 * 60


def test_parse_natural_at_time(aria_isolated):
    from assistant.reminders import parse_natural

    text, when = parse_natural("remind me to call mom at 6 pm")
    assert "mom" in text.lower() or "call" in text.lower()
    assert when is not None
    assert when.hour == 18


def test_parse_natural_tomorrow_morning(aria_isolated):
    from assistant.reminders import parse_natural

    _, when = parse_natural("remind me to ship phase tomorrow morning")
    assert when is not None
    assert when > _dt.datetime.now()
    assert when.hour == 9


def test_create_list_cancel(aria_isolated):
    from assistant.reminders import ReminderEngine

    eng = ReminderEngine()
    when = _dt.datetime.now() + _dt.timedelta(seconds=10)
    rec = eng.create_reminder("walk the dog", when)
    assert rec["id"]
    assert rec["status"] == "pending"

    items = eng.list_reminders(status="pending")
    assert any(i["id"] == rec["id"] for i in items)

    cancelled = eng.cancel_reminder(rec["id"])
    assert cancelled["cancelled"] is True


def test_due_event_fires(aria_isolated):
    from assistant.reminders import ReminderEngine

    eng = ReminderEngine()
    past = _dt.datetime.now() - _dt.timedelta(seconds=1)
    rec = eng.create_reminder("laundry", past)
    due = eng.due_reminders()
    assert any(r["id"] == rec["id"] for r in due)

    fired = eng.mark_fired(rec["id"])
    assert fired["fired"] is True
    # Once fired, due_reminders no longer surfaces it
    assert not any(r["id"] == rec["id"] for r in eng.due_reminders())


def test_persistence_across_engine_instances(aria_isolated):
    from assistant import aria_db
    from assistant.reminders import ReminderEngine

    when = _dt.datetime.now() + _dt.timedelta(minutes=30)
    rec = ReminderEngine().create_reminder("ship phase", when)

    # Simulate a process restart by resetting the DB connection
    aria_db.reset_connection()
    items = ReminderEngine().list_reminders()
    assert any(i["id"] == rec["id"] for i in items)
