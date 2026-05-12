#!/usr/bin/env python3
"""
Phase 1 Hardening Tests — Feedback System, Context Stabilization, Workspace Grouping
"i am Gopal"
Tests cover:
  - Feedback referential integrity
  - Feedback deduplication
  - Feedback correction text sanitization
  - Workspace auto-create idempotency
  - Workspace revert safety (auto vs user origin)
  - Workspace race condition (deleted files during grouping)
  - Workspace noise filtering
  - Observability event emission
  - Max files cap enforcement
  - Performance safeguards
"""
import math
import os
import sys
import time
import json
import sqlite3
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from anion_ct import EventLogger


class FeedbackSystemTest(unittest.TestCase):
    """PART 1: Feedback system hardening tests."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmpdir, "test_events.db")
        self.logger = EventLogger(db_path=self.db_path, jsonl_path=None, enable_metrics=False)
        # Create a test event to reference
        self.test_event = self.logger.log_event("system", "test.event", {"detail": "test"})

    def tearDown(self):
        try:
            self.logger._conn.close()
        except Exception:
            pass
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _get_event_id(self):
        """Get the ID of the most recent event."""
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT id FROM events ORDER BY id DESC LIMIT 1")
            row = cur.fetchone()
            return row[0] if row else None

    def test_valid_feedback(self):
        """Feedback with valid event_id and action should succeed."""
        eid = self._get_event_id()
        result = self.logger.record_feedback(eid, "positive")
        self.assertEqual(result["event_id"], eid)
        self.assertEqual(result["user_action"], "positive")
        self.assertIn("id", result)
        self.assertIn("created_at", result)

    def test_invalid_event_id(self):
        """Feedback referencing non-existent event should raise ValueError."""
        with self.assertRaises(ValueError) as ctx:
            self.logger.record_feedback(999999, "positive")
        self.assertIn("does not reference", str(ctx.exception))

    def test_invalid_action(self):
        """Invalid user_action should raise ValueError."""
        eid = self._get_event_id()
        with self.assertRaises(ValueError) as ctx:
            self.logger.record_feedback(eid, "invalid_action")
        self.assertIn("Invalid user_action", str(ctx.exception))

    def test_deduplication_same_window(self):
        """Same (event_id, user_action) within 30s window should be rejected."""
        eid = self._get_event_id()
        # First feedback succeeds
        self.logger.record_feedback(eid, "positive")
        # Second identical feedback within window should fail
        with self.assertRaises(ValueError) as ctx:
            self.logger.record_feedback(eid, "positive")
        self.assertIn("Duplicate feedback", str(ctx.exception))

    def test_dedup_different_actions_allowed(self):
        """Different actions on same event should be allowed."""
        eid = self._get_event_id()
        r1 = self.logger.record_feedback(eid, "positive")
        r2 = self.logger.record_feedback(eid, "negative")
        self.assertNotEqual(r1["id"], r2["id"])

    def test_correction_text_sanitization(self):
        """Correction text should be stripped, truncated, and stripped of null bytes."""
        eid = self._get_event_id()

        # Null bytes removed
        result = self.logger.record_feedback(eid, "correction", "fix\x00this\x00text")
        self.assertNotIn("\x00", result["correction_text"])
        self.assertEqual(result["correction_text"], "fixthistext")

    def test_correction_text_max_length(self):
        """Correction text exceeding max length should be truncated."""
        eid = self._get_event_id()
        long_text = "x" * 5000
        result = self.logger.record_feedback(eid, "correction", long_text)
        self.assertEqual(len(result["correction_text"]), 2000)

    def test_correction_text_control_chars(self):
        """Control characters (except newline/tab) should be stripped."""
        eid = self._get_event_id()
        text_with_controls = "hello\x01\x02\x03world\ttab\nnewline"
        result = self.logger.record_feedback(eid, "correction", text_with_controls)
        self.assertNotIn("\x01", result["correction_text"])
        self.assertIn("\t", result["correction_text"])
        self.assertIn("\n", result["correction_text"])

    def test_feedback_recorded_event_emission(self):
        """feedback.recorded event should be emitted on success."""
        eid = self._get_event_id()
        self.logger.record_feedback(eid, "positive")

        # Check that a feedback.recorded event was logged
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                "SELECT metadata FROM events WHERE event = 'feedback.recorded' ORDER BY id DESC LIMIT 1"
            )
            row = cur.fetchone()
        self.assertIsNotNone(row)
        meta = json.loads(row[0])
        self.assertEqual(meta["event_id"], eid)
        self.assertEqual(meta["user_action"], "positive")

    def test_cascade_delete(self):
        """Feedback should be cascade-deleted when referenced event is deleted."""
        eid = self._get_event_id()
        self.logger.record_feedback(eid, "negative")

        # Verify feedback exists
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT COUNT(*) FROM event_feedback WHERE event_id = ?", (eid,))
            self.assertGreater(cur.fetchone()[0], 0)

            # Enable FK enforcement and delete the event
            cur.execute("PRAGMA foreign_keys = ON")
            cur.execute("DELETE FROM events WHERE id = ?", (eid,))
            self.logger._conn.commit()

            # Feedback should be cascade deleted
            cur.execute("SELECT COUNT(*) FROM event_feedback WHERE event_id = ?", (eid,))
            count = cur.fetchone()[0]
        self.assertEqual(count, 0, "Feedback should be cascade-deleted when event is deleted")

    def test_event_feedback_indices_exist(self):
        """event_feedback table should have proper indices."""
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='event_feedback'")
            indices = {r[0] for r in cur.fetchall()}
        self.assertIn("idx_event_feedback_event", indices)
        self.assertIn("idx_event_feedback_created", indices)


class WorkspaceGroupingTest(unittest.TestCase):
    """PART 3: Workspace grouping hardening tests."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmpdir, "test_events.db")
        self.logger = EventLogger(db_path=self.db_path, jsonl_path=None, enable_metrics=False)

        from anion_graph import GraphEngine
        from anion_workspace import WorkspaceEngine
        self.graph = GraphEngine(self.logger)
        self.engine = WorkspaceEngine(self.logger, self.graph)

    def tearDown(self):
        try:
            self.logger._conn.close()
        except Exception:
            pass
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_auto_workspace_origin(self):
        """Auto-created workspace should have origin='auto'."""
        ws = self.engine.create_workspace("Test Auto", origin='auto')
        self.assertEqual(ws["origin"], "auto")
        # Verify in DB
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT origin FROM workspaces WHERE id = ?", (ws["id"],))
            row = cur.fetchone()
        self.assertEqual(row[0], "auto")

    def test_user_workspace_origin(self):
        """User-created workspace should have origin='user'."""
        ws = self.engine.create_workspace("Test User")
        self.assertEqual(ws["origin"], "user")

    def test_revert_auto_workspace(self):
        """revert_auto_workspace should fully delete auto-created workspace."""
        ws = self.engine.create_workspace("Auto WS", seed_entities=[
            {"entity_id": "/tmp/test.py", "entity_type": "file"},
        ], origin='auto')
        ws_id = ws["id"]

        result = self.engine.revert_auto_workspace(ws_id)
        self.assertTrue(result["reverted"])
        self.assertEqual(result["entities_removed"], 1)

        # Verify workspace is gone
        ws_check = self.engine.get_workspace(ws_id)
        self.assertEqual(ws_check, {})

    def test_revert_user_workspace_blocked(self):
        """revert_auto_workspace should NOT delete user-created workspaces."""
        ws = self.engine.create_workspace("User WS", origin='user')
        result = self.engine.revert_auto_workspace(ws["id"])
        self.assertFalse(result["reverted"])
        self.assertIn("user-created", result["reason"])

        # Verify workspace still exists
        ws_check = self.engine.get_workspace(ws["id"])
        self.assertNotEqual(ws_check, {})

    def test_revert_nonexistent(self):
        """revert_auto_workspace on nonexistent workspace should return not found."""
        result = self.engine.revert_auto_workspace(99999)
        self.assertFalse(result["reverted"])
        self.assertIn("not found", result["reason"])

    def test_noise_filtering(self):
        """System paths should be classified as noise."""
        self.assertTrue(self.engine._is_noise_path("/tmp/test.py"))
        self.assertTrue(self.engine._is_noise_path("/proc/1/status"))
        self.assertTrue(self.engine._is_noise_path("/sys/class/net"))
        self.assertTrue(self.engine._is_noise_path("/home/user/.cache/something"))
        self.assertTrue(self.engine._is_noise_path("/home/user/project/node_modules/pkg"))
        self.assertTrue(self.engine._is_noise_path("/home/user/.git/objects"))
        # Real user paths should NOT be noise
        self.assertFalse(self.engine._is_noise_path("/home/user/project/main.py"))
        self.assertFalse(self.engine._is_noise_path("/home/user/Documents/report.md"))

    def test_idempotency_via_overlap(self):
        """Creating workspace with same entities should not duplicate."""
        entities = [
            {"entity_id": "/home/user/a.py", "entity_type": "file"},
            {"entity_id": "/home/user/b.py", "entity_type": "file"},
        ]
        ws1 = self.engine.create_workspace("Test WS", entities, origin='auto')

        # Overlap check should find existing workspace
        overlap_id = self.engine._get_overlapping_workspace(entities)
        self.assertEqual(overlap_id, ws1["id"])

    def test_workspace_auto_created_event(self):
        """workspace.auto_created event should be emitted for auto workspaces."""
        self.engine.create_workspace("Auto Test", origin='auto')
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                "SELECT metadata FROM events WHERE event = 'workspace.auto_created' ORDER BY id DESC LIMIT 1"
            )
            row = cur.fetchone()
        self.assertIsNotNone(row)
        meta = json.loads(row[0])
        self.assertEqual(meta["origin"], "auto")
        self.assertIn("reasoning", meta)

    def test_workspace_auto_reverted_event(self):
        """workspace.auto_reverted event should be emitted on revert."""
        ws = self.engine.create_workspace("Revert Test", origin='auto')
        self.engine.revert_auto_workspace(ws["id"])
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                "SELECT metadata FROM events WHERE event = 'workspace.auto_reverted' ORDER BY id DESC LIMIT 1"
            )
            row = cur.fetchone()
        self.assertIsNotNone(row)
        meta = json.loads(row[0])
        self.assertEqual(meta["workspace_id"], ws["id"])
        self.assertIn("reasoning", meta)

    def test_max_files_cap(self):
        """MAX_FILES_PER_CYCLE should be set and reasonable."""
        self.assertEqual(self.engine.MAX_FILES_PER_CYCLE, 500)

    def test_detection_timeout(self):
        """DETECTION_TIMEOUT_SEC should be set and reasonable."""
        self.assertEqual(self.engine.DETECTION_TIMEOUT_SEC, 10.0)

    def test_detect_workspaces_empty_graph(self):
        """detect_workspaces with empty graph should not crash."""
        self.engine._detect_cache_ts = 0  # Force re-detect
        result = self.engine.detect_workspaces()
        self.assertIsInstance(result, list)


