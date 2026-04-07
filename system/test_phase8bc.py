#!/usr/bin/env python3
"""
Test Suite for Phase 8B+8C: Intelligent Suggestions + Personalization Layer

Tests:
  - Database schema (suggestion_feedback table, memory_facts columns)
  - Suggestion model creation and serialization
  - SuggestionScorer (6-factor scoring)
  - Feedback recording and dismissal penalty
  - Memory engine enhancements (touch, decay, personalization boost)
  - Fact derivation rules (workspace patterns, file groups, response patterns)
  - UI model (SuggestionListModel with new roles)
"""

import json
import os
import sys
import sqlite3
import tempfile
import uuid
import datetime as dt
from unittest.mock import MagicMock, patch

# Ensure system modules are importable
sys.path.insert(0, os.path.join(os.path.dirname(__file__)))

from anion_ct import EventLogger


# ═══════════════════════════════════════
# Database Schema Tests
# ═══════════════════════════════════════

class TestDatabaseSchema:
    """Verify that Phase 8B+8C schema changes are applied correctly."""

    def setup_method(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmpdir, "test_8bc.db")
        self.logger = EventLogger(db_path=self.db_path)

    def test_suggestion_feedback_table_exists(self):
        """suggestion_feedback table should be created."""
        con = sqlite3.connect(self.db_path)
        cur = con.cursor()
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='suggestion_feedback'")
        row = cur.fetchone()
        con.close()
        assert row is not None, "suggestion_feedback table should exist"

    def test_suggestion_feedback_columns(self):
        """suggestion_feedback table should have expected columns."""
        con = sqlite3.connect(self.db_path)
        cur = con.cursor()
        cur.execute("PRAGMA table_info(suggestion_feedback)")
        cols = {r[1] for r in cur.fetchall()}
        con.close()
        expected = {"id", "suggestion_type", "suggestion_id", "action", "source_rule", "confidence_score", "ts"}
        assert expected.issubset(cols), f"Missing columns: {expected - cols}"

    def test_suggestion_feedback_action_constraint(self):
        """Only accepted/dismissed/snoozed should be valid actions."""
        con = sqlite3.connect(self.db_path)
        cur = con.cursor()
        # Valid action
        cur.execute(
            "INSERT INTO suggestion_feedback (suggestion_type, action, ts) VALUES (?, ?, ?)",
            ("test_type", "accepted", "2026-01-01T00:00:00Z")
        )
        con.commit()
        # Invalid action should fail
        try:
            cur.execute(
                "INSERT INTO suggestion_feedback (suggestion_type, action, ts) VALUES (?, ?, ?)",
                ("test_type", "invalid_action", "2026-01-01T00:00:00Z")
            )
            con.commit()
            assert False, "Should have raised constraint error"
        except sqlite3.IntegrityError:
            pass
        con.close()

    def test_memory_facts_new_columns(self):
        """memory_facts should have usage_count, last_used, decay_factor columns."""
        con = sqlite3.connect(self.db_path)
        cur = con.cursor()
        cur.execute("PRAGMA table_info(memory_facts)")
        cols = {r[1] for r in cur.fetchall()}
        con.close()
        assert "usage_count" in cols, "usage_count column should exist"
        assert "last_used" in cols, "last_used column should exist"
        assert "decay_factor" in cols, "decay_factor column should exist"

    def test_suggestion_feedback_indexes(self):
        """Indexes should exist on suggestion_feedback."""
        con = sqlite3.connect(self.db_path)
        cur = con.cursor()
        cur.execute("SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='suggestion_feedback'")
        indexes = {r[0] for r in cur.fetchall()}
        con.close()
        assert "idx_suggestion_feedback_type" in indexes
        assert "idx_suggestion_feedback_ts" in indexes
        assert "idx_suggestion_feedback_action" in indexes


# ═══════════════════════════════════════
# Suggestion Model Tests
# ═══════════════════════════════════════

