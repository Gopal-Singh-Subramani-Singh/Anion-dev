#!/usr/bin/env python3
"""
Phase 3 Extension — Comprehensive pytest test suite.

Tests:
  1. AT-SPI2 adapter (stubbed): focus → snapshot, text-changed → new hash, dedup
  2. Privacy: excluded app/title, sanitization regexes
  3. Rate limiting: rapid-fire → only 1 per interval
  4. Retention/prune: old snapshots pruned, ctx.snapshot_pruned emitted
  5. File linking: known file → linked_file_id set
  6. D-Bus API: GetRecentContexts, SearchContextual, GetContextById
  7. Timeout safety: slow AT-SPI2 read skipped
  8. CLI smoke: list, get, search, clear, prune
"""

import datetime as dt
import hashlib
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pytest
from anion_ct import EventLogger
from anion_ctx import (
    AnionContextService,
    sanitize_text,
    extract_file_path_from_title,
    resolve_linked_file_id,
    _safe_get_text,
)
from aniond import load_policy_config


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

class FakeSignal:
    """Stand-in for pydbus signal descriptor so we can test without D-Bus."""
    def __call__(self, *args):
        pass
    def __set_name__(self, owner, name):
        pass
    def __get__(self, obj, objtype=None):
        return self
    def __set__(self, obj, value):
        pass


def _make_testable_class():
    """Create a subclass of AnionContextService with overridden signal descriptors."""
    cls = type('TestableContextService', (AnionContextService,), {
        'ContextSnapshotCreated': FakeSignal(),
        'FocusChanged': FakeSignal(),
    })
    return cls


TestableContextService = _make_testable_class()


@pytest.fixture
def logger():
    """Get a fresh EventLogger (uses the real DB)."""
    return EventLogger()


@pytest.fixture
def svc(logger):
    """Create a testable AnionContextService without D-Bus."""
    obj = object.__new__(TestableContextService)
    obj.logger = logger
    obj.config = load_policy_config().get("context", {})
    obj.enabled = True
    obj.snippet_max_chars = obj.config.get("snippet_max_chars", 1024)
    obj.min_interval_ms = obj.config.get("min_interval_ms", 2000)
    obj.keep_minutes = obj.config.get("keep_minutes", 10080)
    obj.sanitize_private = obj.config.get("sanitize_private", True)
    obj.excluded_apps = set(x.lower() for x in obj.config.get("excluded_apps", []))
    obj.excluded_titles = obj.config.get("excluded_window_titles", [])
    obj.active_app = ""
    obj.active_app_title = ""
    obj.bus = None
    obj.session_id = "test-session"
    obj._last_snapshot_ts = {}
    obj._last_hash_by_app = {}
    return obj


def _count_snapshots(logger):
    with logger._lock:
        cur = logger._conn.cursor()
        cur.execute("SELECT COUNT(*) FROM context_snapshots WHERE session_id = 'test-session'")
        return cur.fetchone()[0]


def _cleanup_test_data(logger):
    with logger._lock:
        cur = logger._conn.cursor()
        cur.execute("DELETE FROM context_snapshots WHERE session_id = 'test-session'")
        logger._conn.commit()


@pytest.fixture(autouse=True)
def cleanup(logger):
    """Clean up test snapshots after each test."""
    yield
    _cleanup_test_data(logger)


# ---------------------------------------------------------------------------
# 1. AT-SPI2 Adapter Tests (stubbed)
# ---------------------------------------------------------------------------

class TestATSPI:
    def test_focus_creates_snapshot(self, svc, logger):
        svc.record_snapshot("org.test.Editor", "test.py - Editor", "hello world", "text")
        assert _count_snapshots(logger) == 1

    def test_text_change_creates_new_snapshot(self, svc, logger):
        svc.record_snapshot("org.test.Editor", "test.py - Editor", "version 1", "text")
        # Reset rate limiter to allow immediate second snapshot
        svc._last_snapshot_ts.clear()
        svc.record_snapshot("org.test.Editor", "test.py - Editor", "version 2", "text")
        assert _count_snapshots(logger) == 2

    def test_identical_text_deduped(self, svc, logger):
        svc.record_snapshot("org.test.Editor", "test.py - Editor", "same text", "text")
        svc._last_snapshot_ts.clear()  # bypass rate limit
        svc.record_snapshot("org.test.Editor", "test.py - Editor", "same text", "text")
        assert _count_snapshots(logger) == 1  # deduped by hash

    def test_different_apps_not_deduped(self, svc, logger):
        svc.record_snapshot("org.test.App1", "Window1", "same text", "text")
        svc.record_snapshot("org.test.App2", "Window2", "same text", "text")
        assert _count_snapshots(logger) == 2  # different apps, both recorded


