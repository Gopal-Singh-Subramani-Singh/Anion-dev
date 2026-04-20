#!/usr/bin/env python3
"""
Anion Phase 10: Semantic UX Integration Layer Tests

Covers all 12 test categories defined in the spec.
"""

import json
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from typing import Any, Dict, List
from unittest.mock import MagicMock, patch

# Add system dir to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from anion_ct import EventLogger
from anion_semantic import SemanticSystem, FileMetadataStore, SemanticRelationshipGraph, SemanticFileEmbeddings, SemanticQueryEngine, FileIdentity
from anion_semantic_ux import SemanticUXEngine, CACHE_TTL_SEC


class MockDBusBridge:
    def __init__(self):
        self.workspaces = {
            1: {
                "id": 1,
                "name": "Test Workspace",
                "entities": [
                    {"entity_id": "/test/file1.txt", "entity_type": "file"},
                    {"entity_id": "/test/file2.py", "entity_type": "file"}
                ]
            }
        }
        self.history = [
            {"event_type": "focus", "entity_id": "/test/file1.txt", "ts": "2023-10-27T10:00:00Z"}
        ]
        
    def get_workspace(self, ws_id: int) -> Dict:
        return self.workspaces.get(ws_id, {})
        
    def get_workspace_history(self, ws_id: int, limit: int = 10) -> List[Dict]:
        return self.history[:limit]