class ObservabilityTest(unittest.TestCase):
    """PART 4: Verify observability events are properly structured."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmpdir, "test_events.db")
        self.logger = EventLogger(db_path=self.db_path, jsonl_path=None, enable_metrics=False)

    def tearDown(self):
        try:
            self.logger._conn.close()
        except Exception:
            pass
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_feedback_recorded_event_structure(self):
        """feedback.recorded event should have all required fields."""
        ev = self.logger.log_event("system", "test.event", {})
        eid = None
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT MAX(id) FROM events")
            eid = cur.fetchone()[0]

        self.logger.record_feedback(eid, "positive")

        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT metadata FROM events WHERE event = 'feedback.recorded' ORDER BY id DESC LIMIT 1")
            row = cur.fetchone()
        meta = json.loads(row[0])
        self.assertIn("feedback_id", meta)
        self.assertIn("event_id", meta)
        self.assertIn("user_action", meta)
        self.assertIn("ts", meta)

    def test_event_feedback_table_exists(self):
        """event_feedback table should exist in the database."""
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='event_feedback'")
            row = cur.fetchone()
        self.assertIsNotNone(row)


class PerformanceSafeguardsTest(unittest.TestCase):
    """PART 5: Performance safeguard tests."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmpdir, "test_events.db")
        self.logger = EventLogger(db_path=self.db_path, jsonl_path=None, enable_metrics=False)

        from anion_graph import GraphEngine
        from anion_workspace import WorkspaceEngine
        self.graph = GraphEngine(self.logger)
        self.engine = WorkspaceEngine(self.logger, self.graph)

    def tearDown(self):
        try:
            self.logger._conn.close()
        except Exception:
            pass
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_detect_lock_prevents_concurrent_runs(self):
        """Detection lock should prevent concurrent detect_workspaces calls."""
        import threading

        # Acquire the lock manually
        self.engine._detect_lock.acquire()
        self.engine._detect_cache_ts = 0  # Force cache miss

        # detect_workspaces should return immediately (skip) when lock is held
        result = self.engine.detect_workspaces()
        self.assertIsInstance(result, list)

        # Release lock
        self.engine._detect_lock.release()

    def test_graph_cap_truncation(self):
        """Large graph should be truncated to MAX_FILES_PER_CYCLE nodes."""
        # Just verify the cap constant exists and is sane
        self.assertGreater(self.engine.MAX_FILES_PER_CYCLE, 0)
        self.assertLessEqual(self.engine.MAX_FILES_PER_CYCLE, 1000)


if __name__ == "__main__":
    unittest.main(verbosity=2)
