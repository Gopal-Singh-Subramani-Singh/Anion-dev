"""tests/test_summary_leakage_guard.py — regression test for prompt leakage guard.

Verifies that:
  1. `_summary_has_prompt_leakage` correctly identifies prompt-echoed content.
  2. `_el_store_summary` refuses to persist a leaked summary, replacing it
     with a sentinel string instead.

This guards against the May-2026 incident where 11 stored summaries (rows
519-529 in `~/.anion/context/events.db`) contained the assistant's system
prompt verbatim. The upstream cleaner in anion_ct.`_clean_summary_output`
filters most cases, but this test pins the *last line of defense* in
`_el_store_summary` so the guarantee survives upstream changes.
"""

from __future__ import annotations

import sqlite3
import threading

import pytest
from anion_ct import (
    SUMMARY_LEAKAGE_PHRASES,
    _el_store_summary,
    _summary_has_prompt_leakage,
)

# ── unit-level: classifier ──

class TestLeakageClassifier:
    def test_detects_summarizer_role_phrase(self):
        assert _summary_has_prompt_leakage(
            "• You are a concise activity summarizer. Produce 3-6 bullets..."
        )

    def test_detects_em_dash_variant(self):
        # The original prompt uses an em-dash (3–6); ASCII (3-6) must also trip.
        assert _summary_has_prompt_leakage("Produce 3–6 bullet points please")
        assert _summary_has_prompt_leakage("Produce 3-6 bullet points please")

    def test_detects_dont_quote_variants(self):
        assert _summary_has_prompt_leakage("Don't quote or repeat the raw log")
        assert _summary_has_prompt_leakage("Don\u2019t quote or repeat the raw log")
        assert _summary_has_prompt_leakage("Do not quote or repeat the raw log")

    def test_detects_output_only_bullets(self):
        assert _summary_has_prompt_leakage("Now output only the bullets")

    def test_detects_system_prompt_marker(self):
        assert _summary_has_prompt_leakage("ANION_SYSTEM_PROMPT included here")
        assert _summary_has_prompt_leakage("system prompt: you are...")

    def test_clean_summary_passes(self):
        assert not _summary_has_prompt_leakage(
            "• User edited config.yml in /home/user/proj\n"
            "• Ran pytest twice — first failed, second passed\n"
            "• Started a deploy to staging at 14:32"
        )

    def test_empty_does_not_leak(self):
        assert not _summary_has_prompt_leakage("")
        assert not _summary_has_prompt_leakage(None)  # type: ignore[arg-type]

    def test_phrase_table_is_lowercase(self):
        # The classifier lowercases input then checks substring; phrases
        # must therefore be stored lowercase. Catches accidental edits.
        for p in SUMMARY_LEAKAGE_PHRASES:
            assert p == p.lower(), f"leakage phrase not lowercase: {p!r}"


# ── integration: store path actually blocks ──

class _FakeEventLogger:
    """Minimal EventLogger stand-in for testing _el_store_summary in isolation."""

    def __init__(self, db_path: str):
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS summaries ("
            "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "  ts_range_start TEXT,"
            "  ts_range_end TEXT,"
            "  event_count INTEGER,"
            "  summary TEXT,"
            "  created_at TEXT"
            ")"
        )
        self._conn.commit()

    def fetch_all(self):
        cur = self._conn.cursor()
        cur.execute("SELECT summary FROM summaries ORDER BY id")
        return [row[0] for row in cur.fetchall()]


@pytest.fixture
def fake_logger(tmp_path):
    db = tmp_path / "test_summaries.db"
    yield _FakeEventLogger(str(db))


class TestStoreGuard:
    def test_clean_summary_persists_unchanged(self, fake_logger):
        good = "• Edited X.py\n• Ran tests"
        _el_store_summary(fake_logger, "2026-05-29T00:00:00", "2026-05-29T00:30:00", 12, good)
        stored = fake_logger.fetch_all()
        assert stored == [good]

    def test_leaked_summary_replaced_with_sentinel(self, fake_logger):
        leaked = "• You are a concise activity summarizer. Produce 3-6 bullet points."
        _el_store_summary(fake_logger, "2026-05-29T00:00:00", "2026-05-29T00:30:00", 12, leaked)
        stored = fake_logger.fetch_all()
        assert len(stored) == 1
        assert stored[0] != leaked, "leaked summary was persisted verbatim"
        assert "[blocked" in stored[0].lower()
        # Sentinel itself must not be flagged as leaked (no infinite loop).
        assert not _summary_has_prompt_leakage(stored[0])

    def test_partial_leak_in_otherwise_good_summary_blocks(self, fake_logger):
        # If even one bullet still echoes the prompt, refuse the whole thing.
        # Conservative on purpose; better to lose a tick than store half-leaks.
        mixed = (
            "• Edited config.yml\n"
            "• You are a concise activity summarizer\n"
            "• Ran pytest"
        )
        _el_store_summary(fake_logger, "ts0", "ts1", 5, mixed)
        stored = fake_logger.fetch_all()
        assert len(stored) == 1
        assert "[blocked" in stored[0].lower()

    def test_em_dash_phrase_blocked(self, fake_logger):
        leaked = "Produce 3–6 bullet points about the user's last 50 events"
        _el_store_summary(fake_logger, "ts0", "ts1", 50, leaked)
        stored = fake_logger.fetch_all()
        assert "[blocked" in stored[0].lower()
