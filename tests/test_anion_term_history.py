"""tests/test_anion_term_history.py — covers PersistedFileSearchHistory.

The persistence class must:
  - Round-trip search results to disk and back.
  - Survive process restart (we simulate by closing & re-opening).
  - Support indexed lookup (mirrors legacy LAST_FILE_INDEX behaviour).
  - Isolate sessions so two terminals can't overwrite each other.
  - Auto-prune to max_rows_per_session.
  - Tolerate corrupt JSON in the results column without raising.
  - Be thread-safe under concurrent writers.
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

import pytest
from anion_term.history import (
    PersistedFileSearchHistory,
    SearchRecord,
)


@pytest.fixture
def tmp_history(tmp_path: Path) -> PersistedFileSearchHistory:
    db = tmp_path / "term_history.db"
    return PersistedFileSearchHistory(db_path=str(db),
                                      session_id="test_session")


# ── Round-trip ───────────────────────────────────────────────────────


class TestRoundTrip:
    def test_record_then_latest(self, tmp_history):
        rows = [{"path": "/a.py", "size": 10}, {"path": "/b.py", "size": 20}]
        sid = tmp_history.record_search("py files", rows)
        assert sid > 0
        out = tmp_history.latest_results()
        assert out == rows

    def test_record_only_latest_returned(self, tmp_history):
        tmp_history.record_search("first", [{"path": "/x"}])
        tmp_history.record_search("second", [{"path": "/y"}, {"path": "/z"}])
        out = tmp_history.latest_results()
        assert [r["path"] for r in out] == ["/y", "/z"]

    def test_get_path_by_index_mirrors_legacy(self, tmp_history):
        tmp_history.record_search("", [
            {"path": "/a.py"}, {"path": "/b.py"}, {"path": "/c.py"},
        ])
        assert tmp_history.get_path_by_index(1) == "/a.py"
        assert tmp_history.get_path_by_index(2) == "/b.py"
        assert tmp_history.get_path_by_index(3) == "/c.py"
        assert tmp_history.get_path_by_index(4) is None
        assert tmp_history.get_path_by_index(0) is None
        assert tmp_history.get_path_by_index(-1) is None
        assert tmp_history.get_path_by_index("not_int") is None  # type: ignore[arg-type]

    def test_record_empty_results(self, tmp_history):
        tmp_history.record_search("nothing matched", [])
        assert tmp_history.latest_results() == []
        assert tmp_history.get_path_by_index(1) is None


# ── Persistence across instances ─────────────────────────────────────


class TestPersistence:
    def test_survives_reopen(self, tmp_path: Path):
        db = tmp_path / "history.db"
        h1 = PersistedFileSearchHistory(db_path=str(db), session_id="s1")
        h1.record_search("query", [{"path": "/persistent.py"}])
        del h1  # close handles

        h2 = PersistedFileSearchHistory(db_path=str(db), session_id="s1")
        out = h2.latest_results()
        assert [r["path"] for r in out] == ["/persistent.py"]

    def test_recent_searches_includes_history(self, tmp_history):
        tmp_history.record_search("a", [{"path": "/1"}])
        tmp_history.record_search("b", [{"path": "/2"}])
        tmp_history.record_search("c", [{"path": "/3"}])
        recent = tmp_history.recent_searches(limit=10)
        # Newest first.
        assert [r.query for r in recent] == ["c", "b", "a"]
        assert all(isinstance(r, SearchRecord) for r in recent)

    def test_db_file_actually_created(self, tmp_path: Path):
        db = tmp_path / "subdir" / "history.db"
        # Subdirectory doesn't exist yet — ensure_db should create it.
        PersistedFileSearchHistory(db_path=str(db), session_id="s")
        assert db.exists()


# ── Session isolation ────────────────────────────────────────────────


class TestSessionIsolation:
    def test_different_sessions_dont_see_each_other(self, tmp_path: Path):
        db = tmp_path / "h.db"
        a = PersistedFileSearchHistory(db_path=str(db), session_id="termA")
        b = PersistedFileSearchHistory(db_path=str(db), session_id="termB")
        a.record_search("a-search", [{"path": "/a"}])
        b.record_search("b-search", [{"path": "/b"}])

        assert [r["path"] for r in a.latest_results()] == ["/a"]
        assert [r["path"] for r in b.latest_results()] == ["/b"]

    def test_explicit_session_argument(self, tmp_history):
        tmp_history.record_search("x", [{"path": "/x"}], session_id="other")
        # The default session sees nothing.
        assert tmp_history.latest_results() == []
        # Explicit session sees the row.
        assert tmp_history.latest_results(session_id="other") == [{"path": "/x"}]

    def test_clear_session_only_affects_that_session(self, tmp_path: Path):
        db = tmp_path / "h.db"
        a = PersistedFileSearchHistory(db_path=str(db), session_id="A")
        b = PersistedFileSearchHistory(db_path=str(db), session_id="B")
        a.record_search("", [{"path": "/x"}])
        a.record_search("", [{"path": "/y"}])
        b.record_search("", [{"path": "/z"}])
        deleted = a.clear_session()
        assert deleted == 2
        assert a.latest_results() == []
        assert b.latest_results() == [{"path": "/z"}]

    def test_default_session_id_is_per_instance(self, tmp_path: Path):
        db = tmp_path / "h.db"
        a = PersistedFileSearchHistory(db_path=str(db))
        b = PersistedFileSearchHistory(db_path=str(db))
        assert a.session_id != b.session_id


# ── Pruning ──────────────────────────────────────────────────────────


class TestPruning:
    def test_prunes_to_max_rows(self, tmp_path: Path):
        db = tmp_path / "h.db"
        h = PersistedFileSearchHistory(
            db_path=str(db), session_id="s",
            max_rows_per_session=10,
        )
        for i in range(20):
            h.record_search(f"q{i}", [{"path": f"/p{i}"}])
        recent = h.recent_searches(limit=50, session_id="s")
        # Only the latest 10 survive.
        assert len(recent) == 10
        assert recent[0].query == "q19"
        assert recent[-1].query == "q10"

    def test_pruning_does_not_affect_other_sessions(self, tmp_path: Path):
        db = tmp_path / "h.db"
        a = PersistedFileSearchHistory(
            db_path=str(db), session_id="A", max_rows_per_session=3
        )
        b = PersistedFileSearchHistory(
            db_path=str(db), session_id="B", max_rows_per_session=3
        )
        for i in range(5):
            a.record_search(f"a{i}", [])
            b.record_search(f"b{i}", [])
        assert len(a.recent_searches(50, session_id="A")) == 3
        assert len(b.recent_searches(50, session_id="B")) == 3


# ── Robustness ───────────────────────────────────────────────────────


class TestRobustness:
    def test_corrupt_json_returns_empty(self, tmp_path: Path):
        db = tmp_path / "h.db"
        h = PersistedFileSearchHistory(db_path=str(db), session_id="s")
        # Insert a row with garbage JSON behind h's back.
        with sqlite3.connect(str(db)) as conn:
            conn.execute(
                "INSERT INTO searches(session_id, query, created_at, results)"
                " VALUES (?, ?, ?, ?)",
                ("s", "broken", 0.0, "{not json"),
            )
            conn.commit()
        # Should not raise; returns empty.
        assert h.latest_results() == []
        assert h.get_path_by_index(1) is None

    def test_non_serializable_results_dont_break(self, tmp_history):
        # default=str fallback handles the impossible-to-serialize case.
        class Foo:
            def __str__(self):
                return "<Foo>"
        tmp_history.record_search("x", [{"path": "/a", "obj": Foo()}])
        out = tmp_history.latest_results()
        assert out and out[0]["path"] == "/a"
        assert out[0]["obj"] == "<Foo>"


# ── Thread safety ────────────────────────────────────────────────────


class TestThreading:
    def test_concurrent_writers_dont_corrupt(self, tmp_path: Path):
        db = tmp_path / "h.db"
        h = PersistedFileSearchHistory(db_path=str(db), session_id="s")

        def writer(i: int) -> None:
            for j in range(10):
                h.record_search(f"q{i}_{j}", [{"path": f"/p{i}_{j}"}])

        threads = [threading.Thread(target=writer, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10.0)
            assert not t.is_alive()
        # Pruning should have left exactly max_rows_per_session=200 (default)
        # rows or fewer; under 8*10=80 so all should survive.
        rows = h.recent_searches(limit=500, session_id="s")
        assert len(rows) == 80
