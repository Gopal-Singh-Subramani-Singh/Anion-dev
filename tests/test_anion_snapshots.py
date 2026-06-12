"""tests/test_anion_snapshots.py — smoke coverage for SnapshotEngine.

Exercises filesystem detection and basic snapshot lifecycle (create,
list, preview_restore, delete) against an isolated temp tree. The DB
side-effects use an in-memory event logger fixture that mimics
EventLogger's `_lock` / `_conn` / `log_event` interface.
"""

from __future__ import annotations

import os
import sqlite3
import threading

import pytest
from anion_snapshots import SnapshotEngine


class _FakeLogger:
    """Minimal stand-in for EventLogger that SnapshotEngine reads."""

    def __init__(self):
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(":memory:")
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("""
            CREATE TABLE IF NOT EXISTS time_travel_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                path TEXT NOT NULL,
                snapshot_path TEXT NOT NULL,
                workspace_id INTEGER,
                created_at TEXT,
                size_bytes INTEGER,
                metadata TEXT
            )
        """)
        self._conn.commit()
        self.events = []

    def log_event(self, source, kind, payload):
        self.events.append({"source": source, "kind": kind, "payload": payload})


@pytest.fixture
def engine(tmp_path, monkeypatch):
    # Point SnapshotEngine's storage at the temp dir.
    import anion_snapshots
    monkeypatch.setattr(anion_snapshots, "SNAPSHOT_BASE", str(tmp_path / "snapshots"))
    return SnapshotEngine(_FakeLogger())


def test_detect_filesystem_returns_dict(engine, tmp_path):
    info = engine.detect_filesystem(str(tmp_path))
    assert isinstance(info, dict)
    assert "fs_type" in info
    assert "btrfs" in info
    assert isinstance(info["btrfs"], bool)


def test_create_snapshot_of_single_file(engine, tmp_path):
    src = tmp_path / "probe.txt"
    src.write_text("phase-test snapshot probe")
    res = engine.create_snapshot(str(src))
    assert res["ok"] is True, res
    assert res["snapshot_id"] > 0
    assert os.path.isdir(res["snapshot_path"])
    assert res["size_bytes"] > 0
    assert res["method"] in ("copy", "btrfs")


def test_create_snapshot_missing_path_fails_safely(engine):
    res = engine.create_snapshot("/tmp/anion-phase-test-does-not-exist-xyz")
    assert res["ok"] is False
    assert "does not exist" in res["error"].lower()


def test_list_snapshots_after_create(engine, tmp_path):
    src = tmp_path / "probe.txt"
    src.write_text("hello")
    engine.create_snapshot(str(src))
    snaps = engine.list_snapshots(str(src))
    assert isinstance(snaps, list)
    assert len(snaps) == 1
    assert snaps[0]["path"] == os.path.abspath(str(src))


def test_preview_restore_returns_diff(engine, tmp_path):
    src = tmp_path / "probe.txt"
    src.write_text("v1")
    snap = engine.create_snapshot(str(src))
    src.write_text("v2 — modified after snapshot")
    preview = engine.preview_restore(snap["snapshot_id"])
    assert preview["ok"] is True
    assert "diff" in preview
    assert preview["total_changes"] >= 1


def test_preview_restore_unknown_id_fails_safely(engine):
    res = engine.preview_restore(99999)
    assert res["ok"] is False
    assert "not found" in res["error"].lower()


def test_delete_snapshot_round_trip(engine, tmp_path):
    src = tmp_path / "probe.txt"
    src.write_text("ephemeral")
    snap = engine.create_snapshot(str(src))
    sid = snap["snapshot_id"]
    deleted = engine.delete_snapshot(sid)
    assert deleted["ok"] is True
    assert engine.get_snapshot(sid) is None