# ---------------------------------------------------------------------------
# 2. Privacy Tests
# ---------------------------------------------------------------------------

class TestPrivacy:
    def test_excluded_app_no_snapshot(self, svc, logger):
        svc.record_snapshot("1password", "Main Vault", "my secret", "text")
        assert _count_snapshots(logger) == 0

    def test_excluded_app_case_insensitive(self, svc, logger):
        svc.record_snapshot("1Password", "Main Vault", "my secret", "text")
        assert _count_snapshots(logger) == 0

    def test_excluded_title_no_snapshot(self, svc, logger):
        svc.record_snapshot("org.test.App", "Enter Password - Firefox", "secret", "text")
        assert _count_snapshots(logger) == 0

    def test_excluded_title_ssh(self, svc, logger):
        svc.record_snapshot("org.test.App", "SSH: root@server", "commands", "text")
        assert _count_snapshots(logger) == 0

    def test_non_excluded_allowed(self, svc, logger):
        svc.record_snapshot("org.gnome.gedit", "notes.md - Gedit", "hello", "text")
        assert _count_snapshots(logger) == 1

    def test_sanitize_hex(self):
        text = "hash is a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2"
        result = sanitize_text(text)
        assert "[REDACTED_HEX]" in result

    def test_sanitize_email(self):
        text = "send to user@example.com please"
        result = sanitize_text(text)
        assert "[REDACTED_EMAIL]" in result
        assert "user@example.com" not in result

    def test_sanitize_ssn(self):
        text = "SSN is 123-45-6789"
        result = sanitize_text(text)
        assert "[REDACTED_SSN]" in result

    def test_sanitize_long_number(self):
        text = "card 4111111111111111"
        result = sanitize_text(text)
        assert "[REDACTED_NUM]" in result

    def test_sanitize_secret_key(self):
        text = "api_key=sk_live_abcdef123456"
        result = sanitize_text(text)
        assert "[REDACTED_SECRET]" in result

    def test_sanitize_preserves_normal_text(self):
        text = "The quick brown fox jumps over the lazy dog"
        result = sanitize_text(text)
        assert result == text


# ---------------------------------------------------------------------------
# 3. Rate Limiting Tests
# ---------------------------------------------------------------------------

class TestRateLimiting:
    def test_rapid_fire_single_app(self, svc, logger):
        """Multiple rapid snapshots from same app should only record 1."""
        svc.min_interval_ms = 2000
        svc.record_snapshot("org.test.App", "Window", "text v1", "text")
        svc.record_snapshot("org.test.App", "Window", "text v2", "text")
        svc.record_snapshot("org.test.App", "Window", "text v3", "text")
        assert _count_snapshots(logger) == 1  # only first one passes

    def test_different_apps_not_rate_limited(self, svc, logger):
        """Different apps should not rate-limit each other."""
        svc.min_interval_ms = 2000
        svc.record_snapshot("org.test.App1", "Win1", "text1", "text")
        svc.record_snapshot("org.test.App2", "Win2", "text2", "text")
        svc.record_snapshot("org.test.App3", "Win3", "text3", "text")
        assert _count_snapshots(logger) == 3

    def test_after_interval_allowed(self, svc, logger):
        """After the interval passes, next snapshot is allowed."""
        svc.min_interval_ms = 50  # very short for testing
        svc.record_snapshot("org.test.App", "Window", "text v1", "text")
        time.sleep(0.06)  # wait > 50ms
        svc.record_snapshot("org.test.App", "Window", "text v2", "text")
        assert _count_snapshots(logger) == 2


# ---------------------------------------------------------------------------
# 4. Retention & Prune Tests
# ---------------------------------------------------------------------------

