"""tests/test_cross_device_settings.py — settings, audit, 3-way merge."""

from __future__ import annotations

import os
import sqlite3

import pytest
from anion_cross_device_settings import (
    CrossDeviceAudit,
    CrossDeviceSettings,
    merge_choice,
    three_way_merge,
)
from anion_cross_device_timeline import CrossDeviceTimeline

# ── Settings ────────────────────────────────────────────────────────────────


@pytest.fixture
def settings_path(tmp_path):
    return str(tmp_path / "cross_device_settings.json")


def test_default_settings_when_file_missing(settings_path):
    s = CrossDeviceSettings(path=settings_path)
    assert s.local_only is False
    assert s.excluded_threads() == []


def test_set_local_only_persists_across_instances(settings_path):
    s1 = CrossDeviceSettings(path=settings_path)
    s1.set_local_only(True)
    s2 = CrossDeviceSettings(path=settings_path)
    assert s2.local_only is True


def test_exclude_and_include_thread_round_trip(settings_path):
    s = CrossDeviceSettings(path=settings_path)
    s.exclude_thread("thread-A")
    s.exclude_thread("thread-B")
    s.exclude_thread("thread-A")  # idempotent
    assert sorted(s.excluded_threads()) == ["thread-A", "thread-B"]
    assert s.is_thread_excluded("thread-A") is True
    s.include_thread("thread-A")
    assert s.is_thread_excluded("thread-A") is False
    assert s.excluded_threads() == ["thread-B"]


def test_corrupt_file_falls_back_to_defaults(tmp_path):
    bad = tmp_path / "settings.json"
    bad.write_text("not valid json")
    s = CrossDeviceSettings(path=str(bad))
    assert s.local_only is False
    assert s.excluded_threads() == []


def test_save_uses_atomic_rename(settings_path):
    s = CrossDeviceSettings(path=settings_path)
    s.set_local_only(True)
    # No leftover .tmp file
    assert not os.path.exists(settings_path + ".tmp")
    assert os.path.exists(settings_path)


def test_updated_at_advances_on_change(settings_path):
    seq = [1000.0, 1001.0, 1002.0]
    cur = iter(seq)
    s = CrossDeviceSettings(path=settings_path, clock=lambda: next(cur))
    s.set_local_only(True)  # consumes 1000.0
    s.exclude_thread("t1")  # consumes 1001.0
    assert s.data.updated_at == 1001.0  # last save wins


def test_empty_thread_id_is_no_op(settings_path):
    s = CrossDeviceSettings(path=settings_path)
    s.exclude_thread("")
    s.exclude_thread(None)  # type: ignore[arg-type]
    assert s.excluded_threads() == []
    assert s.is_thread_excluded("") is False


# ── Audit aggregator ────────────────────────────────────────────────────────


