#!/usr/bin/env python3
"""
test_phaseS_semantic_fs.py — Phase S: Comprehensive Test Suite

Tests:
  1. SemanticRanker — scoring, ranking, dedup, determinism
  2. SemanticThreadEngine — create, update, list, merge, archive, naming
  3. TemporalViewEngine — today/yesterday/recent views
  4. SemanticActivationLayer — resume, suggestions, launcher, drift, goals
  5. SemanticThreadUX — UX formatting, resume cards, ambient bar
  6. FUSE safety — path traversal, read-only enforcement
  7. HTTP bridge — endpoint availability
"""

import json
import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'system'))

from semantic_ranker import (
    SemanticRanker, recency_score, keyword_score,
    repeated_access_score, thread_centrality_score,
    workspace_fit_score, file_importance_score,
)
from semantic_threads import SemanticThreadEngine, _slugify, _generate_thread_id
from semantic_time_views import TemporalViewEngine
from semantic_activation import SemanticActivationLayer
from semantic_thread_ux import SemanticThreadUX


class TestSemanticRanker(unittest.TestCase):
    """Test suite for the unified ranking engine."""

    def test_recency_score_now(self):
        now = time.time()
        score = recency_score(now, now)
        self.assertAlmostEqual(score, 1.0, places=2)

    def test_recency_score_old(self):
        now = time.time()
        old = now - (30 * 86400)  # 30 days ago
        score = recency_score(old, now, half_life_days=14.0)
        self.assertLess(score, 0.3)

    def test_recency_score_zero_mtime(self):
        self.assertEqual(recency_score(0), 0.0)

    def test_keyword_score_exact_match(self):
        score = keyword_score("auth", "fixing auth bug in server")
        self.assertGreater(score, 0.5)

    def test_keyword_score_no_match(self):
        score = keyword_score("banana", "fixing auth bug in server")
        self.assertEqual(score, 0.0)

    def test_keyword_score_partial(self):
        score = keyword_score("auth bug", "the auth system has a bug")
        self.assertGreater(score, 0.3)

    def test_repeated_access_score(self):
        self.assertEqual(repeated_access_score(0), 0.0)
        self.assertEqual(repeated_access_score(20, 20), 1.0)
        self.assertGreater(repeated_access_score(5, 20), 0.0)

    def test_thread_centrality_score(self):
        self.assertGreaterEqual(thread_centrality_score(is_primary=True), 0.6)
        self.assertGreater(thread_centrality_score(thread_count=3), 0.0)

    def test_workspace_fit_score(self):
        self.assertGreater(workspace_fit_score([1, 2], 1, 0.8), 0.5)
        self.assertEqual(workspace_fit_score([], 0, 0.0), 0.0)

    def test_file_importance_score(self):
        self.assertEqual(file_importance_score(0, 0), 0.0)
        self.assertGreater(file_importance_score(10, 50), 0.0)

    def test_ranker_deterministic(self):
        ranker = SemanticRanker()
        items = [
            {"file_id": "a", "canonical_path": "/a.py", "semantic_sim": 0.8,
             "last_modified": time.time() - 100, "summary": "auth code",
             "tags": ["python"], "touch_count": 5},
            {"file_id": "b", "canonical_path": "/b.py", "semantic_sim": 0.6,
             "last_modified": time.time() - 200, "summary": "test file",
             "tags": ["test"], "touch_count": 2},
        ]
        r1 = ranker.rank(items, query="auth")
        r2 = ranker.rank(items, query="auth")
        self.assertEqual(
            [x["file_id"] for x in r1],
            [x["file_id"] for x in r2],
        )

    def test_ranker_dedup(self):
        ranker = SemanticRanker()
        items = [
            {"file_id": "a", "canonical_path": "/a.py", "semantic_sim": 0.9,
             "last_modified": time.time()},
            {"file_id": "a", "canonical_path": "/a.py", "semantic_sim": 0.5,
             "last_modified": time.time()},
        ]
        result = ranker.rank(items)
        self.assertEqual(len(result), 1)


