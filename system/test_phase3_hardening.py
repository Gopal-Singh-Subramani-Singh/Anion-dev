#!/usr/bin/env python3
"""
Phase 3 Hardening Tests — Memory Engine

Comprehensive test suite validating:
  - Semantic Memory: determinism, dedup, source linking, size limits, fallback
  - Procedural Memory: pattern stability, decay, expiry
  - Working Memory: TTL, capacity, LRU eviction
  - Retrieval Engine: hybrid scoring, deterministic ranking, top-K
  - Cache: hit/miss, TTL, invalidation
  - Performance: batch limits, resource safety
  - Security: sensitive paths, local-only, sanitization
"""

import hashlib
import json
import math
import os
import sqlite3
import sys
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from anion_memory_engine import (
    SemanticMemory,
    ProceduralMemory,
    WorkingMemory,
    RetrievalEngine,
    MemoryCache,
    HardenedMemorySystem,
    sanitize_text,
    compute_content_hash,
    deterministic_fallback_embed,
    is_sensitive_path,
    _cosine_sim,
    MAX_TEXT_LENGTH,
    FALLBACK_VECTOR_DIM,
    PATTERN_MIN_OCCURRENCES,
    PATTERN_DECAY_FACTOR,
    PATTERN_EXPIRY_CONFIDENCE,
    W_SEMANTIC,
    W_RECENCY,
    W_PATTERN,
    RETRIEVAL_MAX_K,
    WORKING_MEMORY_MAX_ITEMS,
)


def _make_db():
    """Create a fresh in-memory SQLite database for testing."""
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    lock = threading.RLock()
    return conn, lock


def _seed_workspace_data(conn, lock, num_workspaces=5, files_per_ws=3):
    """Seed workspace_entities table for pattern detection tests."""
    with lock:
        cur = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS workspace_entities (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER NOT NULL,
                entity_id TEXT NOT NULL,
                entity_type TEXT NOT NULL,
                added_at TEXT NOT NULL,
                score REAL DEFAULT 1.0,
                role TEXT DEFAULT 'support_file',
                last_seen_ts TEXT
            )
        """)
        for ws_id in range(1, num_workspaces + 1):
            for fi in range(files_per_ws):
                cur.execute(
                    "INSERT INTO workspace_entities (workspace_id, entity_id, entity_type, added_at) VALUES (?,?,?,?)",
                    (ws_id, f"/home/user/file_{fi}.py", "file", "2026-01-01T00:00:00Z")
                )
        conn.commit()


def _seed_events(conn, lock, events):
    """Seed events table."""
    with lock:
        cur = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source TEXT NOT NULL DEFAULT 'system',
                event TEXT NOT NULL,
                metadata TEXT NOT NULL DEFAULT '{}'
            )
        """)
        for ev in events:
            cur.execute(
                "INSERT INTO events (source, event, metadata) VALUES (?, ?, ?)",
                (ev.get("source", "system"), ev["event"], json.dumps(ev.get("meta", {})))
            )
        conn.commit()


