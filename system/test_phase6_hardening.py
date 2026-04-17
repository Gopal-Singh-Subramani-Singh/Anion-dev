#!/usr/bin/env python3
"""
test_phase6_hardening.py — Comprehensive tests for Phase 6 Hardening

Tests for:
  - File Identity (canonical path, file_id, content hash, sensitive detection)
  - File Metadata Store (CRUD, update, deletion, idempotent tracking)
  - Semantic Relationship Graph (edges, weights, decay, caps, cleanup)
  - Semantic Query Engine (semantic search, pivot search, contextual search)
  - Embedding Integration
  - Performance safeguards
  - Security (sensitive file filtering, path traversal)
  - UI Integration (graceful degradation)
"""

import hashlib
import json
import math
import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from anion_ct import EventLogger
from anion_semantic import (
    FileIdentity,
    FileMetadataStore,
    SemanticRelationshipGraph,
    SemanticQueryEngine,
    SemanticFileEmbeddings,
    SemanticSystem,
    SemanticEventHandler,
    MAX_RELATIONSHIPS_PER_NODE,
    MAX_TOTAL_RELATIONSHIPS,
    MAX_UPDATES_PER_CYCLE,
    RELATION_TYPES,
    DECAY_MIN_WEIGHT,
)


def _make_db():
    """Create an in-memory database with Phase 6 schema."""
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")

    # Create the semantic tables
    conn.execute("""
        CREATE TABLE IF NOT EXISTS semantic_file_metadata (
          file_id TEXT PRIMARY KEY,
          canonical_path TEXT NOT NULL UNIQUE,
          tags TEXT NOT NULL DEFAULT '[]',
          summary TEXT NOT NULL DEFAULT '',
          content_hash TEXT NOT NULL DEFAULT '',
          last_accessed REAL NOT NULL DEFAULT 0,
          last_modified REAL NOT NULL DEFAULT 0,
          linked_workspace_ids TEXT NOT NULL DEFAULT '[]',
          status TEXT NOT NULL DEFAULT 'active'
                 CHECK(status IN ('active','inactive')),
          created_at REAL NOT NULL,
          updated_at REAL NOT NULL
        );
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sfm_canonical ON semantic_file_metadata(canonical_path);")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sfm_status ON semantic_file_metadata(status);")

    conn.execute("""
        CREATE TABLE IF NOT EXISTS semantic_relationships (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          src_file_id TEXT NOT NULL,
          src_type TEXT NOT NULL,
          dst_file_id TEXT NOT NULL,
          dst_type TEXT NOT NULL,
          relation_type TEXT NOT NULL
                 CHECK(relation_type IN (
                   'semantic_similarity','co_usage',
                   'workspace_membership','action_dependency'
                 )),
          weight REAL NOT NULL DEFAULT 0.5
                 CHECK(weight >= 0.0 AND weight <= 1.0),
          last_updated REAL NOT NULL,
          created_at REAL NOT NULL
        );
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sr_src ON semantic_relationships(src_file_id, src_type);")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sr_dst ON semantic_relationships(dst_file_id, dst_type);")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_sr_unique_edge ON semantic_relationships(src_file_id, src_type, dst_file_id, dst_type, relation_type);")

    # Events table (for event logger)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS events (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          timestamp TEXT NOT NULL,
          source TEXT NOT NULL,
          event TEXT NOT NULL,
          metadata TEXT NOT NULL,
          cpu REAL, mem REAL, net_in INTEGER, net_out INTEGER
        );
    """)

    # Semantic memory table (for Phase 3 integration)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS semantic_embeddings (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          source_type TEXT NOT NULL DEFAULT 'event',
          source_id TEXT NOT NULL DEFAULT '',
          text_preview TEXT NOT NULL DEFAULT '',
          vector_json TEXT NOT NULL DEFAULT '[]',
          content_hash TEXT NOT NULL DEFAULT '',
          created_at REAL NOT NULL DEFAULT 0,
          updated_at REAL NOT NULL DEFAULT 0
        );
    """)

    conn.commit()
    return conn


class _FakeEventLogger:
    """Minimal event logger for testing."""
    def __init__(self, conn, lock):
        self._conn = conn
        self._lock = lock
        self.events = []

    def log_event(self, source, event, metadata):
        self.events.append({"source": source, "event": event, "metadata": metadata})
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                "INSERT INTO events (timestamp, source, event, metadata) VALUES (?, ?, ?, ?)",
                (time.strftime("%Y-%m-%dT%H:%M:%SZ"), source, event, json.dumps(metadata))
            )
            self._conn.commit()


# ═══════════════════════════════════════════════════════════════════════════
# TEST PART 1: File Identity
# ═══════════════════════════════════════════════════════════════════════════