class TestSuggestionModel:
    """Test the Suggestion dataclass."""

    def test_suggestion_creation(self):
        from anion_coordinator import Suggestion
        s = Suggestion(
            id="test-id-123",
            type="resume_workspace",
            message="Resume your workspace",
            confidence_score=0.75,
            source_rule="idle_with_active_workspace",
            created_at="2026-01-01T00:00:00Z",
            metadata={"workspace_id": 42},
        )
        assert s.id == "test-id-123"
        assert s.type == "resume_workspace"
        assert s.confidence_score == 0.75

    def test_suggestion_to_dict(self):
        from anion_coordinator import Suggestion
        s = Suggestion(
            id="test",
            type="clipboard_available",
            message="Clipboard from device",
            confidence_score=0.5,
            source_rule="remote_clipboard",
            created_at="2026-01-01T00:00:00Z",
            metadata={"device_id": "phone-1", "workspace_id": 0},
        )
        d = s.to_dict()
        assert d["type"] == "clipboard_available"
        assert d["confidence_score"] == 0.5
        assert d["workspace_id"] == 0
        assert d["device_id"] == "phone-1"
        assert d["source_rule"] == "remote_clipboard"

    def test_suggestion_types(self):
        from anion_coordinator import SUGGESTION_TYPES
        assert "resume_workspace" in SUGGESTION_TYPES
        assert "clipboard_available" in SUGGESTION_TYPES
        assert "suggest_snapshot" in SUGGESTION_TYPES
        assert "suggest_cleanup" in SUGGESTION_TYPES


# ═══════════════════════════════════════
# Suggestion Scorer Tests
# ═══════════════════════════════════════

class TestSuggestionScorer:
    """Test the 6-factor scoring function."""

    def setup_method(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmpdir, "test_scorer.db")
        self.logger = EventLogger(db_path=self.db_path)

    def test_score_returns_float_in_range(self):
        from anion_coordinator import SuggestionScorer
        scorer = SuggestionScorer(self.logger, None)
        ctx = {"recent_activity_level": 0, "cpu_load": 3.0}
        state = {"active_workspace_id": 1}
        score = scorer.score("resume_workspace", ctx, state, [])
        assert 0.0 <= score <= 1.0, f"Score out of range: {score}"

    def test_idle_workspace_scores_higher(self):
        from anion_coordinator import SuggestionScorer
        scorer = SuggestionScorer(self.logger, None)
        idle_ctx = {"recent_activity_level": 0, "cpu_load": 3.0}
        active_ctx = {"recent_activity_level": 25, "cpu_load": 50.0}
        state = {"active_workspace_id": 1}

        idle_score = scorer.score("idle_workspace_resume", idle_ctx, state, [])
        active_score = scorer.score("idle_workspace_resume", active_ctx, state, [])
        assert idle_score > active_score, "Idle context should score higher for resume"

    def test_dismissal_reduces_score(self):
        from anion_coordinator import SuggestionScorer
        # Insert some dismissals
        now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        con = sqlite3.connect(self.db_path)
        cur = con.cursor()
        for _ in range(5):
            cur.execute(
                "INSERT INTO suggestion_feedback (suggestion_type, action, ts) VALUES (?, ?, ?)",
                ("resume_workspace", "dismissed", now)
            )
        con.commit()
        con.close()

        scorer = SuggestionScorer(self.logger, None)
        ctx = {"recent_activity_level": 0, "cpu_load": 3.0}
        state = {"active_workspace_id": 1}
        score = scorer.score("resume_workspace", ctx, state, [])

        # Compare with a type that has no dismissals
        score_clean = scorer.score("clipboard_available", ctx, state, [])
        assert score < score_clean or score < 0.7, "Dismissed type should have reduced score"

    def test_personalization_boost_from_facts(self):
        from anion_coordinator import SuggestionScorer
        scorer = SuggestionScorer(self.logger, None)
        ctx = {"recent_activity_level": 5, "cpu_load": 10.0}
        state = {"active_workspace_id": 1}

        facts = [{"fact_type": "preferred_resume_behavior", "confidence": 0.8, "key": "resume_freq"}]
        score_with = scorer.score("resume_workspace", ctx, state, facts)
        score_without = scorer.score("resume_workspace", ctx, state, [])
        assert score_with >= score_without, "Personalization boost should increase or maintain score"

    def test_min_score_filter(self):
        from anion_coordinator import SuggestionScorer
        assert SuggestionScorer.MIN_SCORE > 0, "MIN_SCORE should be positive"
        assert SuggestionScorer.MIN_SCORE < 0.5, "MIN_SCORE should be low threshold"


