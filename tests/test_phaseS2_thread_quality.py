#!/usr/bin/env python3
"""
test_phaseS2_thread_quality.py — Phase S.2: Thread Quality Audit Tests
"""

import os
import sqlite3
import sys
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'system'))

from semantic_threads import SemanticThreadEngine
from semantic_thread_audit import SemanticThreadAudit

class TestSemanticThreadAudit(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self.engine = SemanticThreadEngine(self.conn, self.lock)
        self.audit = SemanticThreadAudit(self.conn, self.lock, self.engine)

    def tearDown(self):
        self.conn.close()

    def test_schema_created(self):
        cur = self.conn.cursor()
        cur.execute("PRAGMA table_info(semantic_threads)")
        cols = {r["name"] for r in cur.fetchall()}
        self.assertIn("coherence_score", cols)
        self.assertIn("stability_score", cols)
        self.assertIn("usage_score", cols)

    def test_compute_coherence(self):
        files = [
            {"canonical_path": "/src/auth/login.py", "membership_strength": 0.9},
            {"canonical_path": "/src/auth/session.py", "membership_strength": 0.8},
        ]
        score = self.audit.compute_coherence("t1", files)
        self.assertGreater(score, 0.7)
        
        # Weak coherence (single weak file, or diverse directories)
        weak_files = [
            {"canonical_path": "/src/a.py", "membership_strength": 0.1},
            {"canonical_path": "/tests/b.py", "membership_strength": 0.1},
            {"canonical_path": "/docs/c.md", "membership_strength": 0.1},
        ]
        score_weak = self.audit.compute_coherence("t2", weak_files)
        self.assertLess(score_weak, 0.4)

    def test_compute_naming_quality(self):
        good = {"thread_name": "auth-refactor"}
        bad = {"thread_name": "files"}
        self.assertGreater(self.audit.compute_naming_quality(good), 0.5)
        self.assertLess(self.audit.compute_naming_quality(bad), 0.3)

    def test_compute_freshness(self):
        now = time.time()
        recent = {"last_active": now}
        old = {"last_active": now - (10 * 86400)}
        self.assertGreater(self.audit.compute_freshness(recent), 0.9)
        self.assertLess(self.audit.compute_freshness(old), 0.2)

    def test_duplicate_resolution(self):
        now = time.time()
        # Using two distinct initial file sets to bypass _create_thread_from_files exact dedup
        tid1 = self.engine._create_thread_from_files(["f1", "f2"], {"f1": "/a.py", "f2": "/b.py"}, {}, now)
        tid2 = self.engine._create_thread_from_files(["f1", "f3"], {"f1": "/a.py", "f3": "/b.py"}, {}, now)
        
        # Force them to be identical in DB
        with self.lock:
            cur = self.conn.cursor()
            cur.execute("UPDATE thread_file_edges SET file_id='f2' WHERE thread_id=? AND file_id='f3'", (tid2,))
            self.conn.commit()

        self.assertEqual(len(self.engine.list_threads(status="active")), 2)

        # Run audit which should detect and merge duplicates
        self.audit.run_thread_audit()
        
        # Should be merged
        threads = self.engine.list_threads(status="active")
        self.assertEqual(len(threads), 1)

    def test_stale_archival(self):
        now = time.time()
        # Create an old thread that has poor naming and no usage
        tid = self.engine._create_thread_from_files(["f1"], {"f1": "/a.py"}, {}, now - (20 * 86400))
        
        self.audit.run_thread_audit()
        
        t = self.engine.get_thread(tid)
        self.assertEqual(t["status"], "archived")

if __name__ == "__main__":
    unittest.main(verbosity=2)