def _seed_workspace_activity(conn, lock, activities):
    """Seed workspace_activity table."""
    with lock:
        cur = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS workspace_activity (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id INTEGER NOT NULL,
                event_type TEXT NOT NULL,
                entity_id TEXT NOT NULL DEFAULT '',
                ts TEXT NOT NULL
            )
        """)
        for act in activities:
            cur.execute(
                "INSERT INTO workspace_activity (workspace_id, event_type, entity_id, ts) VALUES (?,?,?,?)",
                (act["ws_id"], act["event_type"], act.get("entity_id", ""), act.get("ts", "2026-01-01T00:00:00Z"))
            )
        conn.commit()


# ═══════════════════════════════════════════════════════════════════════════
# PART 1: Semantic Memory Tests
# ═══════════════════════════════════════════════════════════════════════════

class SemanticMemoryTest(unittest.TestCase):

    def setUp(self):
        self.conn, self.lock = _make_db()
        self.sem = SemanticMemory(self.conn, self.lock)

    def tearDown(self):
        self.conn.close()

    def test_deterministic_embedding(self):
        """Same input must always produce identical embedding."""
        r1 = self.sem.embed("hello world", "event", "e1")
        self.conn.execute("DELETE FROM semantic_embeddings")
        self.conn.commit()
        r2 = self.sem.embed("hello world", "event", "e2")

        v1 = json.loads(r1["vector_json"])
        v2 = json.loads(r2["vector_json"])
        self.assertEqual(v1, v2)

    def test_deduplication(self):
        """Same content hash must not create duplicate embeddings."""
        self.sem.embed("duplicate text", "event", "e1")
        self.sem.embed("duplicate text", "event", "e2")
        self.assertEqual(self.sem.count(), 1)

    def test_source_linking(self):
        """Embedding must link to source_type and source_id."""
        result = self.sem.embed("test source", "file", "/home/user/test.py")
        self.assertEqual(result["source_type"], "file")
        self.assertEqual(result["source_id"], "/home/user/test.py")

    def test_update_source(self):
        """Updating source content replaces old embedding."""
        self.sem.embed("original text", "file", "f1")
        self.assertEqual(self.sem.count(), 1)

        self.sem.update_source("file", "f1", "updated text")
        self.assertEqual(self.sem.count(), 1)

        emb = self.sem.get_all_vectors()[0]
        self.assertIn("updated", emb["text_preview"])

    def test_size_limit_truncation(self):
        """Text exceeding MAX_TEXT_LENGTH must be truncated, not rejected."""
        huge = "x " * (MAX_TEXT_LENGTH + 100)
        result = self.sem.embed(huge, "event", "big")
        self.assertIsNotNone(result)

    def test_empty_text_skipped(self):
        """Empty text must be skipped."""
        result = self.sem.embed("", "event", "empty")
        self.assertIsNone(result)

    def test_whitespace_only_skipped(self):
        """Whitespace-only text must be skipped."""
        result = self.sem.embed("   \n\t  ", "event", "ws")
        self.assertIsNone(result)

    def test_remove_stale(self):
        """Stale entries can be removed by source."""
        self.sem.embed("text1", "file", "f1")
        self.sem.embed("text2", "file", "f2")
        self.assertEqual(self.sem.count(), 2)

        removed = self.sem.remove_stale("file", "f1")
        self.assertEqual(removed, 1)
        self.assertEqual(self.sem.count(), 1)

    def test_null_chars_removed(self):
        """Null/control characters must be stripped from input."""
        result = self.sem.embed("hello\x00world\x01test", "event", "ctrl")
        self.assertIsNotNone(result)
        self.assertNotIn("\x00", result["text_preview"])

    def test_fallback_vector_dimension(self):
        """Fallback embedder must produce correct dimension."""
        vec = deterministic_fallback_embed("test text")
        self.assertEqual(len(vec), FALLBACK_VECTOR_DIM)

    def test_fallback_determinism(self):
        """Fallback embedder must be deterministic."""
        v1 = deterministic_fallback_embed("same input")
        v2 = deterministic_fallback_embed("same input")
        self.assertEqual(v1, v2)

    def test_fallback_different_inputs(self):
        """Different inputs must produce different fallback vectors."""
        v1 = deterministic_fallback_embed("input one")
        v2 = deterministic_fallback_embed("input two")
        self.assertNotEqual(v1, v2)

    def test_fallback_normalized(self):
        """Fallback vector must be L2-normalized."""
        vec = deterministic_fallback_embed("normalize me")
        norm = math.sqrt(sum(x * x for x in vec))
        self.assertAlmostEqual(norm, 1.0, places=5)

    def test_sensitive_path_blocked(self):
        """Sensitive file paths must not be embedded."""
        result = self.sem.embed("secret data", "file", "/root/.ssh/id_rsa")
        self.assertIsNone(result)

    def test_sensitive_key_file_blocked(self):
        """Key files must not be embedded."""
        self.assertTrue(is_sensitive_path("/home/user/server.pem"))
        self.assertTrue(is_sensitive_path("/home/user/.env"))

    def test_normal_path_allowed(self):
        """Normal file paths should be allowed."""
        self.assertFalse(is_sensitive_path("/home/user/notes.txt"))
        self.assertFalse(is_sensitive_path("/home/user/code.py"))


# ═══════════════════════════════════════════════════════════════════════════
# PART 2: Procedural Memory Tests
# ═══════════════════════════════════════════════════════════════════════════

class ProceduralMemoryTest(unittest.TestCase):

    def setUp(self):
        self.conn, self.lock = _make_db()
        self.proc = ProceduralMemory(self.conn, self.lock)

    def tearDown(self):
        self.conn.close()

    def test_no_patterns_from_empty_data(self):
        """No patterns should be detected from empty event history."""
        _seed_workspace_data(self.conn, self.lock, num_workspaces=0)
        patterns = self.proc.detect_patterns()
        self.assertEqual(len(patterns), 0)

    def test_min_occurrences_enforced(self):
        """Patterns must not be detected below MIN_OCCURRENCES."""
        # Only 2 workspaces (below threshold of 3)
        _seed_workspace_data(self.conn, self.lock, num_workspaces=2, files_per_ws=2)
        patterns = self.proc._detect_file_groups()
        self.assertEqual(len(patterns), 0)

    def test_file_group_detection(self):
        """Frequently co-occurring files must be detected as patterns."""
        # 5 workspaces, each with the same 3 files → strong co-occurrence
        _seed_workspace_data(self.conn, self.lock, num_workspaces=5, files_per_ws=3)
        patterns = self.proc._detect_file_groups()
        self.assertGreater(len(patterns), 0)
        self.assertEqual(patterns[0]["pattern_type"], "file_group")

    def test_deterministic_detection(self):
        """Same event history must produce same patterns."""
        _seed_workspace_data(self.conn, self.lock, num_workspaces=5, files_per_ws=3)
        p1 = self.proc._detect_file_groups()
        p2 = self.proc._detect_file_groups()

        # Same hashes
        hashes1 = sorted([p["pattern_hash"] for p in p1])
        hashes2 = sorted([p["pattern_hash"] for p in p2])
        self.assertEqual(hashes1, hashes2)

    def test_decay_reduces_confidence(self):
        """Decay must reduce pattern confidence."""
        _seed_workspace_data(self.conn, self.lock, num_workspaces=5, files_per_ws=3)
        self.proc._detect_file_groups()

        before = self.proc.get_active_patterns()
        self.assertGreater(len(before), 0)
        original_conf = before[0]["confidence"]

        self.proc.apply_decay()
        after = self.proc.get_active_patterns()
        decayed_conf = after[0]["confidence"]

        self.assertLess(decayed_conf, original_conf)
        self.assertAlmostEqual(decayed_conf, original_conf * PATTERN_DECAY_FACTOR, places=3)

    def test_decay_expires_weak_patterns(self):
        """Patterns decayed below threshold must be marked as expired."""
        _seed_workspace_data(self.conn, self.lock, num_workspaces=5, files_per_ws=3)
        self.proc._detect_file_groups()

        # Manually set very low confidence
        with self.lock:
            cur = self.conn.cursor()
            cur.execute("UPDATE procedural_patterns SET confidence=0.04")
            self.conn.commit()

        self.proc.apply_decay()
        active = self.proc.get_active_patterns()
        self.assertEqual(len(active), 0)

    def test_app_sequence_detection(self):
        """App switch sequences must be detected."""
        events = []
        for _ in range(5):
            events.append({"event": "ctx.focus_changed", "meta": {"app": "code"}})
            events.append({"event": "ctx.focus_changed", "meta": {"app": "terminal"}})
        _seed_events(self.conn, self.lock, events)

        patterns = self.proc._detect_app_sequences()
        self.assertGreater(len(patterns), 0)
        self.assertEqual(patterns[0]["pattern_type"], "app_sequence")

    def test_workspace_switch_detection(self):
        """Workspace switching patterns must be detected."""
        activities = [
            {"ws_id": 1, "event_type": "switch"} for _ in range(5)
        ]
        _seed_workspace_activity(self.conn, self.lock, activities)

        patterns = self.proc._detect_workspace_switches()
        self.assertGreater(len(patterns), 0)
        self.assertEqual(patterns[0]["pattern_type"], "workspace_switch")

    def test_pattern_dedup(self):
        """Detecting same pattern twice must update, not create duplicate."""
        _seed_workspace_data(self.conn, self.lock, num_workspaces=5, files_per_ws=3)
        self.proc._detect_file_groups()
        count1 = len(self.proc.get_active_patterns())
        self.proc._detect_file_groups()
        count2 = len(self.proc.get_active_patterns())
        self.assertEqual(count1, count2)


# ═══════════════════════════════════════════════════════════════════════════
# PART 3: Working Memory Tests
# ═══════════════════════════════════════════════════════════════════════════

class WorkingMemoryTest(unittest.TestCase):

    def setUp(self):
        self.conn, self.lock = _make_db()
        self.wm = WorkingMemory(self.conn, self.lock, max_items=10)

    def tearDown(self):
        self.conn.close()

    def test_add_and_get(self):
        """Basic add and retrieve."""
        self.wm.add("test_key", {"data": "hello"})
        result = self.wm.get("test_key")
        self.assertEqual(result, {"data": "hello"})

    def test_ttl_expiry(self):
        """Entries must expire after TTL."""
        self.wm.add("expire_me", "value", ttl_seconds=1)
        self.assertIsNotNone(self.wm.get("expire_me"))
        time.sleep(1.1)
        self.assertIsNone(self.wm.get("expire_me"))

    def test_capacity_limit(self):
        """Max items must be enforced via LRU eviction."""
        for i in range(15):
            self.wm.add(f"item_{i}", f"value_{i}")

        # Max is 10, so only 10 should remain
        self.assertLessEqual(self.wm.count(), 10)

    def test_lru_eviction(self):
        """Least recently used items must be evicted first."""
        for i in range(10):
            self.wm.add(f"item_{i}", f"value_{i}")

        # Access item_0 to make it recently used
        self.wm.get("item_0")

        # Add more items to trigger eviction
        for i in range(10, 13):
            self.wm.add(f"item_{i}", f"value_{i}")

        # item_0 should survive (recently accessed), item_1 should be evicted
        self.assertIsNotNone(self.wm.get("item_0"))

    def test_get_all_excludes_expired(self):
        """get_all must not return expired entries."""
        self.wm.add("live", "yes", ttl_seconds=300)
        self.wm.add("dead", "no", ttl_seconds=1)
        time.sleep(1.1)

        all_items = self.wm.get_all()
        keys = [item["key"] for item in all_items]
        self.assertIn("live", keys)
        self.assertNotIn("dead", keys)

    def test_cleanup_removes_expired(self):
        """cleanup() must remove expired entries and return count."""
        self.wm.add("a", "1", ttl_seconds=1)
        self.wm.add("b", "2", ttl_seconds=1)
        self.wm.add("c", "3", ttl_seconds=300)
        time.sleep(1.1)

        removed = self.wm.cleanup()
        self.assertEqual(removed, 2)
        self.assertEqual(self.wm.count(), 1)

    def test_empty_key_rejected(self):
        """Empty keys must be rejected."""
        self.assertFalse(self.wm.add("", "value"))
        self.assertFalse(self.wm.add("   ", "value"))

    def test_remove(self):
        """Explicit removal must work."""
        self.wm.add("remove_me", "value")
        self.assertTrue(self.wm.remove("remove_me"))
        self.assertIsNone(self.wm.get("remove_me"))

    def test_clear(self):
        """Clear must remove all entries."""
        self.wm.add("a", "1")
        self.wm.add("b", "2")
        self.wm.clear()
        self.assertEqual(self.wm.count(), 0)

    def test_access_count_incremented(self):
        """Access count must be incremented on get."""
        self.wm.add("counter", "val")
        self.wm.get("counter")
        self.wm.get("counter")
        items = self.wm.get_all()
        counter_item = [i for i in items if i["key"] == "counter"][0]
        self.assertGreaterEqual(counter_item["access_count"], 3)  # 1 from add + 2 from get


# ═══════════════════════════════════════════════════════════════════════════
# PART 4: Retrieval Engine Tests
# ═══════════════════════════════════════════════════════════════════════════

class RetrievalEngineTest(unittest.TestCase):

    def setUp(self):
        self.conn, self.lock = _make_db()
        self.sem = SemanticMemory(self.conn, self.lock)
        self.proc = ProceduralMemory(self.conn, self.lock)
        self.engine = RetrievalEngine(self.sem, self.proc)

    def tearDown(self):
        self.conn.close()

    def test_deterministic_ranking(self):
        """Same query must produce same results."""
        self.sem.embed("python programming tutorial", "file", "f1")
        self.sem.embed("javascript web development", "file", "f2")
        self.sem.embed("python data science", "file", "f3")

        r1 = self.engine.retrieve("python programming")
        r2 = self.engine.retrieve("python programming")

        self.assertEqual(len(r1), len(r2))
        for a, b in zip(r1, r2):
            self.assertEqual(a["score"], b["score"])
            self.assertEqual(a["source_id"], b["source_id"])

    def test_empty_query_returns_empty(self):
        """Empty query must return empty list."""
        self.assertEqual(self.engine.retrieve(""), [])
        self.assertEqual(self.engine.retrieve("   "), [])

    def test_no_embeddings_returns_empty(self):
        """Query with no stored embeddings returns empty list."""
        self.assertEqual(self.engine.retrieve("test query"), [])

    def test_top_k_limiting(self):
        """Results must be limited to K items."""
        for i in range(20):
            self.sem.embed(f"document number {i} with unique content", "file", f"f{i}")

        results = self.engine.retrieve("document", k=5)
        self.assertLessEqual(len(results), 5)

    def test_max_k_enforcement(self):
        """K must be clamped to RETRIEVAL_MAX_K."""
        for i in range(5):
            self.sem.embed(f"text {i}", "file", f"f{i}")

        results = self.engine.retrieve("text", k=9999)
        self.assertLessEqual(len(results), RETRIEVAL_MAX_K)

    def test_scores_non_negative(self):
        """All scores must be >= 0."""
        self.sem.embed("test content", "file", "f1")
        results = self.engine.retrieve("test")
        for r in results:
            self.assertGreaterEqual(r["score"], 0.0)
            self.assertGreaterEqual(r["semantic_score"], 0.0)
            self.assertGreaterEqual(r["recency_score"], 0.0)
            self.assertGreaterEqual(r["pattern_score"], 0.0)

    def test_hybrid_weights_sum(self):
        """Scoring weights must sum correctly."""
        self.assertAlmostEqual(W_SEMANTIC + W_RECENCY + W_PATTERN, 1.0, places=5)

    def test_source_type_filter(self):
        """Filtering by source_type must work."""
        self.sem.embed("file content", "file", "f1")
        self.sem.embed("event content", "event", "e1")

        file_results = self.engine.retrieve("content", source_type_filter="file")
        for r in file_results:
            self.assertEqual(r["source_type"], "file")

    def test_result_structure(self):
        """Results must have all required fields."""
        self.sem.embed("structured result test", "file", "f1")
        results = self.engine.retrieve("structured")
        self.assertGreater(len(results), 0)

        r = results[0]
        required_fields = ["embedding_id", "source_type", "source_id", "text_preview",
                           "score", "semantic_score", "recency_score", "pattern_score",
                           "updated_at"]
        for field in required_fields:
            self.assertIn(field, r, f"Missing field: {field}")

    def test_never_raises(self):
        """Retrieve must never raise, even with corrupted data."""
        # Inject corrupted data
        with self.lock:
            cur = self.conn.cursor()
            cur.execute("""
                INSERT INTO semantic_embeddings
                (content_hash, source_type, source_id, vector_json, text_preview, dim, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, ("bad", "file", "f1", "not_json", "test", 0, time.time(), time.time()))
            self.conn.commit()

        results = self.engine.retrieve("test")
        # Should not crash, just return whatever valid results exist
        self.assertIsInstance(results, list)