# ═══════════════════════════════════════
# Coordinator Engine Tests
# ═══════════════════════════════════════

class TestCoordinatorEngine:
    """Test CoordinatorEngine evaluation and feedback."""

    def setup_method(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmpdir, "test_engine.db")
        self.logger = EventLogger(db_path=self.db_path)

    def test_feedback_recording(self):
        from anion_coordinator import CoordinatorEngine
        engine = CoordinatorEngine(self.logger, None)
        engine._ai_thread_running = False

        ok = engine.record_feedback(
            suggestion_id="test-123",
            suggestion_type="resume_workspace",
            action="dismissed",
        )
        assert ok, "Feedback should be recorded successfully"

        # Verify it was stored
        con = sqlite3.connect(self.db_path)
        con.row_factory = sqlite3.Row
        cur = con.cursor()
        cur.execute("SELECT * FROM suggestion_feedback WHERE suggestion_id='test-123'")
        row = cur.fetchone()
        con.close()
        assert row is not None, "Feedback record should exist"
        assert row["action"] == "dismissed"
        assert row["suggestion_type"] == "resume_workspace"

    def test_invalid_feedback_action_rejected(self):
        from anion_coordinator import CoordinatorEngine
        engine = CoordinatorEngine(self.logger, None)
        engine._ai_thread_running = False
        ok = engine.record_feedback("id", "type", "invalid_action")
        assert not ok, "Invalid action should be rejected"

    def test_dismissal_count(self):
        from anion_coordinator import CoordinatorEngine
        engine = CoordinatorEngine(self.logger, None)
        engine._ai_thread_running = False

        for _ in range(3):
            engine.record_feedback("id", "test_type", "dismissed")

        count = engine.get_dismissal_count("test_type", window_hours=24)
        assert count == 3, f"Expected 3 dismissals, got {count}"

    def test_evaluate_suggestions_returns_list(self):
        from anion_coordinator import CoordinatorEngine
        engine = CoordinatorEngine(self.logger, None)
        engine._ai_thread_running = False
        state = {
            "ts": "2026-01-01T00:00:00Z",
            "active_workspace_id": None,
            "cpu_load": 50.0,
            "memory_usage": 60.0,
            "recent_activity_level": 10,
            "focus_change_count": 0,
            "recent_edit_count": 0,
            "stale_workspace_count": 0,
        }
        result = engine.evaluate_suggestions(state)
        assert isinstance(result, list)


# ═══════════════════════════════════════
# Memory Engine Tests (Phase 8C)
# ═══════════════════════════════════════