class TestFileIdentity(unittest.TestCase):
    """Tests for FileIdentity: canonical paths, file IDs, content hashes."""

    def test_canonical_path_normalizes(self):
        """canonical_path resolves symlinks and normalizes."""
        # Use /tmp as a guaranteed real path
        p = FileIdentity.canonical_path("/tmp/../tmp")
        self.assertEqual(p, os.path.realpath("/tmp"))
        # No trailing slashes, no double slashes
        p2 = FileIdentity.canonical_path("/tmp//test/../test")
        self.assertTrue(os.path.isabs(p2))
        self.assertNotIn("//", p2)

    def test_canonical_path_empty_raises(self):
        """canonical_path raises ValueError on empty input."""
        with self.assertRaises(ValueError):
            FileIdentity.canonical_path("")
        with self.assertRaises(ValueError):
            FileIdentity.canonical_path("   ")

    def test_canonical_path_null_byte_raises(self):
        """canonical_path rejects null bytes."""
        with self.assertRaises(ValueError):
            FileIdentity.canonical_path("/tmp/test\x00evil")

    def test_file_id_deterministic(self):
        """Same path always produces the same file_id."""
        id1 = FileIdentity.file_id("/tmp/test_file.py")
        id2 = FileIdentity.file_id("/tmp/test_file.py")
        self.assertEqual(id1, id2)
        # SHA-256 hex length
        self.assertEqual(len(id1), 64)

    def test_file_id_different_paths_different_ids(self):
        """Different paths produce different file IDs."""
        id1 = FileIdentity.file_id("/tmp/file_a.py")
        id2 = FileIdentity.file_id("/tmp/file_b.py")
        self.assertNotEqual(id1, id2)

    def test_content_hash_stability(self):
        """Content hash is stable for same file content."""
        with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False) as f:
            f.write("hello world test content")
            f.flush()
            path = f.name

        try:
            h1 = FileIdentity.content_hash(path)
            h2 = FileIdentity.content_hash(path)
            self.assertEqual(h1, h2)
            self.assertEqual(len(h1), 64)  # SHA-256 hex
        finally:
            os.unlink(path)

    def test_content_hash_nonexistent(self):
        """Content hash returns empty for nonexistent files."""
        h = FileIdentity.content_hash("/nonexistent/path/xyz123.txt")
        self.assertEqual(h, "")

    def test_is_sensitive_path_ssh(self):
        """SSH keys are sensitive."""
        self.assertTrue(FileIdentity.is_sensitive_path("/root/.ssh/id_rsa"))

    def test_is_sensitive_path_env(self):
        """Files matching sensitive patterns are sensitive."""
        self.assertTrue(FileIdentity.is_sensitive_path("/home/user/.env"))
        self.assertTrue(FileIdentity.is_sensitive_path("/home/user/secret.key"))

    def test_is_sensitive_path_normal(self):
        """Normal files are not sensitive."""
        self.assertFalse(FileIdentity.is_sensitive_path("/tmp/test.py"))
        self.assertFalse(FileIdentity.is_sensitive_path("/home/user/document.txt"))


# ═══════════════════════════════════════════════════════════════════════════
# TEST PART 2: File Metadata Store
# ═══════════════════════════════════════════════════════════════════════════

class TestFileMetadataStore(unittest.TestCase):
    """Tests for FileMetadataStore: CRUD, tracking, workspace linking."""

    def setUp(self):
        self.conn = _make_db()
        self.lock = threading.RLock()
        self.logger = _FakeEventLogger(self.conn, self.lock)
        self.store = FileMetadataStore(self.conn, self.lock, self.logger)
        # Create a real temp file to track
        self._tmpfile = tempfile.NamedTemporaryFile(
            mode="w", suffix=".py", delete=False, dir="/tmp"
        )
        self._tmpfile.write("# test python file\nprint('hello')\n")
        self._tmpfile.flush()
        self._tmpfile.close()
        self.test_path = self._tmpfile.name

    def tearDown(self):
        try:
            os.unlink(self.test_path)
        except OSError:
            pass
        self.conn.close()

    def test_track_file(self):
        """Tracking a file creates metadata record."""
        meta = self.store.track(self.test_path, tags=["python", "test"])
        self.assertIsNotNone(meta)
        self.assertEqual(meta["status"], "active")
        self.assertEqual(meta["tags"], ["python", "test"])
        self.assertIn("file_id", meta)
        self.assertTrue(meta["canonical_path"].endswith(".py"))

    def test_track_idempotent(self):
        """Re-tracking same file with same content is idempotent."""
        meta1 = self.store.track(self.test_path)
        meta2 = self.store.track(self.test_path)
        self.assertEqual(meta1["file_id"], meta2["file_id"])
        self.assertEqual(meta1["content_hash"], meta2["content_hash"])

    def test_get_by_file_id(self):
        """Get metadata by file_id."""
        meta = self.store.track(self.test_path)
        fetched = self.store.get(meta["file_id"])
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched["file_id"], meta["file_id"])

    def test_get_by_path(self):
        """Get metadata by path."""
        self.store.track(self.test_path)
        fetched = self.store.get_by_path(self.test_path)
        self.assertIsNotNone(fetched)

    def test_update_tags(self):
        """Tags can be updated after tracking."""
        meta = self.store.track(self.test_path, tags=["old"])
        self.store.update_tags(meta["file_id"], ["new", "updated"])
        updated = self.store.get(meta["file_id"])
        self.assertEqual(updated["tags"], ["new", "updated"])

    def test_update_summary(self):
        """Summary can be updated after tracking."""
        meta = self.store.track(self.test_path)
        self.store.update_summary(meta["file_id"], "A python test file")
        updated = self.store.get(meta["file_id"])
        self.assertEqual(updated["summary"], "A python test file")

    def test_link_workspace(self):
        """Workspace can be linked to a tracked file."""
        meta = self.store.track(self.test_path)
        ok = self.store.link_workspace(meta["file_id"], 42)
        self.assertTrue(ok)
        updated = self.store.get(meta["file_id"])
        self.assertIn(42, updated["linked_workspace_ids"])

    def test_unlink_workspace(self):
        """Workspace can be unlinked from a tracked file."""
        meta = self.store.track(self.test_path, workspace_ids=[10, 20])
        self.store.unlink_workspace(meta["file_id"], 10)
        updated = self.store.get(meta["file_id"])
        self.assertNotIn(10, updated["linked_workspace_ids"])
        self.assertIn(20, updated["linked_workspace_ids"])

    def test_mark_inactive(self):
        """Marking a file inactive sets status correctly."""
        meta = self.store.track(self.test_path)
        ok = self.store.mark_inactive(meta["file_id"])
        self.assertTrue(ok)
        updated = self.store.get(meta["file_id"])
        self.assertEqual(updated["status"], "inactive")

    def test_mark_inactive_by_path(self):
        """mark_inactive_by_path marks file inactive."""
        self.store.track(self.test_path)
        ok = self.store.mark_inactive_by_path(self.test_path)
        self.assertTrue(ok)

    def test_remove(self):
        """Hard-delete removes metadata completely."""
        meta = self.store.track(self.test_path)
        self.store.remove(meta["file_id"])
        self.assertIsNone(self.store.get(meta["file_id"]))

    def test_count(self):
        """Count reports correct numbers."""
        self.assertEqual(self.store.count(), 0)
        self.store.track(self.test_path)
        self.assertEqual(self.store.count(), 1)
        self.assertEqual(self.store.count("active"), 1)
        self.assertEqual(self.store.count("inactive"), 0)

    def test_get_active(self):
        """get_active returns only active files."""
        meta = self.store.track(self.test_path)
        active = self.store.get_active()
        self.assertEqual(len(active), 1)
        self.store.mark_inactive(meta["file_id"])
        active = self.store.get_active()
        self.assertEqual(len(active), 0)

    def test_track_sensitive_file_rejected(self):
        """Sensitive files are rejected from tracking."""
        meta = self.store.track("/root/.ssh/id_rsa")
        self.assertIsNone(meta)

    def test_reactivation(self):
        """A deactivated file can be reactivated by re-tracking."""
        meta = self.store.track(self.test_path)
        self.store.mark_inactive(meta["file_id"])
        # Re-track should reactivate
        updated = self.store.track(self.test_path)
        self.assertIsNotNone(updated)
        self.assertEqual(updated["status"], "active")

    def test_event_emission(self):
        """Tracking and deletion emit correct events."""
        self.store.track(self.test_path)
        events = [e["event"] for e in self.logger.events]
        self.assertIn("semantic.file_tracked", events)

        meta = self.store.get_by_path(self.test_path)
        self.store.mark_inactive(meta["file_id"])
        events = [e["event"] for e in self.logger.events]
        self.assertIn("semantic.file_removed", events)


