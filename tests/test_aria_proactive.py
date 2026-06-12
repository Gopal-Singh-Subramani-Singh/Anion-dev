"""Tests for the ARIA proactive engine (Feature 3).

Uses ``asyncio.run`` directly to avoid a pytest-asyncio dependency.
"""
from __future__ import annotations

import asyncio
import datetime as _dt
import sys
from pathlib import Path

ARIA_ROOT = Path(__file__).resolve().parents[1] / "aria"
if str(ARIA_ROOT) not in sys.path:
    sys.path.insert(0, str(ARIA_ROOT))

from backend import proactive as proactive_mod
from backend.proactive import ProactiveEngine, ProactiveEvent, _parse_due


def _make_engine() -> ProactiveEngine:
    return ProactiveEngine(interval_sec=0.05, startup_delay=0.0)


def test_engine_emits_overdue_task(monkeypatch):
    """A task whose due_date is in the past should produce a nudge."""
    yesterday = (_dt.datetime.now() - _dt.timedelta(days=1)).strftime("%Y-%m-%d")

    fake_tasks = [
        {"id": 1, "title": "Call David", "due_date": yesterday, "status": "active"},
        {"id": 2, "title": "Buy milk", "due_date": None, "status": "active"},
    ]
    monkeypatch.setattr(
        proactive_mod.memory_mod, "list_tasks", lambda f="active": fake_tasks
    )

    captured: list[dict] = []

    async def run() -> None:
        eng = _make_engine()

        async def sink(event):
            captured.append(event)

        eng.add_sink(sink)
        await eng._tick()

    asyncio.run(run())

    overdue = [e for e in captured if e.get("source") == "overdue_tasks"]
    assert len(overdue) == 1
    assert "1 overdue" in overdue[0]["message"]
    assert "Call David" in overdue[0]["message"]
    assert overdue[0]["severity"] == "nudge"


def test_overdue_task_fires_only_once(monkeypatch):
    yesterday = (_dt.datetime.now() - _dt.timedelta(days=1)).strftime("%Y-%m-%d")
    fake_tasks = [
        {"id": 1, "title": "Call David", "due_date": yesterday, "status": "active"},
    ]
    monkeypatch.setattr(
        proactive_mod.memory_mod, "list_tasks", lambda f="active": fake_tasks
    )
    captured: list[dict] = []

    async def run() -> None:
        eng = _make_engine()

        async def sink(event):
            captured.append(event)

        eng.add_sink(sink)
        await eng._tick()
        await eng._tick()
        await eng._tick()

    asyncio.run(run())
    overdue = [e for e in captured if e.get("source") == "overdue_tasks"]
    assert len(overdue) == 1


def test_no_overdue_when_due_in_future(monkeypatch):
    tomorrow = (_dt.datetime.now() + _dt.timedelta(days=1)).strftime("%Y-%m-%d")
    fake_tasks = [
        {"id": 1, "title": "Call David", "due_date": tomorrow, "status": "active"},
    ]
    monkeypatch.setattr(
        proactive_mod.memory_mod, "list_tasks", lambda f="active": fake_tasks
    )
    captured: list[dict] = []

    async def run() -> None:
        eng = _make_engine()

        async def sink(event):
            captured.append(event)

        eng.add_sink(sink)
        await eng._tick()

    asyncio.run(run())
    overdue = [e for e in captured if e.get("source") == "overdue_tasks"]
    assert overdue == []


def test_engine_ignores_tick_when_no_sinks(monkeypatch):
    """No sinks → no work, no errors. list_tasks must not even be called."""
    called = {"n": 0}

    def fake_list(f="active"):
        called["n"] += 1
        return []

    monkeypatch.setattr(proactive_mod.memory_mod, "list_tasks", fake_list)

    async def run() -> None:
        eng = _make_engine()
        await eng._tick()

    asyncio.run(run())
    assert called["n"] == 0


def test_parse_due_iso_and_date_and_invalid():
    assert _parse_due("2025-01-15T10:30:00") > 0
    assert _parse_due("2025-01-15") > 0
    assert _parse_due("garbage") == float("inf")
    assert _parse_due("") == float("inf")
    assert _parse_due(None) == float("inf")  # type: ignore[arg-type]


def test_emit_hook_is_public():
    captured: list[dict] = []

    async def run() -> None:
        eng = _make_engine()

        async def sink(event):
            captured.append(event)

        eng.add_sink(sink)
        await eng.emit(
            ProactiveEvent(message="Custom event", severity="alert", source="test")
        )

    asyncio.run(run())
    assert len(captured) == 1
    assert captured[0]["type"] == "proactive"
    assert captured[0]["severity"] == "alert"
    assert captured[0]["source"] == "test"


def test_sink_failure_does_not_break_other_sinks():
    captured_b: list[dict] = []

    async def run() -> None:
        eng = _make_engine()

        async def bad_sink(_event):
            raise RuntimeError("boom")

        async def good_sink(event):
            captured_b.append(event)

        eng.add_sink(bad_sink)
        eng.add_sink(good_sink)
        await eng.emit(ProactiveEvent(message="hi"))

    asyncio.run(run())
    assert len(captured_b) == 1


def test_remove_sink_idempotent():
    eng = _make_engine()

    async def sink(_event):
        pass

    eng.add_sink(sink)
    eng.remove_sink(sink)
    eng.remove_sink(sink)  # second remove is a no-op, no exception
    assert not eng.has_sinks()


def test_proactive_event_to_dict_shape():
    ev = ProactiveEvent(
        message="Hi", suggestion="Try this.", severity="info", source="x",
        data={"a": 1},
    )
    d = ev.to_dict()
    assert d["type"] == "proactive"
    assert d["message"] == "Hi"
    assert d["suggestion"] == "Try this."
    assert d["severity"] == "info"
    assert d["source"] == "x"
    assert d["data"] == {"a": 1}


def test_proactive_event_omits_empty_optional_fields():
    ev = ProactiveEvent(message="Hi")
    d = ev.to_dict()
    assert "suggestion" not in d  # empty by default, omitted
    assert "data" not in d