# ═══════════════════════════════════════════════════════════════════════════
# PART 5: Cache Tests
# ═══════════════════════════════════════════════════════════════════════════

class CacheTest(unittest.TestCase):

    def setUp(self):
        self.cache = MemoryCache(max_entries=5, ttl_seconds=2)

    def test_cache_hit(self):
        """Cached result must be returned on hit."""
        self.cache.put("query1", [{"score": 1.0}])
        result = self.cache.get("query1")
        self.assertIsNotNone(result)
        self.assertEqual(result[0]["score"], 1.0)

    def test_cache_miss(self):
        """Non-existent query must return None."""
        self.assertIsNone(self.cache.get("nonexistent"))

    def test_cache_ttl(self):
        """Expired entries must not be returned."""
        self.cache.put("expire_me", [{"data": "old"}])
        time.sleep(2.1)
        self.assertIsNone(self.cache.get("expire_me"))

    def test_cache_capacity(self):
        """Cache must not exceed max_entries."""
        for i in range(10):
            self.cache.put(f"query_{i}", [{"i": i}])
        self.assertLessEqual(self.cache.size(), 5)

    def test_cache_invalidation(self):
        """invalidate() must clear entire cache."""
        self.cache.put("q1", [{"a": 1}])
        self.cache.put("q2", [{"b": 2}])
        self.cache.invalidate()
        self.assertEqual(self.cache.size(), 0)
        self.assertIsNone(self.cache.get("q1"))

    def test_lru_eviction_order(self):
        """LRU eviction must remove oldest entries first."""
        for i in range(5):
            self.cache.put(f"q{i}", [{"i": i}])

        # Access q0 to make it recently used
        self.cache.get("q0")

        # Add more to trigger eviction
        self.cache.put("q5", [{"i": 5}])

        # q0 should still exist (recently used), q1 should be evicted
        self.assertIsNotNone(self.cache.get("q0"))