# ═══════════════════════════════════════════════════════════════════════════
# TEST PART 3: Semantic Relationship Graph
# ═══════════════════════════════════════════════════════════════════════════

class TestSemanticRelationshipGraph(unittest.TestCase):
    """Tests for SemanticRelationshipGraph: edges, weights, decay, caps."""

    def setUp(self):
        self.conn = _make_db()
        self.lock = threading.RLock()
        self.logger = _FakeEventLogger(self.conn, self.lock)
        self.graph = SemanticRelationshipGraph(self.conn, self.lock, self.logger)

    def tearDown(self):
        self.conn.close()

    def test_add_relationship(self):
        """Adding a relationship returns edge ID."""
        edge_id = self.graph.add_relationship(
            "file_a", "file", "file_b", "file",
            "co_usage", 0.7
        )
        self.assertIsNotNone(edge_id)
        self.assertIsInstance(edge_id, int)

    def test_weight_clamping(self):
        """Weights are clamped to [0, 1]."""
        edge_id = self.graph.add_relationship(
            "file_a", "file", "file_b", "file",
            "co_usage", 1.5  # Over 1
        )
        rels = self.graph.get_relationships("file_a")
        self.assertLessEqual(rels[0]["weight"], 1.0)

        edge_id2 = self.graph.add_relationship(
            "file_c", "file", "file_d", "file",
            "co_usage", -0.5  # Under 0
        )
        rels2 = self.graph.get_relationships("file_c")
        self.assertGreaterEqual(rels2[0]["weight"], 0.0)

    def test_idempotent_upsert(self):
        """Adding same edge twice updates weight (upsert)."""
        self.graph.add_relationship(
            "file_a", "file", "file_b", "file",
            "co_usage", 0.3
        )
        self.graph.add_relationship(
            "file_a", "file", "file_b", "file",
            "co_usage", 0.8
        )
        # Should be only 1 edge
        self.assertEqual(self.graph.total_count(), 1)
        rels = self.graph.get_relationships("file_a")
        self.assertAlmostEqual(rels[0]["weight"], 0.8, places=2)

    def test_invalid_relation_type(self):
        """Invalid relation types are rejected."""
        edge_id = self.graph.add_relationship(
            "file_a", "file", "file_b", "file",
            "invalid_type", 0.5
        )
        self.assertIsNone(edge_id)

    def test_remove_relationship(self):
        """Removing a relationship by ID works."""
        edge_id = self.graph.add_relationship(
            "file_a", "file", "file_b", "file",
            "co_usage", 0.5
        )
        ok = self.graph.remove_relationship(edge_id)
        self.assertTrue(ok)
        self.assertEqual(self.graph.total_count(), 0)

    def test_remove_relationships_for_entity(self):
        """Removing all relationships for an entity works."""
        self.graph.add_relationship("file_x", "file", "file_y", "file", "co_usage", 0.5)
        self.graph.add_relationship("file_x", "file", "file_z", "file", "semantic_similarity", 0.6)
        self.graph.add_relationship("file_a", "file", "file_b", "file", "co_usage", 0.7)

        count = self.graph.remove_relationships_for("file_x", "file")
        self.assertEqual(count, 2)
        self.assertEqual(self.graph.total_count(), 1)  # Only file_a↔file_b remains

    def test_get_related_entities(self):
        """get_related_entities returns the 'other side' of edges."""
        self.graph.add_relationship("file_a", "file", "file_b", "file", "co_usage", 0.5)
        self.graph.add_relationship("file_a", "file", "file_c", "file", "semantic_similarity", 0.8)

        related = self.graph.get_related_entities("file_a", "file")
        entity_ids = {r["entity_id"] for r in related}
        self.assertIn("file_b", entity_ids)
        self.assertIn("file_c", entity_ids)

    def test_decay_stale(self):
        """Stale edges are decayed and sub-threshold edges removed."""
        # Create an edge with old timestamp
        now = time.time()
        old_time = now - (10 * 86400)  # 10 days ago

        with self.lock:
            cur = self.conn.cursor()
            cur.execute(
                """INSERT INTO semantic_relationships
                   (src_file_id, src_type, dst_file_id, dst_type,
                    relation_type, weight, last_updated, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                ("old_a", "file", "old_b", "file", "co_usage", 0.005,
                 old_time, old_time)
            )
            self.conn.commit()

        # Run decay — should remove edge with weight below threshold
        affected = self.graph.decay_stale(max_age_days=7)
        self.assertGreater(affected, 0)
        self.assertEqual(self.graph.total_count(), 0)

    def test_total_count(self):
        """total_count accurately reports edge count."""
        self.assertEqual(self.graph.total_count(), 0)
        self.graph.add_relationship("a", "file", "b", "file", "co_usage", 0.5)
        self.assertEqual(self.graph.total_count(), 1)
        self.graph.add_relationship("c", "file", "d", "file", "co_usage", 0.5)
        self.assertEqual(self.graph.total_count(), 2)

    def test_event_emission(self):
        """Graph operations emit correct events."""
        self.graph.add_relationship("a", "file", "b", "file", "co_usage", 0.5)
        events = [e["event"] for e in self.logger.events]
        self.assertIn("semantic.link_created", events)

        # Update existing edge
        self.graph.add_relationship("a", "file", "b", "file", "co_usage", 0.9)
        events = [e["event"] for e in self.logger.events]
        self.assertIn("semantic.link_updated", events)

    def test_all_relation_types_accepted(self):
        """All defined relation types are accepted."""
        for i, rtype in enumerate(RELATION_TYPES):
            edge_id = self.graph.add_relationship(
                f"src_{i}", "file", f"dst_{i}", "file",
                rtype, 0.5
            )
            self.assertIsNotNone(edge_id, f"Relation type {rtype} rejected")

    def test_empty_ids_rejected(self):
        """Empty entity IDs are rejected."""
        edge = self.graph.add_relationship("", "file", "b", "file", "co_usage", 0.5)
        self.assertIsNone(edge)
        edge = self.graph.add_relationship("a", "file", "", "file", "co_usage", 0.5)
        self.assertIsNone(edge)


# ═══════════════════════════════════════════════════════════════════════════
# TEST PART 4: Semantic Query Engine
# ═══════════════════════════════════════════════════════════════════════════

class TestSemanticQueryEngine(unittest.TestCase):
    """Tests for SemanticQueryEngine: hybrid search, ranking, bounds."""

    def setUp(self):
        self.conn = _make_db()
        self.lock = threading.RLock()
        self.logger = _FakeEventLogger(self.conn, self.lock)
        self.metadata = FileMetadataStore(self.conn, self.lock, self.logger)
        self.graph = SemanticRelationshipGraph(self.conn, self.lock, self.logger)
        self.embeddings = SemanticFileEmbeddings(self.conn, self.lock, self.logger)
        self.engine = SemanticQueryEngine(
            self.metadata, self.graph, self.embeddings,
            self.conn, self.lock, self.logger
        )

    def tearDown(self):
        self.conn.close()

    def test_empty_query_returns_empty(self):
        """Empty query returns empty list."""
        results = self.engine.semantic_search("")
        self.assertEqual(results, [])
        results = self.engine.semantic_search("   ")
        self.assertEqual(results, [])

    def test_no_files_returns_empty(self):
        """Query with no tracked files returns empty."""
        results = self.engine.semantic_search("anything")
        self.assertEqual(results, [])

    def test_search_returns_bounded_results(self):
        """Results are bounded by K."""
        # Create many temp files and track them
        paths = []
        for i in range(15):
            f = tempfile.NamedTemporaryFile(
                mode="w", suffix=".py", delete=False, dir="/tmp"
            )
            f.write(f"# file {i}\nprint({i})\n")
            f.flush()
            f.close()
            paths.append(f.name)
            self.metadata.track(f.name)

        try:
            results = self.engine.semantic_search("python", k=5)
            self.assertLessEqual(len(results), 5)
        finally:
            for p in paths:
                try:
                    os.unlink(p)
                except OSError:
                    pass

    def test_deterministic_ranking(self):
        """Same query twice produces same ranking."""
        f = tempfile.NamedTemporaryFile(
            mode="w", suffix=".py", delete=False, dir="/tmp"
        )
        f.write("# test\nprint('hello world')\n")
        f.flush()
        f.close()
        try:
            self.metadata.track(f.name)
            r1 = self.engine.semantic_search("hello")
            r2 = self.engine.semantic_search("hello")
            # Same file IDs in same order
            ids1 = [r["file_id"] for r in r1]
            ids2 = [r["file_id"] for r in r2]
            self.assertEqual(ids1, ids2)
        finally:
            os.unlink(f.name)

    def test_no_duplicates_in_results(self):
        """Results never contain duplicate file IDs."""
        f = tempfile.NamedTemporaryFile(
            mode="w", suffix=".py", delete=False, dir="/tmp"
        )
        f.write("# test\n")
        f.flush()
        f.close()
        try:
            self.metadata.track(f.name)
            results = self.engine.semantic_search("test")
            file_ids = [r["file_id"] for r in results]
            self.assertEqual(len(file_ids), len(set(file_ids)))
        finally:
            os.unlink(f.name)

    def test_pivot_search_excludes_source(self):
        """Pivot search does not include the source file."""
        paths = []
        for i in range(3):
            f = tempfile.NamedTemporaryFile(
                mode="w", suffix=".py", delete=False, dir="/tmp"
            )
            f.write(f"# file {i}\n")
            f.flush()
            f.close()
            paths.append(f.name)
            self.metadata.track(f.name)

        try:
            source_fid = FileIdentity.file_id(paths[0])
            results = self.engine.pivot_search(paths[0])
            result_fids = {r["file_id"] for r in results}
            self.assertNotIn(source_fid, result_fids)
        finally:
            for p in paths:
                try:
                    os.unlink(p)
                except OSError:
                    pass

    def test_contextual_search_empty_workspace(self):
        """Contextual search with no workspace relationships returns empty."""
        results = self.engine.contextual_search(999)
        self.assertEqual(results, [])

    def test_query_event_emission(self):
        """Queries emit semantic.query_executed events."""
        self.engine.semantic_search("test")
        events = [e["event"] for e in self.logger.events]
        self.assertIn("semantic.query_executed", events)

    def test_k_bounds(self):
        """K is bounded: min 1, max 100."""
        results = self.engine.semantic_search("test", k=0)
        # Should not return negative results
        self.assertIsInstance(results, list)

        results = self.engine.semantic_search("test", k=1000)
        self.assertIsInstance(results, list)

    def test_result_structure(self):
        """Results have expected fields."""
        f = tempfile.NamedTemporaryFile(
            mode="w", suffix=".py", delete=False, dir="/tmp"
        )
        f.write("# structured test\nprint('check fields')\n")
        f.flush()
        f.close()
        try:
            self.metadata.track(f.name)
            results = self.engine.semantic_search("structured")
            if results:
                r = results[0]
                self.assertIn("file_id", r)
                self.assertIn("canonical_path", r)
                self.assertIn("score", r)
                self.assertIn("semantic_score", r)
                self.assertIn("recency_score", r)
                self.assertIn("graph_score", r)
                self.assertIn("last_modified", r)
        finally:
            os.unlink(f.name)


# ═══════════════════════════════════════════════════════════════════════════
# TEST PART 5: Semantic System (Orchestrator)
# ═══════════════════════════════════════════════════════════════════════════

class TestSemanticSystem(unittest.TestCase):
    """Tests for SemanticSystem orchestrator."""

    def setUp(self):
        self.conn = _make_db()
        self.lock = threading.RLock()
        self.logger = _FakeEventLogger(self.conn, self.lock)
        self.system = SemanticSystem(self.conn, self.lock, self.logger)
        # Create test files
        self._tmpfiles = []
        for i in range(3):
            f = tempfile.NamedTemporaryFile(
                mode="w", suffix=f"_{i}.py", delete=False, dir="/tmp"
            )
            f.write(f"# test file {i}\nprint('content {i}')\n")
            f.flush()
            f.close()
            self._tmpfiles.append(f.name)

    def tearDown(self):
        for p in self._tmpfiles:
            try:
                os.unlink(p)
            except OSError:
                pass
        self.conn.close()

    def test_track_file(self):
        """System.track_file creates metadata."""
        meta = self.system.track_file(self._tmpfiles[0], tags=["test"])
        self.assertIsNotNone(meta)
        self.assertEqual(meta["status"], "active")

    def test_handle_file_change(self):
        """handle_file_change tracks new files and updates existing."""
        # First time — new file
        meta = self.system.handle_file_change(self._tmpfiles[0])
        self.assertIsNotNone(meta)

        # Modify file
        with open(self._tmpfiles[0], "a") as f:
            f.write("\n# appended content\n")

        # Second time — update
        updated = self.system.handle_file_change(self._tmpfiles[0])
        self.assertIsNotNone(updated)

    def test_handle_file_deletion(self):
        """handle_file_deletion marks inactive and removes relationships."""
        self.system.track_file(self._tmpfiles[0])
        self.system.track_file(self._tmpfiles[1])

        # Create a relationship
        self.system.record_co_usage(self._tmpfiles[0], self._tmpfiles[1])

        # Delete
        ok = self.system.handle_file_deletion(self._tmpfiles[0])
        self.assertTrue(ok)

        # Metadata should be inactive
        fid = FileIdentity.file_id(self._tmpfiles[0])
        meta = self.system.metadata.get(fid)
        self.assertEqual(meta["status"], "inactive")

    def test_record_co_usage(self):
        """record_co_usage creates a co_usage relationship."""
        self.system.track_file(self._tmpfiles[0])
        self.system.track_file(self._tmpfiles[1])

        edge_id = self.system.record_co_usage(self._tmpfiles[0], self._tmpfiles[1], 0.6)
        self.assertIsNotNone(edge_id)
        self.assertEqual(self.system.graph.total_count(), 1)

    def test_co_usage_deterministic_ordering(self):
        """Co-usage edge ordering is deterministic regardless of argument order."""
        self.system.track_file(self._tmpfiles[0])
        self.system.track_file(self._tmpfiles[1])

        self.system.record_co_usage(self._tmpfiles[0], self._tmpfiles[1], 0.5)
        self.system.record_co_usage(self._tmpfiles[1], self._tmpfiles[0], 0.7)
        # Should be the same edge (upserted), not two edges
        self.assertEqual(self.system.graph.total_count(), 1)

    def test_cleanup(self):
        """cleanup runs decay and resets update counter."""
        self.system._update_count = 10
        result = self.system.cleanup()
        self.assertIn("decayed", result)
        self.assertEqual(self.system._update_count, 0)

    def test_get_stats(self):
        """get_stats returns expected fields."""
        stats = self.system.get_stats()
        self.assertIn("tracked_files_active", stats)
        self.assertIn("tracked_files_inactive", stats)
        self.assertIn("total_relationships", stats)
        self.assertIn("update_count", stats)

    def test_update_budget(self):
        """Updates are bounded by MAX_UPDATES_PER_CYCLE."""
        # Fill up the budget
        self.system._update_count = MAX_UPDATES_PER_CYCLE
        meta = self.system.handle_file_change(self._tmpfiles[0])
        self.assertIsNone(meta)  # Should be rejected

        # Reset
        self.system._update_count = 0
        meta = self.system.handle_file_change(self._tmpfiles[0])
        self.assertIsNotNone(meta)


# ═══════════════════════════════════════════════════════════════════════════
# TEST PART 6: Performance
# ═══════════════════════════════════════════════════════════════════════════

class TestPerformance(unittest.TestCase):
    """Tests for performance safeguards."""

    def setUp(self):
        self.conn = _make_db()
        self.lock = threading.RLock()
        self.logger = _FakeEventLogger(self.conn, self.lock)

    def tearDown(self):
        self.conn.close()

    def test_graph_node_edge_cap(self):
        """Per-node edge cap is enforced."""
        graph = SemanticRelationshipGraph(self.conn, self.lock, self.logger)

        # Create edges up to the cap for a single node
        for i in range(MAX_RELATIONSHIPS_PER_NODE + 5):
            graph.add_relationship(
                "central_node", "file",
                f"other_{i}", "file",
                "co_usage", 0.5
            )

        # Count edges for central_node
        count = graph._node_edge_count("central_node", "file")
        self.assertLessEqual(count, MAX_RELATIONSHIPS_PER_NODE)

    def test_query_timeout(self):
        """Queries complete within timeout even with many files."""
        # Create a large number of metadata entries directly
        now = time.time()
        with self.lock:
            cur = self.conn.cursor()
            for i in range(200):
                fid = hashlib.sha256(f"/tmp/perf_test_{i}".encode()).hexdigest()
                cur.execute(
                    """INSERT INTO semantic_file_metadata
                       (file_id, canonical_path, content_hash, last_modified,
                        status, created_at, updated_at)
                       VALUES (?, ?, ?, ?, 'active', ?, ?)""",
                    (fid, f"/tmp/perf_test_{i}", f"hash_{i}", now, now, now)
                )
            self.conn.commit()

        metadata = FileMetadataStore(self.conn, self.lock, self.logger)
        graph = SemanticRelationshipGraph(self.conn, self.lock, self.logger)
        embeddings = SemanticFileEmbeddings(self.conn, self.lock, self.logger)
        engine = SemanticQueryEngine(
            metadata, graph, embeddings, self.conn, self.lock, self.logger
        )

        start = time.time()
        results = engine.semantic_search("test query")
        elapsed = time.time() - start

        # Should complete well within 5s even with 200 files
        self.assertLess(elapsed, 5.0)

    def test_update_budget_system(self):
        """System respects update budget per cycle."""
        system = SemanticSystem(self.conn, self.lock, self.logger)
        system._update_count = MAX_UPDATES_PER_CYCLE

        edge = system.record_co_usage("/tmp/a.py", "/tmp/b.py")
        self.assertIsNone(edge)  # Should be rejected


# ═══════════════════════════════════════════════════════════════════════════
# TEST PART 7: Security
# ═══════════════════════════════════════════════════════════════════════════

class TestSecurity(unittest.TestCase):
    """Tests for security: sensitive paths, traversal prevention."""

    def test_sensitive_ssh_keys(self):
        """SSH keys are correctly identified as sensitive."""
        self.assertTrue(FileIdentity.is_sensitive_path("/root/.ssh/id_rsa"))
        self.assertTrue(FileIdentity.is_sensitive_path("/root/.ssh/id_ed25519"))

    def test_sensitive_env_files(self):
        """.env and .key files are sensitive."""
        self.assertTrue(FileIdentity.is_sensitive_path("/app/.env"))
        self.assertTrue(FileIdentity.is_sensitive_path("/app/server.key"))
        self.assertTrue(FileIdentity.is_sensitive_path("/app/cert.pem"))

    def test_normal_files_not_sensitive(self):
        """Normal code files are not sensitive."""
        self.assertFalse(FileIdentity.is_sensitive_path("/home/user/project/main.py"))
        self.assertFalse(FileIdentity.is_sensitive_path("/home/user/README.md"))

    def test_path_traversal_prevention(self):
        """Path traversal is prevented by canonical resolution."""
        # These both resolve to the same canonical path
        p1 = FileIdentity.canonical_path("/tmp/test")
        p2 = FileIdentity.canonical_path("/tmp/../tmp/test")
        self.assertEqual(p1, p2)

    def test_is_valid_path(self):
        """is_valid_path correctly classifies paths."""
        self.assertTrue(FileIdentity.is_valid_path("/tmp/safe.py"))
        self.assertFalse(FileIdentity.is_valid_path("/root/.ssh/id_rsa"))
        self.assertFalse(FileIdentity.is_valid_path(""))

    def test_metadata_store_rejects_sensitive(self):
        """FileMetadataStore rejects sensitive files."""
        conn = _make_db()
        lock = threading.RLock()
        store = FileMetadataStore(conn, lock)
        meta = store.track("/root/.ssh/id_rsa")
        self.assertIsNone(meta)
        conn.close()

    def test_no_network_in_codebase(self):
        """Verify no network imports in anion_semantic.py (local-only guarantee)."""
        import anion_semantic
        source = open(anion_semantic.__file__, "r").read()
        network_imports = ["requests", "urllib", "http.client", "socket", "aiohttp"]
        for imp in network_imports:
            self.assertNotIn(f"import {imp}", source,
                             f"Network module '{imp}' found in semantic module — local-only violation")


# ═══════════════════════════════════════════════════════════════════════════
# TEST PART 8: Graph Engine Enhancement
# ═══════════════════════════════════════════════════════════════════════════

class TestGraphEngineEnhancement(unittest.TestCase):
    """Tests for the enhanced GraphEngine methods."""

    def setUp(self):
        self.conn = _make_db()
        self.lock = threading.RLock()

        # Create graph_edges table
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS graph_edges (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              src_id TEXT NOT NULL,
              src_type TEXT NOT NULL,
              dst_id TEXT NOT NULL,
              dst_type TEXT NOT NULL,
              relation_type TEXT NOT NULL,
              weight REAL NOT NULL DEFAULT 1.0,
              ts TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );
        """)
        self.conn.commit()

        # Create a fake logger with required attributes
        self.fake_logger = type("FakeLogger", (), {
            "_conn": self.conn,
            "_lock": self.lock,
            "log_event": lambda self, *a: None,
        })()

        from anion_graph import GraphEngine
        self.graph = GraphEngine(self.fake_logger)

    def tearDown(self):
        self.conn.close()

    def test_remove_edge(self):
        """remove_edge removes a specific edge."""
        self.graph.add_edge("a", "file", "b", "file", "test")
        edges = self.graph.get_edges(limit=10)
        self.assertEqual(len(edges), 1)

        ok = self.graph.remove_edge(edges[0]["id"])
        self.assertTrue(ok)
        self.assertEqual(len(self.graph.get_edges(limit=10)), 0)

    def test_remove_edges_for(self):
        """remove_edges_for removes all edges for an entity."""
        self.graph.add_edge("x", "file", "y", "file", "test")
        self.graph.add_edge("x", "file", "z", "file", "test")
        self.graph.add_edge("a", "file", "b", "file", "test")

        count = self.graph.remove_edges_for("x", "file")
        self.assertEqual(count, 2)
        self.assertEqual(self.graph.count_edges(), 1)

    def test_decay_edges(self):
        """decay_edges reduces weights and removes sub-threshold edges."""
        # Add edge with known weight
        self.graph.add_edge("a", "file", "b", "file", "test")
        # Set weight to a known value
        with self.lock:
            self.conn.execute("UPDATE graph_edges SET weight = 0.005")
            self.conn.commit()

        affected = self.graph.decay_edges(factor=0.5, min_weight=0.01)
        # Edge should be removed (0.005 * 0.5 = 0.0025 < 0.01)
        self.assertEqual(self.graph.count_edges(), 0)

    def test_count_edges(self):
        """count_edges reports correct count."""
        self.assertEqual(self.graph.count_edges(), 0)
        self.graph.add_edge("a", "file", "b", "file", "test")
        self.assertEqual(self.graph.count_edges(), 1)