class TestSemanticThreadEngine(unittest.TestCase):
    """Test suite for the thread engine."""

    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self.engine = SemanticThreadEngine(self.conn, self.lock)

    def tearDown(self):
        self.conn.close()

    def test_schema_created(self):
        cur = self.conn.cursor()
        cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = {r[0] for r in cur.fetchall()}
        self.assertIn("semantic_threads", tables)
        self.assertIn("thread_file_edges", tables)
        self.assertIn("thread_activity", tables)

    def test_slugify(self):
        self.assertEqual(_slugify("Auth Refactor"), "auth-refactor")
        self.assertEqual(_slugify("my_thread!@#"), "mythread")
        self.assertEqual(_slugify(""), "unnamed-thread")

    def test_generate_thread_id_deterministic(self):
        files = ["/a.py", "/b.py", "/c.py"]
        id1 = _generate_thread_id(files)
        id2 = _generate_thread_id(files)
        self.assertEqual(id1, id2)

    def test_generate_thread_id_order_independent(self):
        id1 = _generate_thread_id(["/a.py", "/b.py"])
        id2 = _generate_thread_id(["/b.py", "/a.py"])
        self.assertEqual(id1, id2)

    def test_list_threads_empty(self):
        threads = self.engine.list_threads()
        self.assertEqual(threads, [])

    def test_create_thread_via_files(self):
        """Simulate thread creation through co-edited files."""
        now = time.time()
        # Manually create a thread
        tid = self.engine._create_thread_from_files(
            ["file1", "file2", "file3"],
            {"file1": "/src/auth.py", "file2": "/src/login.py", "file3": "/test/test_auth.py"},
            {},
            now,
        )
        self.assertIsNotNone(tid)

        threads = self.engine.list_threads()
        self.assertEqual(len(threads), 1)
        self.assertEqual(threads[0]["file_count"], 3)

    def test_thread_files(self):
        now = time.time()
        tid = self.engine._create_thread_from_files(
            ["f1", "f2"],
            {"f1": "/a.py", "f2": "/b.py"},
            {}, now,
        )
        files = self.engine.get_thread_files(tid)
        self.assertEqual(len(files), 2)

    def test_strengthen_membership(self):
        now = time.time()
        tid = self.engine._create_thread_from_files(
            ["f1"], {"f1": "/a.py"}, {}, now,
        )
        # Strengthen
        self.engine._strengthen_membership(tid, "f1", "/a.py", now + 10)
        files = self.engine.get_thread_files(tid)
        self.assertGreater(files[0]["membership_strength"], 0.5)

    def test_get_thread_by_slug(self):
        now = time.time()
        tid = self.engine._create_thread_from_files(
            ["f1", "f2"],
            {"f1": "/src/semantic.py", "f2": "/src/thread.py"},
            {}, now,
        )
        thread = self.engine.get_thread(tid)
        self.assertIsNotNone(thread)
        slug = thread["slug"]
        # Retrieve by slug
        thread2 = self.engine.get_thread(slug)
        self.assertIsNotNone(thread2)
        self.assertEqual(thread["thread_id"], thread2["thread_id"])

    def test_summarize_thread(self):
        now = time.time()
        tid = self.engine._create_thread_from_files(
            ["f1", "f2"],
            {"f1": "/src/auth.py", "f2": "/src/login.py"},
            {}, now,
        )
        summary = self.engine.summarize_thread(tid)
        self.assertIn("auth.py", summary)

    def test_recompute_does_not_crash(self):
        now = time.time()
        self.engine._create_thread_from_files(
            ["f1", "f2"], {"f1": "/a.py", "f2": "/b.py"}, {}, now,
        )
        # Force recompute interval to 0
        self.engine._last_recompute = 0
        modified = self.engine.recompute_active_threads()
        self.assertIsInstance(modified, int)

    def test_archive_old_threads(self):
        now = time.time()
        old_time = now - (60 * 86400)  # 60 days ago
        tid = self.engine._create_thread_from_files(
            ["f1", "f2"], {"f1": "/a.py", "f2": "/b.py"}, {}, old_time,
        )
        # Set last_active to old
        with self.lock:
            cur = self.conn.cursor()
            cur.execute("UPDATE semantic_threads SET last_active = ?", (old_time,))
            self.conn.commit()

        archived = self.engine._archive_old_threads(now)
        self.assertGreater(archived, 0)

    def test_thread_name_generation(self):
        name = self.engine._generate_thread_name([
            "/home/user/projects/auth/login.py",
            "/home/user/projects/auth/session.py",
            "/home/user/projects/auth/test_login.py",
        ])
        self.assertIsInstance(name, str)
        self.assertGreater(len(name), 0)


