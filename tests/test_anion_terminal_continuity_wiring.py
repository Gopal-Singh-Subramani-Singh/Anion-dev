"""Tests for the continuity prefix wiring in anion_terminal1.nl_to_command.

These pin the integration commit's behaviour, not the continuity
module's behaviour (that's covered by test_anion_term_continuity.py).
Specifically:

* When events.db has clean summary rows, the assembled prompt
  contains the '--- CONTINUITY ---' header and the summary text.
* When events.db is empty (no rows / DB missing), the assembled
  prompt contains NO continuity header — the legacy prompt shape is
  preserved exactly.
* When the continuity builder raises, nl_to_command still returns a
  prompt without raising — the terminal must keep working.
* The override (_ANION_CONTINUITY_DB_PATH module-level) is honoured
  so users with a non-default DB and tests both work.
"""
from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SYSTEM = REPO_ROOT / "system"
sys.path.insert(0, str(SYSTEM))

import anion_terminal1 as t  # noqa: E402


@pytest.fixture
def tmp_summaries_db(tmp_path: Path):
    """Create a tmp events.db with the same schema continuity reads."""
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


@pytest.fixture
def capture_prompt(monkeypatch):
    """Replace ollama_generate so we can see the prompt nl_to_command built."""
    captured: dict = {}

    def _fake(prompt: str, model: str, *args, **kwargs):
        captured["prompt"] = prompt
        captured["model"] = model
        return "THOUGHT: stub\nACTION: CHAT: stub"

    monkeypatch.setattr(t, "ollama_generate", _fake)
    return captured


@pytest.fixture(autouse=True)
def reset_continuity_overrides(monkeypatch):
    """Each test starts with the production defaults."""
    monkeypatch.setattr(t, "_ANION_CONTINUITY_DB_PATH", None)
    monkeypatch.setattr(t, "_ANION_CONTINUITY_LIMIT", 2)


class TestContinuityInjection:
    def test_summaries_appear_in_prompt(
        self, tmp_summaries_db, capture_prompt, monkeypatch
    ):
        path, insert = tmp_summaries_db
        insert([
            ("2026-05-29T00:00", "2026-05-29T00:30", 12,
             "• Wired continuity into nl_to_command",
             "2026-05-29T00:30"),
            ("2026-05-28T20:00", "2026-05-28T20:30", 5,
             "• Older bullet — should still appear",
             "2026-05-28T20:30"),
        ])
        monkeypatch.setattr(t, "_ANION_CONTINUITY_DB_PATH", path)

        t.nl_to_command("dummy-model", "what was I doing")

        prompt = capture_prompt["prompt"]
        assert "--- CONTINUITY ---" in prompt
        assert "Wired continuity into nl_to_command" in prompt
        assert "Older bullet" in prompt

    def test_newest_appears_first_in_prompt(
        self, tmp_summaries_db, capture_prompt, monkeypatch
    ):
        path, insert = tmp_summaries_db
        # Inserted in reverse chronological-of-content order; the
        # continuity formatter sorts by ts_range_end descending.
        insert([
            ("a", "2026-05-28T18:30", 1, "• OLDER_MARKER", "x"),
            ("a", "2026-05-29T00:30", 1, "• NEWER_MARKER", "x"),
        ])
        monkeypatch.setattr(t, "_ANION_CONTINUITY_DB_PATH", path)

        t.nl_to_command("dummy-model", "continue")

        prompt = capture_prompt["prompt"]
        idx_newer = prompt.find("NEWER_MARKER")
        idx_older = prompt.find("OLDER_MARKER")
        assert 0 < idx_newer < idx_older

    def test_blocked_rows_skipped(
        self, tmp_summaries_db, capture_prompt, monkeypatch
    ):
        path, insert = tmp_summaries_db
        insert([
            ("a", "2026-05-29T00:30", 1, "[CORRUPT_REMOVED]", "x"),
            ("a", "2026-05-29T00:31", 1,
             "[blocked: summary contained prompt fragments]", "x"),
            ("a", "2026-05-29T00:32", 1, "• CLEAN_BULLET", "x"),
        ])
        monkeypatch.setattr(t, "_ANION_CONTINUITY_DB_PATH", path)

        t.nl_to_command("dummy-model", "continue")

        prompt = capture_prompt["prompt"]
        assert "CLEAN_BULLET" in prompt
        assert "CORRUPT_REMOVED" not in prompt
        assert "[blocked" not in prompt


