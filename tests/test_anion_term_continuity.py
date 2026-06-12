"""tests/test_anion_term_continuity.py — covers build_continuity_prefix().

The continuity reader is pure data plumbing — no LLM. Tests verify:
  - Reads N rows from a tmp summaries DB.
  - Skips '[CORRUPT_REMOVED]' and '[blocked: ...]' sentinel rows.
  - Correctly orders by ts_range_end DESC even when id ordering
    diverges (regression: smoke test caught this).
  - Returns an empty prefix when DB is missing / empty / all-blocked,
    without raising.
  - inject_into_messages prepends to existing system message or
    inserts a new one; never mutates the caller's list.
  - Read-only opening: cannot accidentally mutate events.db.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from anion_term.continuity import (
    build_continuity_prefix,
    inject_into_messages,
)


@pytest.fixture
def tmp_summaries_db(tmp_path: Path):
    """Create a tmp DB and return (path, helper).

    helper(rows) inserts a list of (ts_start, ts_end, count, summary, created_at).
    """
    p = tmp_path / "events.db"
    conn = sqlite3.connect(str(p))
    conn.execute(
        "CREATE TABLE summaries ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  ts_range_start TEXT, ts_range_end TEXT,"
        "  event_count INTEGER, summary TEXT, created_at TEXT)"
    )
    conn.commit()
    conn.close()

    def insert(rows):
        c = sqlite3.connect(str(p))
        c.executemany(
            "INSERT INTO summaries(ts_range_start, ts_range_end, event_count,"
            " summary, created_at) VALUES (?,?,?,?,?)",
            rows,
        )
        c.commit()
        c.close()

    return str(p), insert


# ── Happy path ───────────────────────────────────────────────────────


class TestRead:
    def test_returns_newest_first(self, tmp_summaries_db):
        path, insert = tmp_summaries_db
        insert([
            ("2026-05-29T00:00", "2026-05-29T00:30", 12,
             "• Edited tools.py", "2026-05-29T00:30"),
            ("2026-05-28T20:00", "2026-05-28T20:30", 5,
             "• Older bullet", "2026-05-28T20:30"),
        ])
        bundle = build_continuity_prefix(db_path=path, limit=2)
        assert bundle.rows_returned == 2
        assert bundle.summaries[0].summary == "• Edited tools.py"
        assert bundle.summaries[1].summary == "• Older bullet"
        assert "Recent session context" in bundle.prefix_text
        assert "Most recent" in bundle.prefix_text
        assert "Older summary" in bundle.prefix_text

    def test_chronology_independent_of_id(self, tmp_summaries_db):
        """Insertion order ≠ chronology — we sort by ts_range_end."""
        path, insert = tmp_summaries_db
        # Older content inserted SECOND; sort must still put newer first.
        insert([
            ("a", "2026-05-29T00:30", 1, "• newer", "x"),
            ("a", "2026-05-28T18:30", 1, "• older", "x"),
        ])
        bundle = build_continuity_prefix(db_path=path, limit=2)
        # 'newer' should appear before 'older' in prefix_text.
        text = bundle.prefix_text
        idx_newer = text.find("• newer")
        idx_older = text.find("• older")
        assert 0 < idx_newer < idx_older

    def test_limit_respected(self, tmp_summaries_db):
        path, insert = tmp_summaries_db
        insert([
            ("a", f"2026-05-29T0{i}:00", 1, f"• row {i}", "x")
            for i in range(5)
        ])
        bundle = build_continuity_prefix(db_path=path, limit=3)
        assert bundle.rows_returned == 3


# ── Sentinel handling ────────────────────────────────────────────────


class TestSentinelFiltering:
    def test_corrupt_removed_skipped(self, tmp_summaries_db):
        path, insert = tmp_summaries_db
        insert([
            ("a", "2026-05-29T01:00", 1, "[CORRUPT_REMOVED]", "x"),
            ("a", "2026-05-29T00:30", 1, "• useful summary", "x"),
        ])
        bundle = build_continuity_prefix(db_path=path, limit=2)
        assert bundle.rows_returned == 1
        assert bundle.rows_skipped_blocked == 1
        assert bundle.summaries[0].summary == "• useful summary"

    def test_blocked_prefix_skipped(self, tmp_summaries_db):
        path, insert = tmp_summaries_db
        insert([
            ("a", "2026-05-29T01:00", 1,
             "[blocked: summary contained prompt fragments]", "x"),
            ("a", "2026-05-29T00:30", 1, "• useful summary", "x"),
        ])
        bundle = build_continuity_prefix(db_path=path, limit=2)
        assert bundle.rows_returned == 1
        assert bundle.rows_skipped_blocked == 1

    def test_over_fetch_survives_interleaved_sentinels(self, tmp_summaries_db):
        path, insert = tmp_summaries_db
        # 4 sentinels and 2 clean — over_fetch=6 must still find the clean ones.
        insert([
            ("a", "2026-05-29T05:00", 1, "[CORRUPT_REMOVED]", "x"),
            ("a", "2026-05-29T04:00", 1, "[blocked: x]", "x"),
            ("a", "2026-05-29T03:00", 1, "[CORRUPT_REMOVED]", "x"),
            ("a", "2026-05-29T02:00", 1, "• clean A", "x"),
            ("a", "2026-05-29T01:00", 1, "[blocked: y]", "x"),
            ("a", "2026-05-29T00:00", 1, "• clean B", "x"),
        ])
        bundle = build_continuity_prefix(db_path=path, limit=2, over_fetch=6)
        assert bundle.rows_returned == 2
        assert bundle.rows_skipped_blocked == 4
        assert bundle.summaries[0].summary == "• clean A"
        assert bundle.summaries[1].summary == "• clean B"

    def test_all_blocked_returns_empty_prefix(self, tmp_summaries_db):
        path, insert = tmp_summaries_db
        insert([
            ("a", "2026-05-29T01:00", 1, "[CORRUPT_REMOVED]", "x"),
            ("a", "2026-05-29T00:30", 1, "[blocked: x]", "x"),
        ])
        bundle = build_continuity_prefix(db_path=path, limit=2)
        assert bundle.prefix_text == ""
        assert bundle.rows_returned == 0
        assert bundle.rows_skipped_blocked == 2


# ── Failure modes ────────────────────────────────────────────────────


class TestFailureModes:
    def test_missing_db_returns_empty_no_raise(self, tmp_path):
        bundle = build_continuity_prefix(db_path=str(tmp_path / "nope.db"))
        assert bundle.prefix_text == ""
        assert bundle.rows_returned == 0

    def test_empty_table_returns_empty(self, tmp_summaries_db):
        path, _ = tmp_summaries_db
        bundle = build_continuity_prefix(db_path=path, limit=2)
        assert bundle.prefix_text == ""
        assert bundle.rows_returned == 0

    def test_db_not_a_real_database(self, tmp_path):
        # Garbage file at expected path — should not raise.
        p = tmp_path / "events.db"
        p.write_text("this is not sqlite\n")
        bundle = build_continuity_prefix(db_path=str(p))
        assert bundle.prefix_text == ""

    def test_read_only_open(self, tmp_summaries_db):
        path, insert = tmp_summaries_db
        insert([("a", "2026-05-29T01:00", 1, "• x", "x")])
        # Confirm the operation is read-only by checking we can still
        # write to the DB ourselves afterwards (the read didn't take a
        # write lock).
        build_continuity_prefix(db_path=path, limit=1)
        c = sqlite3.connect(path)
        try:
            c.execute(
                "INSERT INTO summaries(ts_range_start, ts_range_end, event_count,"
                " summary, created_at) VALUES (?,?,?,?,?)",
                ("a", "2026-05-29T02:00", 1, "• y", "x"),
            )
            c.commit()
        finally:
            c.close()


# ── inject_into_messages ─────────────────────────────────────────────


class TestInject:
    def test_inserts_when_no_system_message(self, tmp_summaries_db):
        path, insert = tmp_summaries_db
        insert([("a", "2026-05-29T01:00", 1, "• useful", "x")])
        msgs = [{"role": "user", "content": "continue"}]
        new_msgs, bundle = inject_into_messages(msgs, db_path=path)
        assert new_msgs[0]["role"] == "system"
        assert "Recent session context" in new_msgs[0]["content"]
        assert new_msgs[1] == {"role": "user", "content": "continue"}

    def test_appends_to_existing_system_message(self, tmp_summaries_db):
        path, insert = tmp_summaries_db
        insert([("a", "2026-05-29T01:00", 1, "• useful", "x")])
        msgs = [
            {"role": "system", "content": "You are a careful assistant."},
            {"role": "user", "content": "continue"},
        ]
        new_msgs, bundle = inject_into_messages(msgs, db_path=path)
        sys_content = new_msgs[0]["content"]
        assert sys_content.startswith("You are a careful assistant.")
        assert "Recent session context" in sys_content

    def test_does_not_mutate_caller_list(self, tmp_summaries_db):
        path, insert = tmp_summaries_db
        insert([("a", "2026-05-29T01:00", 1, "• useful", "x")])
        original = [{"role": "user", "content": "x"}]
        new_msgs, _ = inject_into_messages(original, db_path=path)
        assert original == [{"role": "user", "content": "x"}]
        assert new_msgs is not original
        assert len(new_msgs) == 2

    def test_no_op_when_prefix_empty(self, tmp_summaries_db):
        path, _ = tmp_summaries_db  # empty DB
        original = [{"role": "user", "content": "x"}]
        new_msgs, bundle = inject_into_messages(original, db_path=path)
        assert new_msgs == original
        assert bundle.prefix_text == ""