# ═══════════════════════════════════════════════════════════════════════════
# PART 6: Sanitization Tests
# ═══════════════════════════════════════════════════════════════════════════

class SanitizationTest(unittest.TestCase):

    def test_strip_whitespace(self):
        """Leading/trailing whitespace must be stripped."""
        self.assertEqual(sanitize_text("  hello  "), "hello")

    def test_remove_null_bytes(self):
        """Null bytes must be removed."""
        result = sanitize_text("hello\x00world")
        self.assertNotIn("\x00", result)
        self.assertEqual(result, "helloworld")

    def test_remove_control_chars(self):
        """Control characters must be removed (except newline/tab)."""
        result = sanitize_text("hello\x01\x02\x03world")
        self.assertNotIn("\x01", result)
        self.assertEqual(result, "helloworld")

    def test_preserve_newlines(self):
        """Newlines must be preserved."""
        result = sanitize_text("line1\nline2")
        self.assertIn("\n", result)

    def test_preserve_tabs(self):
        """Tabs must be preserved."""
        result = sanitize_text("col1\tcol2")
        self.assertIn("\t", result)

    def test_unicode_normalized(self):
        """Unicode must be NFC-normalized."""
        # é can be composed (U+00E9) or decomposed (e + U+0301)
        composed = "\u00e9"
        decomposed = "e\u0301"
        r1 = sanitize_text(composed)
        r2 = sanitize_text(decomposed)
        self.assertEqual(r1, r2)

    def test_collapse_spaces(self):
        """Multiple spaces must be collapsed to single space."""
        result = sanitize_text("hello    world")
        self.assertEqual(result, "hello world")

    def test_empty_returns_empty(self):
        """Empty input must return empty string."""
        self.assertEqual(sanitize_text(""), "")
        self.assertEqual(sanitize_text(None), "")