class TestContinuityAbsence:
    def test_empty_db_produces_no_header(
        self, tmp_summaries_db, capture_prompt, monkeypatch
    ):
        path, _ = tmp_summaries_db  # schema present, zero rows
        monkeypatch.setattr(t, "_ANION_CONTINUITY_DB_PATH", path)

        t.nl_to_command("dummy-model", "hello")

        prompt = capture_prompt["prompt"]
        assert "--- CONTINUITY ---" not in prompt
        # The legacy prompt shape is unchanged.
        assert "--- CURRENT REQUEST ---" in prompt
        assert "User: hello" in prompt

    def test_missing_db_produces_no_header(
        self, tmp_path: Path, capture_prompt, monkeypatch
    ):
        # Path that doesn't exist. continuity returns empty bundle.
        bogus = str(tmp_path / "does_not_exist.db")
        assert not os.path.exists(bogus)
        monkeypatch.setattr(t, "_ANION_CONTINUITY_DB_PATH", bogus)

        t.nl_to_command("dummy-model", "hello")
        assert "--- CONTINUITY ---" not in capture_prompt["prompt"]


class TestContinuityResilience:
    def test_broken_builder_does_not_raise(
        self, capture_prompt, monkeypatch
    ):
        """If the continuity builder itself raises, the prompt must
        still be assembled and ollama_generate still called."""
        def _boom(*args, **kwargs):
            raise RuntimeError("simulated continuity failure")

        monkeypatch.setattr(t, "_anion_build_continuity_prefix", _boom)

        # Must not raise.
        result = t.nl_to_command("dummy-model", "hello")
        assert isinstance(result, str)
        prompt = capture_prompt["prompt"]
        assert "--- CONTINUITY ---" not in prompt
        assert "User: hello" in prompt

    def test_unavailable_module_does_not_raise(
        self, capture_prompt, monkeypatch
    ):
        """If anion_term.continuity is unavailable (None sentinel),
        nl_to_command behaves exactly like the pre-wiring version."""
        monkeypatch.setattr(t, "_anion_build_continuity_prefix", None)

        t.nl_to_command("dummy-model", "hi")
        prompt = capture_prompt["prompt"]
        assert "--- CONTINUITY ---" not in prompt
        assert "User: hi" in prompt

    def test_helper_returns_string_when_module_missing(self, monkeypatch):
        """_anion_continuity_prefix must always return a str."""
        monkeypatch.setattr(t, "_anion_build_continuity_prefix", None)
        out = t._anion_continuity_prefix()
        assert isinstance(out, str)
        assert out == ""


class TestContinuityLimit:
    def test_limit_override_honoured(
        self, tmp_summaries_db, capture_prompt, monkeypatch
    ):
        path, insert = tmp_summaries_db
        insert([
            ("a", f"2026-05-29T0{i}:00", 1, f"• ROW_{i}", "x")
            for i in range(5)
        ])
        monkeypatch.setattr(t, "_ANION_CONTINUITY_DB_PATH", path)
        monkeypatch.setattr(t, "_ANION_CONTINUITY_LIMIT", 1)

        t.nl_to_command("dummy-model", "continue")

        prompt = capture_prompt["prompt"]
        # Only the newest row (ROW_4) should appear; ROW_0..ROW_3 must not.
        assert "ROW_4" in prompt
        for i in range(4):
            assert f"ROW_{i}" not in prompt