class TestSemanticUX(_TestBase := unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp(prefix="anion_ux_test_")
        self.db_path = os.path.join(self.test_dir, "test.db")
        self.logger = EventLogger(db_path=self.db_path, enable_metrics=False)
        
        self.conn = sqlite3.connect(":memory:", check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._init_db()
        self.lock = threading.RLock()
        
        self.semantic_sys = SemanticSystem(self.conn, self.lock, self.logger)
        self.metadata = self.semantic_sys.metadata
        self.graph = self.semantic_sys.graph
        self.embeddings = self.semantic_sys.embeddings
        self.query = self.semantic_sys.query_engine
        
        self.dbus = MockDBusBridge()
        self.ux_engine = SemanticUXEngine(self.semantic_sys, self.logger, self.dbus)
        
        # Populate test data
        self.f1 = self._create_file("file1.txt", "hello semantic search")
        self.f2 = self._create_file("file2.py", "print('hello semantic')")
        self.f3 = self._create_file("unrelated.png", "binarydata")
        
        # Add to semantic system
        self.metadata.track(self.f1, tags=["text"])
        self.metadata.track(self.f2, tags=["code"])
        self.metadata.track(self.f3, tags=["image"])
        
        f1_id = FileIdentity.file_id(self.f1)
        f2_id = FileIdentity.file_id(self.f2)
        f3_id = FileIdentity.file_id(self.f3)
        
        # Add vectors via mocked phase 3 semantic memory
        class MockMemory:
            def __init__(self, vecs):
                self.vecs = vecs
            def get_all_vectors(self):
                return self.vecs

        vecs = [
            {"source_type": "file", "source_id": self.f1, "vector_json": json.dumps([0.1]*128)},
            {"source_type": "file", "source_id": self.f2, "vector_json": json.dumps([0.11]*128)},
            {"source_type": "file", "source_id": self.f3, "vector_json": json.dumps([-0.9]*128)},
        ]
        self.embeddings._get_memory = lambda: MockMemory(vecs)
        
        # Add relationships
        self.graph.add_relationship(f1_id, "file", str(1), "workspace", "workspace_membership", 1.0)
        self.graph.add_relationship(f2_id, "file", str(1), "workspace", "workspace_membership", 1.0)
        
        # Force graph materialization
        time.sleep(0.1)

    def _init_db(self):
        cur = self.conn.cursor()
        cur.executescript("""
            CREATE TABLE IF NOT EXISTS semantic_file_metadata (
                file_id TEXT PRIMARY KEY,
                canonical_path TEXT UNIQUE,
                tags TEXT,
                summary TEXT,
                last_accessed REAL,
                last_modified REAL,
                linked_workspace_ids TEXT,
                content_hash TEXT,
                status TEXT DEFAULT 'active',
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS semantic_relationships (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                src_file_id TEXT,
                src_type TEXT,
                dst_file_id TEXT,
                dst_type TEXT,
                relation_type TEXT,
                weight REAL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                last_updated DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS semantic_embeddings (
                file_id TEXT PRIMARY KEY,
                vector BLOB,
                chunk_index INTEGER,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event TEXT,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                metadata TEXT
            );
        """)
        self.conn.commit()

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)
        
    def _create_file(self, rel_path: str, content: str = "test") -> str:
        full_path = os.path.join(self.test_dir, rel_path)
        with open(full_path, "w") as f:
            f.write(content)
        return full_path

    # ─── 1. Related File Correctness ───
    def test_related_files_correctness(self):
        res = self.ux_engine.get_related_files(self.f1, 0, k=5)
        self.assertEqual(res["status"], "ok")
        # Should find f2 due to vector similarity
        found_paths = [f["canonical_path"] for f in res["files"]]
        self.assertIn(self.f2, found_paths)
        # Should not include itself
        self.assertNotIn(self.f1, found_paths)

    # ─── 2. Deterministic Ordering ───
    def test_deterministic_ordering(self):
        # Run twice, bypassing cache
        res1 = self.ux_engine.get_related_files(self.f1, 1, k=5)
        self.ux_engine.invalidate_cache()
        res2 = self.ux_engine.get_related_files(self.f1, 1, k=5)
        
        self.assertEqual(res1["status"], "ok")
        self.assertEqual(res2["status"], "ok")
        self.assertEqual([f["file_id"] for f in res1["files"]], [f["file_id"] for f in res2["files"]])

    # ─── 3. Duplicate Prevention ───
    def test_duplicate_prevention(self):
        res = self.ux_engine.get_related_files(self.f1, 1, k=5)
        file_ids = [f["file_id"] for f in res["files"]]
        self.assertEqual(len(file_ids), len(set(file_ids)))

    # ─── 4. Empty State Handling ───
    def test_empty_state_handling(self):
        res = self.ux_engine.get_related_files("/nonexistent/file.txt", 999, k=5)
        self.assertEqual(res["status"], "empty")
        self.assertEqual(res["files"], [])
        self.assertIn("No related files", res["message"])

    # ─── 5. Performance Under Load ───
    def test_performance_under_load(self):
        # Add 100 fake files
        with self.lock:
            cur = self.conn.cursor()
            for i in range(100):
                path = f"/fake/file_{i}.txt"
                fid = FileIdentity.file_id(path)
                cur.execute(
                    "INSERT INTO semantic_file_metadata (file_id, canonical_path, last_modified, tags, summary) VALUES (?, ?, ?, ?, ?)",
                    (fid, path, time.time(), json.dumps(["fake"]), "")
                )
            self.conn.commit()
            
        t0 = time.time()
        res = self.ux_engine.get_related_files(self.f1, 1, k=10)
        t1 = time.time()
        
        self.assertLess(t1 - t0, 5.0) # Should be well under 5s
        self.assertEqual(res["status"], "ok")

    # ─── 6. UI Stability ───
    def test_context_view_stability(self):
        res1 = self.ux_engine.get_context_view(1)
        res2 = self.ux_engine.get_context_view(1)
        self.assertTrue(res2.get("cached", True)) # Second should be cached

    # ─── 7. Assistant + Semantic Integration ───
    def test_assistant_query_routing(self):
        res = self.ux_engine.assistant_query("show_related", {"path": self.f1})
        self.assertEqual(res["status"], "ok")
        self.assertIn("files", res)
        
        res = self.ux_engine.assistant_query("show_context", {"workspace_id": 1})
        self.assertEqual(res["status"], "ok")
        self.assertIn("workspace", res)
        
        res = self.ux_engine.assistant_query("unknown_cmd", {})
        self.assertEqual(res["status"], "error")

    # ─── 8. Caching Behavior ───
    def test_caching_behavior(self):
        # First call
        res1 = self.ux_engine.get_related_files(self.f1, 1)
        self.assertFalse(res1.get("cached", False))
        
        # Second call (cached)
        res2 = self.ux_engine.get_related_files(self.f1, 1)
        self.assertTrue(res2.get("cached", False))
        
        # Invalidate
        self.ux_engine.invalidate_cache(context_path=self.f1)
        
        # Third call (not cached)
        res3 = self.ux_engine.get_related_files(self.f1, 1)
        self.assertFalse(res3.get("cached", False))

    # ─── 9. Timeout Handling ───
    @patch('anion_semantic.SemanticQueryEngine.pivot_search')
    def test_timeout_handling(self, mock_pivot):
        def slow_search(*args, **kwargs):
            time.sleep(0.5)
            raise TimeoutError("Query timed out")
        mock_pivot.side_effect = slow_search
        
        res = self.ux_engine.get_related_files(self.f1, 0)
        # Should gracefully return empty/error instead of crashing
        self.assertIn(res["status"], ("empty", "error"))

    # ─── 10. Error Handling ───
    @patch('anion_semantic.SemanticQueryEngine.contextual_search')
    def test_error_recovery(self, mock_contextual):
        mock_contextual.side_effect = Exception("Simulated DB failure")
        res = self.ux_engine.get_context_view(1)
        # Should return error status, not throw
        self.assertEqual(res["status"], "error")

    # ─── 11. Observability ───
    def test_observability_events(self):
        self.ux_engine.get_related_files(self.f1, 1)
        
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT * FROM events WHERE event='semantic.ui_related_loaded'")
            rows = cur.fetchall()
            
        self.assertGreater(len(rows), 0)
        meta = json.loads(rows[-1]["metadata"])
        self.assertIn("latency_ms", meta)
        self.assertEqual(meta["context_path"], self.f1)

    # ─── 12. Workspace Suggestions ───
    def test_workspace_suggestions(self):
        f4 = self._create_file("file4.py", "print('related')")
        f4_id = FileIdentity.file_id(f4)
        self.metadata.track(f4, tags=["code"])
        
        # Connect f4 to f2 (which is in workspace 1)
        self.graph.add_relationship(f4_id, "file", FileIdentity.file_id(self.f2), "file", "co_usage", 0.9)
        
        res = self.ux_engine.get_workspace_suggestions(1, k=5)
        self.assertEqual(res["status"], "ok")
        # Should suggest f4 since it's connected to f2
        suggested_paths = [f["canonical_path"] for f in res["suggestions"]]
        self.assertIn(f4, suggested_paths)
        # Should not suggest files already in workspace
        self.assertNotIn(self.f1, suggested_paths)


if __name__ == "__main__":
    unittest.main(verbosity=2)