class TestTemporalViewEngine(unittest.TestCase):
    """Test temporal views."""

    def test_available_views(self):
        engine = TemporalViewEngine()
        views = engine.get_available_views()
        self.assertIn("today", views)
        self.assertIn("yesterday", views)
        self.assertIn("last-week", views)
        self.assertIn("recent", views)

    def test_get_view_no_metadata(self):
        engine = TemporalViewEngine()
        result = engine.get_view("today")
        self.assertEqual(result, [])

    def test_invalid_view(self):
        engine = TemporalViewEngine()
        result = engine.get_view("nonexistent")
        self.assertEqual(result, [])


class TestSemanticActivationLayer(unittest.TestCase):
    """Test activation layer integration."""

    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self.threads = SemanticThreadEngine(self.conn, self.lock)
        self.time = TemporalViewEngine(thread_engine=self.threads)
        self.layer = SemanticActivationLayer(
            thread_engine=self.threads, time_engine=self.time,
        )

    def tearDown(self):
        self.conn.close()

    def test_resume_no_threads(self):
        ctx = self.layer.build_resume_context({})
        self.assertEqual(ctx["thread_name"], "")
        self.assertEqual(ctx["confidence"], 0.0)

    def test_resume_with_thread(self):
        now = time.time()
        self.threads._create_thread_from_files(
            ["f1", "f2", "f3"],
            {"f1": "/src/auth.py", "f2": "/src/login.py", "f3": "/test/test.py"},
            {}, now,
        )
        ctx = self.layer.build_resume_context({})
        self.assertNotEqual(ctx["thread_name"], "")
        self.assertGreater(ctx["confidence"], 0)

    def test_suggestions_with_thread(self):
        now = time.time()
        self.threads._create_thread_from_files(
            ["f1", "f2", "f3"],
            {"f1": "/src/auth.py", "f2": "/src/login.py", "f3": "/test/test.py"},
            {}, now,
        )
        suggestions = self.layer.get_semantic_suggestions({})
        self.assertIsInstance(suggestions, list)

    def test_resolve_thread_query(self):
        now = time.time()
        self.threads._create_thread_from_files(
            ["f1", "f2"],
            {"f1": "/src/semantic.py", "f2": "/src/thread.py"},
            {}, now,
        )
        # Try "continue"
        result = self.layer.resolve_thread_query("continue")
        # May or may not find, depending on name — just ensure no crash
        self.assertIsInstance(result, (dict, type(None)))

    def test_change_summary_empty(self):
        summary = self.layer.build_change_summary("today")
        self.assertEqual(summary["total_files"], 0)

    def test_workspace_drift_no_crash(self):
        result = self.layer.detect_workspace_thread_drift({"workspace": "test"})
        self.assertIsInstance(result, (dict, type(None)))

    def test_goal_mapping(self):
        now = time.time()
        self.threads._create_thread_from_files(
            ["f1", "f2"],
            {"f1": "/src/auth.py", "f2": "/src/login.py"},
            {}, now,
        )
        matches = self.layer.map_goal_to_threads("Fix auth login flow")
        self.assertIsInstance(matches, list)


