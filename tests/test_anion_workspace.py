"""tests/test_anion_workspace.py — smoke coverage for WorkspaceEngine.

Validates the noise filter and the CRUD lifecycle (create / list / get /
rename / pin / unpin / merge) against an in-memory SQLite database with
the schema the engine expects.
"""

from __future__ import annotations

import sqlite3
import threading

import pytest
from anion_workspace import WorkspaceEngine

_SCHEMA = """
CREATE TABLE workspaces (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    created_at TEXT,
    updated_at TEXT,
    last_active_ts TEXT,
    is_active INTEGER DEFAULT 0,
    metadata TEXT DEFAULT '{}',
    active_score REAL DEFAULT 0.0,
    is_pinned INTEGER DEFAULT 0,
    status TEXT DEFAULT 'active',
    origin TEXT DEFAULT 'user'
);
CREATE TABLE workspace_entities (
    workspace_id INTEGER,
    entity_id TEXT,
    entity_type TEXT,
    added_at TEXT,
    score REAL,
    role TEXT,
    last_seen_ts TEXT,
    UNIQUE(workspace_id, entity_id, entity_type)
);
CREATE TABLE workspace_activity (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id INTEGER,
    activity_type TEXT,
    detail TEXT,
    ts TEXT
);
"""


class _FakeLogger:
    def __init__(self):
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(":memory:")
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(_SCHEMA)
        self._conn.commit()
        self.events = []

    def log_event(self, source, kind, payload):
        self.events.append({"source": source, "kind": kind, "payload": payload})


class _FakeGraph:
    def __init__(self):
        self.edges = []

    def add_edge(self, *a, **k):
        self.edges.append((a, k))

    def get_related(self, *a, **k):
        return []


@pytest.fixture
def engine():
    return WorkspaceEngine(_FakeLogger(), _FakeGraph())


# ── Noise filtering ──────────────────────────────────────────────────────-
@pytest.mark.parametrize("noisy", [
    "/tmp/foo.txt",
    "/proc/sys/x",
    "/dev/null",
    "/run/lock/x",
    "/home/u/.cache/pip",
    "/home/u/project/__pycache__/x.pyc",
    "/home/u/project/node_modules/foo/index.js",
    "/home/u/project/.git/HEAD",
])
def test_noise_filter_rejects(engine, noisy):
    assert engine._is_noise_path(noisy) is True


def test_noise_filter_accepts_real_paths(engine):
    assert engine._is_noise_path("/home/user/Projects/app/main.py") is False


def test_noise_filter_rejects_empty(engine):
    assert engine._is_noise_path("") is True


# ── CRUD lifecycle ───────────────────────────────────────────────────────-
def test_create_and_list(engine):
    res = engine.create_workspace("phase-test-ws")
    assert res["id"] > 0
    assert res["name"] == "phase-test-ws"
    assert res["origin"] == "user"
    listed = engine.list_workspaces()
    assert any(w["id"] == res["id"] for w in listed)


def test_create_with_seed_entities(engine):
    res = engine.create_workspace(
        "with-seeds",
        seed_entities=[
            {"entity_id": "/home/u/Projects/main.py", "entity_type": "file",
             "score": 1.0},
            {"entity_id": "/home/u/Projects/test.py", "entity_type": "file",
             "score": 0.8},
        ],
    )
    full = engine.get_workspace(res["id"])
    assert len(full["entities"]) == 2


def test_get_unknown_workspace_returns_empty(engine):
    assert engine.get_workspace(999999) == {}


def test_rename_workspace(engine):
    ws = engine.create_workspace("old-name")
    engine.rename_workspace(ws["id"], "new-name")
    full = engine.get_workspace(ws["id"])
    assert full["name"] == "new-name"


def test_pin_unpin_workspace(engine):
    ws = engine.create_workspace("pin-probe")
    engine.pin_workspace(ws["id"])
    assert engine.get_workspace(ws["id"])["is_pinned"] == 1
    # unpin_workspace() takes no args by design — it clears the pinned
    # flag across all workspaces (only one is pinned at a time).
    engine.unpin_workspace()
    assert engine.get_workspace(ws["id"])["is_pinned"] == 0


def test_auto_origin_recorded(engine):
    res = engine.create_workspace("auto-ws", origin="auto")
    assert res["origin"] == "auto"


def test_invalid_origin_falls_back_to_user(engine):
    res = engine.create_workspace("bogus-origin-ws", origin="weird")
    assert res["origin"] == "user"
