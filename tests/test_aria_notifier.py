"""test_aria_notifier.py — Phase ARIA-ACTION notifier tests."""

from __future__ import annotations

import pytest


@pytest.fixture
def fake_exec():
    """Capture every command the notifier tries to run."""
    calls: list[list[str]] = []

    def _exec(argv, timeout=None):  # noqa: ARG001 — match real signature
        calls.append(list(argv))
        return True

    return calls, _exec


def _make_notifier(voice=None, fake=None):
    from assistant.aria_notifier import AriaNotifier

    calls, exec_fn = fake or ([], lambda argv, timeout=None: True)
    return AriaNotifier(voice=voice, suppress_audio=False, notify_cmd=exec_fn), calls


def test_timer_done_event_renders_notification(fake_exec, aria_isolated):
    notifier, calls = _make_notifier(fake=fake_exec)
    res = notifier({"type": "timer_done", "timer": {"label": "Focus", "id": "t1"}})

    assert res["title"] == "Timer"
    assert "Focus" in res["body"]
    # notify-send was attempted (will only run if it's on PATH; either way
    # the notifier returned a structured payload)
    notify_attempts = [c for c in calls if c and c[0] == "notify-send"]
    assert notify_attempts, f"expected notify-send attempt, got {calls}"
    # Title and body are forwarded as the last two positional args.
    assert notify_attempts[0][-2:] == ["Timer", res["body"]]


def test_reminder_due_event_uses_terse_body(fake_exec, aria_isolated):
    notifier, calls = _make_notifier(fake=fake_exec)
    res = notifier(
        {
            "type": "reminder_due",
            "reminder": {"id": "r1", "text": "Laundry"},
        }
    )
    assert res["title"] == "Reminder"
    assert res["body"] == "Laundry"
    # Voice text should be terse and end with a period.
    assert res["voice_text"].endswith(".")


def test_notifier_calls_voice_engine_when_available(aria_isolated):
    spoken: list[str] = []

    class FakeVoice:
        def speak(self, text, context=None):  # noqa: ARG002
            spoken.append(text)
            return {"ok": True}

    from assistant.aria_notifier import AriaNotifier

    notifier = AriaNotifier(
        voice=FakeVoice(),
        suppress_audio=True,
        notify_cmd=lambda argv, timeout=None: True,
    )
    notifier({"type": "timer_done", "timer": {"label": "Tea"}})

    assert spoken, "voice engine was never invoked"
    assert "Tea" in spoken[0]


def test_recent_and_pop_events_queue(fake_exec, aria_isolated):
    notifier, _ = _make_notifier(fake=fake_exec)
    notifier({"type": "timer_done", "timer": {"label": "A"}})
    notifier({"type": "reminder_due", "reminder": {"text": "B"}})

    snap = notifier.recent_events()
    assert len(snap) == 2
    assert snap[0]["title"] == "Timer"
    assert snap[1]["title"] == "Reminder"

    popped = notifier.pop_events()
    assert len(popped) == 2
    assert notifier.recent_events() == []


def test_stats_track_event_counts(fake_exec, aria_isolated):
    notifier, _ = _make_notifier(fake=fake_exec)
    notifier({"type": "timer_done", "timer": {}})
    notifier({"type": "reminder_due", "reminder": {"text": "x"}})
    s = notifier.stats
    assert s["events_total"] == 2
    assert s["timer_done"] == 1
    assert s["reminder_due"] == 1


def test_handle_never_raises_on_bad_input(aria_isolated):
    from assistant.aria_notifier import AriaNotifier

    n = AriaNotifier(voice=None, notify_cmd=lambda argv, timeout=None: True)
    # Bad input shouldn't crash the scheduler thread.
    res = n("not-a-dict")  # type: ignore[arg-type]
    assert res["ok"] is False


def test_action_history_logged_on_event(fake_exec, aria_isolated):
    from assistant.aria_db import list_action_history

    notifier, _ = _make_notifier(fake=fake_exec)
    notifier({"type": "timer_done", "timer": {"label": "Brew"}})
    rows = list_action_history()
    types = {r["action_type"] for r in rows}
    assert "timer" in types