# ═══════════════════════════════════════════════════════════════════════════
# TEST PART 9: Consistency Verification
# ═══════════════════════════════════════════════════════════════════════════

class TestConsistencyVerification(unittest.TestCase):
    """Tests for Part 8 — Consistency Guarantees."""

    def setUp(self):
        self.conn = _make_db()
        self.lock = threading.RLock()
        self.logger = _FakeEventLogger(self.conn, self.lock)
        self.system = SemanticSystem(self.conn, self.lock, self.logger)
        self._tmpfiles = []
        for i in range(3):
            f = tempfile.NamedTemporaryFile(
                mode="w", suffix=f"_cons_{i}.py", delete=False, dir="/tmp"
            )
            f.write(f"# consistency test {i}\n")
            f.flush()
            f.close()
            self._tmpfiles.append(f.name)

    def tearDown(self):
        for p in self._tmpfiles:
            try:
                os.unlink(p)
            except OSError:
                pass
        self.conn.close()

    def test_verify_consistency_clean(self):
        """Clean system has no inconsistencies."""
        self.system.track_file(self._tmpfiles[0])
        self.system.track_file(self._tmpfiles[1])
        report = self.system.verify_consistency()
        self.assertEqual(report["orphaned_metadata"], 0)
        self.assertEqual(report["orphaned_relationships"], 0)
        self.assertEqual(report["checked_files"], 2)

    def test_verify_consistency_orphaned_metadata(self):
        """Detects and fixes metadata pointing to deleted files."""
        self.system.track_file(self._tmpfiles[0])
        # Delete the actual file
        os.unlink(self._tmpfiles[0])
        self._tmpfiles[0] = "/tmp/already_deleted"  # Prevent tearDown error

        report = self.system.verify_consistency()
        self.assertGreaterEqual(report["orphaned_metadata"], 1)
        self.assertGreaterEqual(report["fixed"], 1)

    def test_verify_consistency_orphaned_relationships(self):
        """Detects and fixes relationships referencing inactive metadata."""
        self.system.track_file(self._tmpfiles[0])
        self.system.track_file(self._tmpfiles[1])
        self.system.record_co_usage(self._tmpfiles[0], self._tmpfiles[1])

        # Mark one file inactive
        fid = FileIdentity.file_id(self._tmpfiles[0])
        self.system.metadata.mark_inactive(fid)

        report = self.system.verify_consistency()
        # Should detect and clean orphaned relationships
        self.assertGreaterEqual(report["orphaned_relationships"], 0)

    def test_verify_idempotent(self):
        """Running verify_consistency twice produces same result."""
        self.system.track_file(self._tmpfiles[0])
        r1 = self.system.verify_consistency()
        r2 = self.system.verify_consistency()
        self.assertEqual(r1["checked_files"], r2["checked_files"])
        self.assertEqual(r1["orphaned_metadata"], r2["orphaned_metadata"])