# ═══════════════════════════════════════════════════════════════════════════
# PART 7: Cosine Similarity Tests
# ═══════════════════════════════════════════════════════════════════════════

class CosineSimilarityTest(unittest.TestCase):

    def test_identical_vectors(self):
        """Identical vectors must have similarity 1.0."""
        v = [1.0, 2.0, 3.0]
        self.assertAlmostEqual(_cosine_sim(v, v), 1.0, places=5)

    def test_orthogonal_vectors(self):
        """Orthogonal vectors must have similarity 0.0."""
        self.assertAlmostEqual(_cosine_sim([1, 0], [0, 1]), 0.0, places=5)

    def test_opposite_vectors(self):
        """Opposite vectors must have similarity -1.0."""
        self.assertAlmostEqual(_cosine_sim([1, 0], [-1, 0]), -1.0, places=5)

    def test_empty_vectors(self):
        """Empty vectors must return 0.0."""
        self.assertEqual(_cosine_sim([], []), 0.0)

    def test_mismatched_dimensions(self):
        """Mismatched dimensions must return 0.0."""
        self.assertEqual(_cosine_sim([1, 2], [1, 2, 3]), 0.0)

    def test_zero_vector(self):
        """Zero vector must return 0.0."""
        self.assertEqual(_cosine_sim([0, 0], [1, 2]), 0.0)