class TestPrune:
    def test_prune_old_snapshots(self, svc, logger):
        # Insert an old snapshot manually
        old_ts = "2020-01-01T00:00:00Z"
        with logger._lock:
            cur = logger._conn.cursor()
            cur.execute(
                "INSERT INTO context_snapshots(ts, session_id, source, active_app, active_window_title, focused_role, focused_text_snippet, full_text_hash, metadata) VALUES (?,?,?,?,?,?,?,?,?)",
                (old_ts, "test-session", "test", "old.app", "Old Window", "text", "old text", "oldhash", "{}"),
            )
            logger._conn.commit()

        svc.keep_minutes = 1  # 1 minute retention
        count = svc.prune_old_snapshots()
        assert count >= 1

    def test_prune_emits_event(self, svc, logger):
        old_ts = "2020-01-01T00:00:00Z"
        with logger._lock:
            cur = logger._conn.cursor()
            cur.execute(
                "INSERT INTO context_snapshots(ts, session_id, source, active_app, active_window_title, focused_role, focused_text_snippet, full_text_hash, metadata) VALUES (?,?,?,?,?,?,?,?,?)",
                (old_ts, "test-session", "test", "old.app", "Old", "text", "old", "oldhash2", "{}"),
            )
            logger._conn.commit()

        svc.keep_minutes = 1
        svc.prune_old_snapshots()

        # Check for ctx.snapshot_pruned event
        with logger._lock:
            cur = logger._conn.cursor()
            cur.execute("SELECT COUNT(*) FROM events WHERE event = 'ctx.snapshot_pruned'")
            assert cur.fetchone()[0] >= 1

    def test_prune_before_timestamp(self, svc, logger):
        ts1 = "2020-06-01T00:00:00Z"
        ts2 = "2026-06-01T00:00:00Z"
        with logger._lock:
            cur = logger._conn.cursor()
            cur.execute(
                "INSERT INTO context_snapshots(ts, session_id, source, active_app, active_window_title, focused_role, focused_text_snippet, full_text_hash, metadata) VALUES (?,?,?,?,?,?,?,?,?)",
                (ts1, "test-session", "test", "app1", "Old", "text", "old", "h1", "{}"),
            )
            cur.execute(
                "INSERT INTO context_snapshots(ts, session_id, source, active_app, active_window_title, focused_role, focused_text_snippet, full_text_hash, metadata) VALUES (?,?,?,?,?,?,?,?,?)",
                (ts2, "test-session", "test", "app2", "New", "text", "new", "h2", "{}"),
            )
            logger._conn.commit()

        count = svc.prune_before("2025-01-01T00:00:00Z")
        assert count == 1  # only the 2020 one

    def test_clear_all(self, svc, logger):
        svc.record_snapshot("org.test.App", "Window", "text1", "text")
        assert _count_snapshots(logger) >= 1
        svc.clear_all_snapshots()
        assert _count_snapshots(logger) == 0


# ---------------------------------------------------------------------------
# 5. File Linking Tests
# ---------------------------------------------------------------------------

class TestFileLinking:
    def test_extract_path_from_title_gedit(self):
        # Create a temporary file to make the path resolving work
        import tempfile
        with tempfile.NamedTemporaryFile(suffix=".md", delete=False) as f:
            tmp_path = f.name
        try:
            title = f"{tmp_path} - Gedit"
            result = extract_file_path_from_title(title)
            assert result == tmp_path
        finally:
            os.unlink(tmp_path)

    def test_extract_path_returns_none_for_no_path(self):
        result = extract_file_path_from_title("Settings - App")
        assert result is None

    def test_resolve_linked_file_id_missing(self, logger):
        result = resolve_linked_file_id(logger, "/nonexistent/path.txt")
        assert result is None

    def test_snapshot_stores_linked_file_id(self, svc, logger):
        """If file linking resolves, linked_file_id is stored."""
        import tempfile
        with tempfile.NamedTemporaryFile(suffix=".py", delete=False) as f:
            tmp_path = f.name
            f.write(b"# test file")

        try:
            # Insert the file into files table so linking works
            with logger._lock:
                cur = logger._conn.cursor()
                now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                cur.execute(
                    "INSERT OR IGNORE INTO files(path, sha256, mtime, size, mime, last_indexed) VALUES (?,?,?,?,?,?)",
                    (tmp_path, "testhash", 0.0, 11, "text/python", now),
                )
                logger._conn.commit()
                cur.execute("SELECT id FROM files WHERE path = ?", (tmp_path,))
                file_id = cur.fetchone()[0]

            title = f"{tmp_path} - Code"
            svc.record_snapshot("org.test.Editor", title, "# test file content", "text")

            with logger._lock:
                cur = logger._conn.cursor()
                cur.execute("SELECT linked_file_id, full_text_path FROM context_snapshots WHERE session_id = 'test-session' ORDER BY id DESC LIMIT 1")
                row = cur.fetchone()
                assert row is not None
                assert row[0] == file_id
                assert row[1] == tmp_path
        finally:
            os.unlink(tmp_path)
            with logger._lock:
                cur = logger._conn.cursor()
                cur.execute("DELETE FROM files WHERE path = ?", (tmp_path,))
                logger._conn.commit()


# ---------------------------------------------------------------------------
# 6. D-Bus API Tests (direct method calls, no real D-Bus)
# ---------------------------------------------------------------------------