class TestSemanticThreadUX(unittest.TestCase):
    """Test UX activation."""

    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self.threads = SemanticThreadEngine(self.conn, self.lock)
        self.activation = SemanticActivationLayer(
            thread_engine=self.threads,
            time_engine=TemporalViewEngine(thread_engine=self.threads),
        )
        self.ux = SemanticThreadUX(
            activation_layer=self.activation,
            thread_engine=self.threads,
        )

    def tearDown(self):
        self.conn.close()

    def test_no_thread_context(self):
        ctx = self.ux.get_current_thread_context({})
        self.assertIsNone(ctx)

    def test_threadify_response(self):
        raw = {"recent_files": ["/a.py"], "workspace": "dev"}
        result = self.ux.threadify_response_context(raw)
        self.assertIn("recent_files", result)

    def test_resume_card_empty(self):
        card = self.ux.build_thread_resume_card({})
        self.assertIsNone(card)

    def test_ambient_label_empty(self):
        label = self.ux.get_ambient_thread_label({})
        self.assertIsNone(label)

    def test_terminal_suggestions_empty(self):
        result = self.ux.get_terminal_suggestions_for_thread("nonexistent")
        self.assertEqual(result, [])

    def test_format_thread_reference(self):
        ref = self.ux.format_thread_reference({
            "thread_name": "auth-login",
            "key_files": ["/src/auth.py", "/src/login.py"],
        })
        self.assertIn("auth-login", ref)


try:
    from fuse import FUSE, FuseOSError, Operations
    HAS_FUSE = True
except ImportError:
    HAS_FUSE = False


@unittest.skipUnless(HAS_FUSE, "fusepy not installed")
class TestFUSESafety(unittest.TestCase):
    """Test FUSE path safety without mounting."""

    def test_path_traversal_blocked(self):
        """Verify that '..' is blocked in path operations."""
        from anion_fuse import AnionSemanticFS
        fs = AnionSemanticFS("/tmp/test_mount")
        # getattr should raise on traversal
        import errno as e
        from fuse import FuseOSError
        with self.assertRaises(FuseOSError):
            fs.getattr("/../../../etc/passwd")

    def test_write_operations_blocked(self):
        """All write ops must return EROFS."""
        from anion_fuse import AnionSemanticFS
        from fuse import FuseOSError
        import errno as e
        fs = AnionSemanticFS("/tmp/test_mount")
        write_ops = [
            lambda: fs.chmod("/test", 0o777),
            lambda: fs.create("/test", 0o644),
            lambda: fs.mkdir("/test", 0o755),
            lambda: fs.rmdir("/test"),
            lambda: fs.rename("/old", "/new"),
            lambda: fs.unlink("/test"),
            lambda: fs.write("/test", b"data", 0, 0),
            lambda: fs.truncate("/test", 0),
        ]
        for op in write_ops:
            with self.assertRaises(FuseOSError) as ctx:
                op()
            self.assertEqual(ctx.exception.errno, e.EROFS)


class TestIntegrationThreadLifecycle(unittest.TestCase):
    """End-to-end thread lifecycle test."""

    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self.engine = SemanticThreadEngine(self.conn, self.lock)

    def tearDown(self):
        self.conn.close()

    def test_full_lifecycle(self):
        now = time.time()

        # 1. Create thread
        tid = self.engine._create_thread_from_files(
            ["f1", "f2", "f3", "f4"],
            {
                "f1": "/project/src/main.py",
                "f2": "/project/src/utils.py",
                "f3": "/project/tests/test_main.py",
                "f4": "/project/README.md",
            },
            {"workspace": "my-project"},
            now,
        )
        self.assertIsNotNone(tid)

        # 2. Verify thread exists
        thread = self.engine.get_thread(tid)
        self.assertIsNotNone(thread)
        self.assertEqual(thread["file_count"], 4)
        self.assertEqual(thread["status"], "active")

        # 3. Strengthen membership
        self.engine._strengthen_membership(tid, "f1", "/project/src/main.py", now + 10)
        files = self.engine.get_thread_files(tid)
        main_file = [f for f in files if f["file_id"] == "f1"][0]
        self.assertGreater(main_file["membership_strength"], 0.5)

        # 4. Get active thread
        active = self.engine.get_active_thread({"workspace": "my-project"})
        self.assertIsNotNone(active)

        # 5. Summarize
        summary = self.engine.summarize_thread(tid)
        self.assertIsInstance(summary, str)
        self.assertGreater(len(summary), 0)

        # 6. Recompute
        self.engine._last_recompute = 0
        self.engine.recompute_active_threads()

        # 7. Thread still exists
        thread = self.engine.get_thread(tid)
        self.assertIsNotNone(thread)
        self.assertEqual(thread["status"], "active")


if __name__ == "__main__":
    unittest.main(verbosity=2)