# ═══════════════════════════════════════════════════════════════════════════
# PART 8: Integration Tests
# ═══════════════════════════════════════════════════════════════════════════

class IntegrationTest(unittest.TestCase):

    def setUp(self):
        self.conn, self.lock = _make_db()
        self.system = HardenedMemorySystem(self.conn, self.lock)

    def tearDown(self):
        self.conn.close()

    def test_ingest_and_query(self):
        """End-to-end: ingest text, query it back."""
        self.system.ingest("python programming is great", "file", "f1")
        self.system.ingest("javascript web development", "file", "f2")

        results = self.system.query("python programming")
        self.assertGreater(len(results), 0)
        # Python doc should score highest
        self.assertEqual(results[0]["source_id"], "f1")

    def test_batch_ingest(self):
        """Batch ingest must respect max batch size."""
        items = [(f"text {i}", "event", f"e{i}") for i in range(100)]
        count = self.system.ingest_batch(items)
        self.assertLessEqual(count, 50)  # MAX_BATCH_SIZE

    def test_cache_integration(self):
        """Second identical query must come from cache."""
        self.system.ingest("cached content", "file", "f1")

        r1 = self.system.query("cached content")
        r2 = self.system.query("cached content")
        self.assertEqual(r1, r2)
        self.assertGreater(self.system.cache.size(), 0)

    def test_cache_invalidation_on_ingest(self):
        """Cache must be invalidated when new content is ingested."""
        self.system.ingest("initial content", "file", "f1")
        self.system.query("initial")
        self.assertGreater(self.system.cache.size(), 0)

        self.system.ingest("new content", "file", "f2")
        self.assertEqual(self.system.cache.size(), 0)

    def test_get_stats(self):
        """System stats must include all subsystems."""
        stats = self.system.get_stats()
        self.assertIn("semantic_count", stats)
        self.assertIn("working_count", stats)
        self.assertIn("active_patterns", stats)
        self.assertIn("cache_size", stats)

    def test_cleanup(self):
        """Cleanup must not crash."""
        result = self.system.cleanup()
        self.assertIn("working_expired", result)
        self.assertIn("patterns_decayed", result)

    def test_working_memory_updated_on_ingest(self):
        """Working memory should track recent ingestions."""
        self.system.ingest("test content", "file", "f1")
        wm = self.system.working.get("last_ingest:file")
        self.assertIsNotNone(wm)
        self.assertEqual(wm["source_id"], "f1")

    def test_query_never_crashes(self):
        """Query must never crash, even with no data."""
        results = self.system.query("anything")
        self.assertIsInstance(results, list)
        self.assertEqual(len(results), 0)