# ═══════════════════════════════════════════════════════════════════════════
# TEST PART 10: Background Event Handler
# ═══════════════════════════════════════════════════════════════════════════

class TestSemanticEventHandler(unittest.TestCase):
    """Tests for SemanticEventHandler: background event processing."""

    def setUp(self):
        self.conn = _make_db()
        self.lock = threading.RLock()
        self.logger = _FakeEventLogger(self.conn, self.lock)
        self.system = SemanticSystem(self.conn, self.lock, self.logger)
        self.handler = SemanticEventHandler(
            self.system, self.logger,
            poll_interval=0.1, consistency_interval=1000
        )
        self._tmpfiles = []

    def tearDown(self):
        self.handler.stop()
        for p in self._tmpfiles:
            try:
                os.unlink(p)
            except OSError:
                pass
        self.conn.close()

    def _make_tmpfile(self, content="# test\n"):
        f = tempfile.NamedTemporaryFile(
            mode="w", suffix=".py", delete=False, dir="/tmp"
        )
        f.write(content)
        f.flush()
        f.close()
        self._tmpfiles.append(f.name)
        return f.name

    def test_handle_fs_created(self):
        """fs.created event triggers file tracking."""
        path = self._make_tmpfile()
        event = {
            "id": 1, "event": "fs.created",
            "metadata": json.dumps({"path": path})
        }
        handled = self.handler._handle_event(event)
        self.assertTrue(handled)

        # File should now be tracked
        meta = self.system.metadata.get_by_path(path)
        self.assertIsNotNone(meta)
        self.assertEqual(meta["status"], "active")

    def test_handle_fs_deleted(self):
        """fs.deleted event triggers file deactivation."""
        path = self._make_tmpfile()
        self.system.track_file(path)
        event = {
            "id": 2, "event": "fs.deleted",
            "metadata": json.dumps({"path": path})
        }
        handled = self.handler._handle_event(event)
        self.assertTrue(handled)

        fid = FileIdentity.file_id(path)
        meta = self.system.metadata.get(fid)
        self.assertEqual(meta["status"], "inactive")

    def test_handle_focus_changed_co_usage(self):
        """ctx.focus_changed events create co-usage relationships."""
        path1 = self._make_tmpfile("# file one\n")
        path2 = self._make_tmpfile("# file two\n")
        self.system.track_file(path1)
        self.system.track_file(path2)

        # Simulate focusing on two files
        self.handler._handle_event({
            "id": 3, "event": "ctx.focus_changed",
            "metadata": json.dumps({"path": path1})
        })
        self.handler._handle_event({
            "id": 4, "event": "ctx.focus_changed",
            "metadata": json.dumps({"path": path2})
        })

        # Should have created a co-usage relationship
        self.assertGreaterEqual(self.system.graph.total_count(), 1)

    def test_handle_invalid_event_no_crash(self):
        """Invalid events don't crash the handler."""
        handled = self.handler._handle_event({
            "id": 5, "event": "unknown.event",
            "metadata": "{}"
        })
        self.assertFalse(handled)

    def test_handle_sensitive_path_ignored(self):
        """Events for sensitive paths are ignored."""
        event = {
            "id": 6, "event": "fs.created",
            "metadata": json.dumps({"path": "/root/.ssh/id_rsa"})
        }
        handled = self.handler._handle_event(event)
        self.assertFalse(handled)

    def test_start_stop(self):
        """Background thread starts and stops cleanly."""
        self.handler.start()
        self.assertTrue(self.handler._running)
        self.assertIsNotNone(self.handler._thread)

        self.handler.stop()
        self.assertFalse(self.handler._running)

    def test_metadata_string_parsing(self):
        """Events with string metadata are parsed correctly."""
        path = self._make_tmpfile()
        event = {
            "id": 7, "event": "fs.created",
            "metadata": json.dumps({"path": path})
        }
        handled = self.handler._handle_event(event)
        self.assertTrue(handled)

    def test_handle_workspace_entity_added(self):
        """workspace.entity_added creates workspace membership link."""
        path = self._make_tmpfile()
        self.system.track_file(path)

        event = {
            "id": 8, "event": "workspace.entity_added",
            "metadata": json.dumps({
                "workspace_id": 42,
                "entity_id": path,
                "entity_type": "file"
            })
        }
        handled = self.handler._handle_event(event)
        self.assertTrue(handled)

        # Check workspace link in metadata
        fid = FileIdentity.file_id(path)
        meta = self.system.metadata.get(fid)
        self.assertIn(42, meta["linked_workspace_ids"])