@pytest.fixture
def audit_setup(tmp_path):
    """Build a timeline + an in-memory EventLogger-shaped DB with sync rows."""
    tl = CrossDeviceTimeline(db_path=str(tmp_path / "tl.db"))
    tl.record("peer.discovered", {"device_id": "p1", "device_name": "P1"})
    tl.record("pair.trusted", {"device_id": "p1"})

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL,
            source TEXT,
            kind TEXT,
            payload TEXT
        );
    """)
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO events (ts,source,kind,payload) VALUES (?,?,?,?)",
        ("2026-05-29T03:00:00Z", "system", "sync.duplicate_skipped",
         '{"device_id":"p1","category":"workspace_metadata"}'),
    )
    cur.execute(
        "INSERT INTO events (ts,source,kind,payload) VALUES (?,?,?,?)",
        ("2026-05-29T03:01:00Z", "system", "device.trusted",
         '{"device_id":"p1"}'),
    )
    cur.execute(
        "INSERT INTO events (ts,source,kind,payload) VALUES (?,?,?,?)",
        ("2026-05-29T03:00:30Z", "system", "presence.changed",  # not a sync kind
         '{}'),
    )
    conn.commit()
    yield tl, conn
    tl.close()
    conn.close()


def test_audit_combines_timeline_and_event_logger(audit_setup):
    tl, conn = audit_setup
    audit = CrossDeviceAudit(timeline=tl, event_logger_conn=conn)
    events = audit.list_events(limit=20)
    kinds = [e["kind"] for e in events]
    assert "peer.discovered" in kinds
    assert "pair.trusted" in kinds
    assert "sync.duplicate_skipped" in kinds
    assert "device.trusted" in kinds
    # Non-sync EventLogger row should be excluded
    assert "presence.changed" not in kinds


def test_audit_orders_newest_first(audit_setup):
    tl, conn = audit_setup
    audit = CrossDeviceAudit(timeline=tl, event_logger_conn=conn)
    events = audit.list_events(limit=20)
    times = [e["ts"] for e in events]
    assert times == sorted(times, reverse=True)


def test_audit_falls_back_when_event_logger_missing():
    tl = CrossDeviceTimeline(db_path=":memory:")
    tl.record("peer.discovered", {"device_id": "x"})
    audit = CrossDeviceAudit(timeline=tl, event_logger_conn=None)
    events = audit.list_events()
    assert len(events) == 1
    tl.close()


def test_audit_falls_back_when_timeline_missing(audit_setup):
    _tl, conn = audit_setup
    audit = CrossDeviceAudit(timeline=None, event_logger_conn=conn)
    events = audit.list_events()
    kinds = [e["kind"] for e in events]
    assert "sync.duplicate_skipped" in kinds


# ── 3-way merge ─────────────────────────────────────────────────────────────


def test_merge_files_unions_when_no_base():
    local = {"files": ["a.py", "b.py"], "actions": [], "last_seen": 1.0}
    other = {"files": ["b.py", "c.py"], "actions": [], "last_seen": 2.0}
    result = three_way_merge(local, other)
    assert sorted(result.descriptor.files) == ["a.py", "b.py", "c.py"]


def test_merge_drops_files_only_when_deleted_in_both():
    base = {"files": ["a.py", "b.py", "c.py"]}
    local = {"files": ["a.py", "b.py"]}  # c removed
    other = {"files": ["a.py", "b.py"]}  # c removed too
    result = three_way_merge(local, other, base=base)
    assert "c.py" not in result.descriptor.files


def test_merge_keeps_file_removed_only_on_one_side():
    base = {"files": ["a.py", "b.py"]}
    local = {"files": ["a.py"]}  # b removed locally
    other = {"files": ["a.py", "b.py"]}  # b kept
    result = three_way_merge(local, other, base=base)
    assert "b.py" in result.descriptor.files


def test_merge_dedups_actions_by_id_and_orders_by_ts():
    local = {
        "actions": [["a1", 100.0], ["a2", 200.0]],
        "files": [], "last_seen": 0,
    }
    other = {
        "actions": [["a2", 200.0], ["a3", 50.0]],  # a2 dup; a3 older
        "files": [], "last_seen": 0,
    }
    result = three_way_merge(local, other)
    ids = [a[0] for a in result.descriptor.actions]
    assert ids == ["a3", "a1", "a2"]


def test_merge_workspace_lww_with_conflict_marker():
    local = {"workspace": "alpha", "files": [], "actions": []}
    other = {"workspace": "beta", "files": [], "actions": []}
    result = three_way_merge(local, other)
    assert result.descriptor.workspace == "alpha"  # local wins
    assert any(c["field"] == "workspace" for c in result.conflicts)


def test_merge_workspace_no_conflict_when_one_empty():
    local = {"workspace": "", "files": [], "actions": []}
    other = {"workspace": "beta", "files": [], "actions": []}
    result = three_way_merge(local, other)
    assert result.descriptor.workspace == "beta"
    assert not any(c["field"] == "workspace" for c in result.conflicts)


def test_merge_last_seen_takes_max():
    local = {"last_seen": 100.0, "files": [], "actions": []}
    other = {"last_seen": 200.0, "files": [], "actions": []}
    result = three_way_merge(local, other)
    assert result.descriptor.last_seen == 200.0


def test_merge_choice_local_keeps_local_verbatim():
    local = {"files": ["a.py"], "actions": [], "workspace": "alpha"}
    other = {"files": ["b.py"], "actions": [], "workspace": "beta"}
    res = merge_choice(local, other, pick="local")
    assert sorted(res.descriptor.files) == ["a.py"]
    assert res.descriptor.workspace == "alpha"
    assert res.conflicts == []


def test_merge_choice_other_adopts_other_verbatim():
    local = {"files": ["a.py"], "actions": []}
    other = {"files": ["b.py", "c.py"], "actions": []}
    res = merge_choice(local, other, pick="other")
    assert sorted(res.descriptor.files) == ["b.py", "c.py"]


def test_merge_choice_unknown_pick_falls_back_to_merge():
    local = {"files": ["a.py"], "actions": []}
    other = {"files": ["b.py"], "actions": []}
    res = merge_choice(local, other, pick="moonshot")
    assert sorted(res.descriptor.files) == ["a.py", "b.py"]


def test_merge_handles_garbage_input_without_raising():
    res = three_way_merge("not a dict", 42)  # type: ignore[arg-type]
    assert res.descriptor.files == set()
    assert res.descriptor.actions == []


def test_merge_action_dict_form_is_accepted():
    local = {
        "actions": [{"id": "x", "ts": 1.0}, {"action_id": "y", "timestamp": 2.0}],
        "files": [],
    }
    other = {"actions": [], "files": []}
    res = three_way_merge(local, other)
    ids = [a[0] for a in res.descriptor.actions]
    assert ids == ["x", "y"]