# ═══════════════════════════════════════════════════════════════════════════
# PART 9: Security Tests
# ═══════════════════════════════════════════════════════════════════════════

class SecurityTest(unittest.TestCase):

    def test_sensitive_ssh_key_blocked(self):
        self.assertTrue(is_sensitive_path("/root/.ssh/id_rsa"))
        self.assertTrue(is_sensitive_path("/root/.ssh/id_ed25519"))

    def test_sensitive_env_file_blocked(self):
        self.assertTrue(is_sensitive_path("/home/user/project/.env"))

    def test_sensitive_pem_file_blocked(self):
        self.assertTrue(is_sensitive_path("/home/user/cert.pem"))
        self.assertTrue(is_sensitive_path("/home/user/private.key"))

    def test_normal_files_allowed(self):
        self.assertFalse(is_sensitive_path("/home/user/document.txt"))
        self.assertFalse(is_sensitive_path("/home/user/code.py"))
        self.assertFalse(is_sensitive_path("/home/user/image.png"))

    def test_content_hash_deterministic(self):
        """Content hash must be deterministic."""
        h1 = compute_content_hash("test")
        h2 = compute_content_hash("test")
        self.assertEqual(h1, h2)

    def test_content_hash_different_for_different_input(self):
        h1 = compute_content_hash("input1")
        h2 = compute_content_hash("input2")
        self.assertNotEqual(h1, h2)