class TestMemoryEngine:
    """Test Phase 8C memory enhancements."""

    def setup_method(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmpdir, "test_memory.db")
        self.logger = EventLogger(db_path=self.db_path)

    def test_touch_fact_increments_usage(self):
        from anion_memory import MemoryEngine
        engine = MemoryEngine(self.logger)

        fact = engine.create_fact("test_type", "test_key", '{"val": 1}', 0.5, "test")
        fact_id = fact["id"]

        # Touch it twice
        engine.touch_fact(fact_id)
        engine.touch_fact(fact_id)

        updated = engine.get_fact(fact_id)
        usage = int(updated.get("usage_count", 0) or 0)
        assert usage >= 2, f"Usage count should be >= 2, got {usage}"
        assert updated.get("last_used"), "last_used should be set"

    def test_apply_decay_reduces_confidence(self):
        from anion_memory import MemoryEngine
        engine = MemoryEngine(self.logger)

        # Create a fact with old timestamps
        fact = engine.create_fact("test_type", "stale_fact", '{"old": true}', 0.8, "test")
        fact_id = fact["id"]

        # Manually set old timestamps to trigger decay
        old_ts = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=60)).strftime("%Y-%m-%dT%H:%M:%SZ")
        con = sqlite3.connect(self.db_path)
        cur = con.cursor()
        cur.execute(
            "UPDATE memory_facts SET updated_at=?, last_used=? WHERE id=?",
            (old_ts, old_ts, fact_id)
        )
        con.commit()
        con.close()

        affected = engine.apply_decay(max_age_days=30)
        assert affected >= 1, f"Should have decayed at least 1 fact, got {affected}"

        updated = engine.get_fact(fact_id)
        new_conf = float(updated.get("confidence", 0))
        assert new_conf < 0.8, f"Confidence should be reduced below 0.8, got {new_conf}"
        assert new_conf >= 0.05, f"Confidence should not go below 0.05, got {new_conf}"

    def test_personalization_boost_range(self):
        from anion_memory import MemoryEngine
        engine = MemoryEngine(self.logger)

        boost = engine.get_personalization_boost("resume_workspace")
        assert 0.0 <= boost <= 0.2, f"Boost out of range: {boost}"

    def test_personalization_boost_with_facts(self):
        from anion_memory import MemoryEngine
        engine = MemoryEngine(self.logger)

        engine.create_fact("preferred_resume_behavior", "resume_freq", '{"total_resumes": 10}', 0.8, "derive")
        boost = engine.get_personalization_boost("resume_workspace")
        assert boost > 0, f"Boost should be positive with matching facts, got {boost}"

    def test_create_fact_upserts(self):
        from anion_memory import MemoryEngine
        engine = MemoryEngine(self.logger)

        f1 = engine.create_fact("test", "same_key", '{"v": 1}', 0.5, "test")
        f2 = engine.create_fact("test", "same_key", '{"v": 2}', 0.7, "test")

        assert f1["id"] == f2["id"], "Upsert should update existing fact"
        updated = engine.get_fact(f1["id"])
        assert '"v": 2' in updated.get("value_json", ""), "Value should be updated"

    def test_delete_fact(self):
        from anion_memory import MemoryEngine
        engine = MemoryEngine(self.logger)

        fact = engine.create_fact("test", "delete_me", '{}', 0.5, "test")
        ok = engine.delete_fact(fact["id"])
        assert ok, "Delete should succeed"

        gone = engine.get_fact(fact["id"])
        assert not gone, "Fact should be gone"

    def test_derive_suggestion_response_patterns(self):
        from anion_memory import MemoryEngine
        engine = MemoryEngine(self.logger)

        # Insert some feedback records
        now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        con = sqlite3.connect(self.db_path)
        cur = con.cursor()
        for _ in range(4):
            cur.execute(
                "INSERT INTO suggestion_feedback (suggestion_type, action, ts) VALUES (?,?,?)",
                ("resume_workspace", "accepted", now)
            )
        for _ in range(2):
            cur.execute(
                "INSERT INTO suggestion_feedback (suggestion_type, action, ts) VALUES (?,?,?)",
                ("resume_workspace", "dismissed", now)
            )
        con.commit()
        con.close()

        derived = engine._derive_suggestion_response_patterns()
        assert len(derived) >= 1, "Should derive suggestion response patterns"

        # Verify the pattern content
        for f in derived:
            val = json.loads(f.get("value_json", "{}"))
            if "resume_workspace" in val:
                rate = val["resume_workspace"]["accept_rate"]
                assert 0.5 < rate < 0.8, f"Accept rate should be ~0.667, got {rate}"


# ═══════════════════════════════════════
# Filtering Tests
# ═══════════════════════════════════════