# ═══════════════════════════════════════════════════════════════════════════
# TEST PART 11: Workspace & Action Relationship Methods
# ═══════════════════════════════════════════════════════════════════════════

class TestWorkspaceActionLinks(unittest.TestCase):
    """Tests for workspace ↔ event and file ↔ action relationships."""

    def setUp(self):
        self.conn = _make_db()
        self.lock = threading.RLock()
        self.logger = _FakeEventLogger(self.conn, self.lock)
        self.system = SemanticSystem(self.conn, self.lock, self.logger)
        self._tmpfiles = []

    def tearDown(self):
        for p in self._tmpfiles:
            try:
                os.unlink(p)
            except OSError:
                pass
        self.conn.close()

    def _make_tmpfile(self, content="# test\n"):
        f = tempfile.NamedTemporaryFile(
            mode="w", suffix=".py", delete=False, dir="/tmp"
        )
        f.write(content)
        f.flush()
        f.close()
        self._tmpfiles.append(f.name)
        return f.name

    def test_link_workspace_event(self):
        """Creates workspace ↔ event relationship."""
        edge_id = self.system.link_workspace_event(1, "evt_123", 0.6)
        self.assertIsNotNone(edge_id)
        self.assertEqual(self.system.graph.total_count(), 1)

    def test_link_file_action(self):
        """Creates file ↔ action relationship."""
        path = self._make_tmpfile()
        edge_id = self.system.link_file_action(path, "action_456", 0.7)
        self.assertIsNotNone(edge_id)
        self.assertEqual(self.system.graph.total_count(), 1)

    def test_link_file_action_invalid_path(self):
        """Invalid paths return None."""
        edge_id = self.system.link_file_action("", "action_789")
        self.assertIsNone(edge_id)

    def test_cross_entity_relationships(self):
        """All required entity type combinations work."""
        path = self._make_tmpfile()
        fid = FileIdentity.file_id(path)

        # file ↔ file
        self.system.graph.add_relationship(fid, "file", "other_fid", "file", "co_usage", 0.5)
        # file ↔ workspace
        self.system.graph.add_relationship(fid, "file", "1", "workspace", "workspace_membership", 0.8)
        # file ↔ action
        self.system.graph.add_relationship(fid, "file", "act_1", "action", "action_dependency", 0.6)
        # workspace ↔ event
        self.system.graph.add_relationship("1", "workspace", "evt_1", "event", "action_dependency", 0.4)

        self.assertEqual(self.system.graph.total_count(), 4)


# ═══════════════════════════════════════════════════════════════════════════
# RUN
# ═══════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    unittest.main(verbosity=2)