# ═══════════════════════════════════════════════════════════════════════════
# PART 10: Observability Tests
# ═══════════════════════════════════════════════════════════════════════════

class ObservabilityTest(unittest.TestCase):

    def setUp(self):
        self.conn, self.lock = _make_db()
        self.events = []
        self.mock_logger = type("MockLogger", (), {
            "log_event": lambda self_inner, source, event, meta:
                self.events.append({"event": event, "meta": meta})
        })()

    def tearDown(self):
        self.conn.close()

    def test_embed_event_emitted(self):
        sem = SemanticMemory(self.conn, self.lock, event_logger=self.mock_logger)
        sem.embed("test text", "file", "f1")
        event_names = [e["event"] for e in self.events]
        self.assertIn("memory.embedded", event_names)

    def test_skip_event_emitted(self):
        sem = SemanticMemory(self.conn, self.lock, event_logger=self.mock_logger)
        sem.embed("", "file", "f1")
        event_names = [e["event"] for e in self.events]
        self.assertIn("memory.skipped", event_names)

    def test_working_update_event(self):
        wm = WorkingMemory(self.conn, self.lock, event_logger=self.mock_logger)
        wm.add("key", "value")
        event_names = [e["event"] for e in self.events]
        self.assertIn("memory.working_updated", event_names)

    def test_retrieval_event(self):
        sem = SemanticMemory(self.conn, self.lock, event_logger=self.mock_logger)
        proc = ProceduralMemory(self.conn, self.lock, event_logger=self.mock_logger)
        engine = RetrievalEngine(sem, proc, event_logger=self.mock_logger)
        engine.retrieve("test")
        event_names = [e["event"] for e in self.events]
        self.assertIn("memory.retrieved", event_names)

        retrieved = [e for e in self.events if e["event"] == "memory.retrieved"][0]
        self.assertIn("latency_ms", retrieved["meta"])
        self.assertIn("result_count", retrieved["meta"])

    def test_cache_events(self):
        cache = MemoryCache(event_logger=self.mock_logger)
        cache.get("miss")
        cache.put("q", [{"a": 1}])
        cache.get("q")
        event_names = [e["event"] for e in self.events]
        self.assertIn("memory.cache_miss", event_names)
        self.assertIn("memory.cache_hit", event_names)


if __name__ == "__main__":
    unittest.main(verbosity=2)