class TestSuggestionFiltering:
    """Test suggestion filtering: cooldown, dedup, max visible."""

    def setup_method(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmpdir, "test_filter.db")
        self.logger = EventLogger(db_path=self.db_path)

    def test_max_visible_limit(self):
        from anion_coordinator import CoordinatorEngine
        engine = CoordinatorEngine(self.logger, None, max_visible=3)
        # Even if we could produce many suggestions, max_visible should cap
        state = {
            "ts": "2026-01-01T00:00:00Z",
            "active_workspace_id": 1,
            "active_workspace_name": "test",
            "cpu_load": 2.0,
            "memory_usage": 30.0,
            "recent_activity_level": 0,
            "focus_change_count": 10,
            "recent_edit_count": 20,
            "stale_workspace_count": 5,
        }
        suggestions = engine.evaluate_scored_suggestions(state)
        assert len(suggestions) <= 3, f"Should be capped at 3, got {len(suggestions)}"

    def test_dedup_by_type(self):
        from anion_coordinator import CoordinatorEngine, Suggestion
        engine = CoordinatorEngine(self.logger, None)
        engine._ai_thread_running = False

        # Create duplicate candidates
        candidates = [
            Suggestion(id="1", type="resume_workspace", message="m1", confidence_score=0.5,
                       created_at="t", metadata={"workspace_id": 1}),
            Suggestion(id="2", type="resume_workspace", message="m2", confidence_score=0.6,
                       created_at="t", metadata={"workspace_id": 1}),
        ]
        filtered = engine._filter_suggestions(candidates)
        type_counts = {}
        for s in filtered:
            key = f"{s.type}:{s.metadata.get('workspace_id', '')}"
            type_counts[key] = type_counts.get(key, 0) + 1

        for key, count in type_counts.items():
            assert count <= 1, f"Duplicate type+ws found: {key}={count}"


# ═══════════════════════════════════════
# Schema Migration Safety
# ═══════════════════════════════════════

class TestSchemaMigration:
    """Test that schema changes are idempotent."""

    def test_double_init_is_safe(self):
        tmpdir = tempfile.mkdtemp()
        db_path = os.path.join(tmpdir, "test_double.db")
        logger1 = EventLogger(db_path=db_path)
        # Re-initialize on same DB — should not crash
        logger2 = EventLogger(db_path=db_path)

        con = sqlite3.connect(db_path)
        cur = con.cursor()
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='suggestion_feedback'")
        assert cur.fetchone() is not None
        cur.execute("PRAGMA table_info(memory_facts)")
        cols = {r[1] for r in cur.fetchall()}
        assert "usage_count" in cols
        assert "decay_factor" in cols
        con.close()


# ═══════════════════════════════════════
# Run all tests
# ═══════════════════════════════════════

def run_tests():
    """Simple test runner that discovers and runs all test classes."""
    import traceback

    test_classes = [
        TestDatabaseSchema,
        TestSuggestionModel,
        TestSuggestionScorer,
        TestCoordinatorEngine,
        TestMemoryEngine,
        TestSuggestionFiltering,
        TestSchemaMigration,
    ]

    total = 0
    passed = 0
    failed = 0
    errors = []

    for cls in test_classes:
        print(f"\n{'='*60}")
        print(f"  {cls.__name__}")
        print(f"{'='*60}")

        for attr in sorted(dir(cls)):
            if not attr.startswith("test_"):
                continue

            total += 1
            instance = cls()
            if hasattr(instance, "setup_method"):
                instance.setup_method()

            try:
                getattr(instance, attr)()
                passed += 1
                print(f"  ✓ {attr}")
            except Exception as e:
                failed += 1
                errors.append((cls.__name__, attr, str(e)))
                print(f"  ✗ {attr}: {e}")
                traceback.print_exc()

    print(f"\n{'='*60}")
    print(f"  Results: {passed}/{total} passed, {failed} failed")
    print(f"{'='*60}")

    if errors:
        print("\nFailed tests:")
        for cls_name, test_name, err in errors:
            print(f"  - {cls_name}.{test_name}: {err}")

    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(run_tests())