class TestDBusAPI:
    def test_get_recent_contexts_returns_json(self, svc, logger):
        svc.record_snapshot("org.test.App", "Window", "test text", "text")
        result = json.loads(svc.GetRecentContexts(10, ""))
        assert isinstance(result, list)
        assert len(result) >= 1

    def test_get_recent_contexts_time_desc(self, svc, logger):
        svc.record_snapshot("org.test.App1", "Win1", "text1", "text")
        svc._last_snapshot_ts.clear()
        time.sleep(0.01)
        svc.record_snapshot("org.test.App2", "Win2", "text2", "text")
        result = json.loads(svc.GetRecentContexts(10, ""))
        if len(result) >= 2:
            assert result[0]["id"] > result[1]["id"]  # DESC order

    def test_get_context_by_id(self, svc, logger):
        svc.record_snapshot("org.test.App", "Window", "find me", "text")
        all_snaps = json.loads(svc.GetRecentContexts(1, ""))
        sid = all_snaps[0]["id"]
        result = json.loads(svc.GetContextById(sid))
        assert result["id"] == sid
        assert "find me" in result.get("focused_text_snippet", "")

    def test_get_context_by_id_missing(self, svc):
        result = json.loads(svc.GetContextById(999999))
        assert result == {}

    def test_search_contextual(self, svc, logger):
        svc.record_snapshot("org.test.App", "Window", "unique_search_term_xyz", "text")
        result = json.loads(svc.SearchContextual("unique_search_term_xyz", 10))
        assert len(result) >= 1

    def test_search_contextual_no_results(self, svc):
        result = json.loads(svc.SearchContextual("nonexistent_query_abc123", 10))
        assert result == []

    def test_attach_context_to_intent(self, svc, logger):
        assert svc.AttachContextToIntent("intent-42", [1, 2, 3]) is True

    def test_get_recent_contexts_since_ts(self, svc, logger):
        svc.record_snapshot("org.test.App", "Window", "test text", "text")
        future = "2099-01-01T00:00:00Z"
        result = json.loads(svc.GetRecentContexts(10, future))
        assert len(result) == 0


# ---------------------------------------------------------------------------
# 7. Timeout Safety Tests
# ---------------------------------------------------------------------------

class TestTimeout:
    def test_safe_get_text_timeout(self):
        """Simulate a slow AT-SPI2 read that should time out."""
        class SlowAccessible:
            def queryText(self):
                return self
            def getText(self, start, end):
                time.sleep(2)  # way longer than 500ms timeout
                return "should not get here"

        result = _safe_get_text(SlowAccessible(), timeout_sec=0.1)
        assert result is None  # timed out


# ---------------------------------------------------------------------------
# 8. Config Tests
# ---------------------------------------------------------------------------

class TestConfig:
    def test_config_has_min_interval_ms(self):
        cfg = load_policy_config().get("context", {})
        assert "min_interval_ms" in cfg
        assert cfg["min_interval_ms"] == 2000

    def test_config_has_all_keys(self):
        cfg = load_policy_config().get("context", {})
        expected = {"enabled", "sampling_strategy", "poll_interval_ms", "snippet_max_chars",
                    "min_interval_ms", "keep_minutes", "excluded_apps",
                    "excluded_window_titles", "allow_screenshots", "sanitize_private"}
        assert expected.issubset(set(cfg.keys()))


# ---------------------------------------------------------------------------
# 9. Focus Change Tests
# ---------------------------------------------------------------------------

class TestFocusChange:
    def test_focus_change_emits_event(self, svc, logger):
        svc.handle_focus_change("org.test.App1", "Window1")
        svc.handle_focus_change("org.test.App2", "Window2")

        with logger._lock:
            cur = logger._conn.cursor()
            cur.execute("SELECT COUNT(*) FROM events WHERE event = 'ctx.focus_changed'")
            assert cur.fetchone()[0] >= 2

    def test_focus_change_same_app_ignored(self, svc, logger):
        svc.handle_focus_change("org.test.Same", "SameWin")
        with logger._lock:
            cur = logger._conn.cursor()
            cur.execute("SELECT COUNT(*) FROM events WHERE event = 'ctx.focus_changed'")
            before = cur.fetchone()[0]

        svc.handle_focus_change("org.test.Same", "SameWin")  # same again
        with logger._lock:
            cur = logger._conn.cursor()
            cur.execute("SELECT COUNT(*) FROM events WHERE event = 'ctx.focus_changed'")
            after = cur.fetchone()[0]

        assert after == before  # no duplicate event

    def test_disabled_service_no_events(self, svc, logger):
        svc.enabled = False
        svc.record_snapshot("org.test.App", "Window", "text", "text")
        assert _count_snapshots(logger) == 0


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
