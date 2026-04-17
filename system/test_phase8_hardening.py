#!/usr/bin/env python3
"""
Anion Phase 8 Hardening: Comprehensive Test Suite

Tests covering:
  - Recovery foundations (checkpoint CRUD, restoration, bounded retention)
  - Resource monitor (load classification, backpressure, threshold behavior)
  - Circuit breaker (state transitions, failure counting, recovery, fallback)
  - Performance tracer (recording, histograms, bottleneck detection, ring buffer)
  - Integration (coordinator tick with load, instrumented execution)

Target: 150+ assertions, 0 failures
"""

import json
import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from anion_ct import EventLogger
from anion_recovery import RecoveryEngine, VALID_SCOPES, MAX_CHECKPOINTS_PER_SCOPE
from anion_resource_monitor import (
    ResourceMonitor, LOAD_NOMINAL, LOAD_ELEVATED, LOAD_CRITICAL,
    PRIORITY_LOW, PRIORITY_MEDIUM, PRIORITY_HIGH, PRIORITY_CRITICAL,
)
from anion_circuit_breaker import (
    CircuitBreaker, CircuitOpenError, ComponentGuard, SystemHealthRegistry,
    STATE_CLOSED, STATE_OPEN, STATE_HALF_OPEN,
)
from anion_perf import PerfTracer, RingBuffer, _percentile, reset_global_tracer


# ══════════════════════════════════════════════════════════════════════════
# Test Helpers
# ══════════════════════════════════════════════════════════════════════════

def _make_logger():
    """Create a fresh EventLogger with an in-memory test DB."""
    logger = EventLogger(db_path=":memory:", enable_metrics=False)
    return logger


# ══════════════════════════════════════════════════════════════════════════
# PART 1: Recovery Foundation Tests
# ══════════════════════════════════════════════════════════════════════════

class TestRecoveryEngine(unittest.TestCase):
    """Tests for anion_recovery.py"""

    def setUp(self):
        self.logger = _make_logger()
        self.engine = RecoveryEngine(self.logger)

    # ── Capture ──

    def test_capture_invalid_scope(self):
        result = self.engine.capture_state("invalid_scope")
        self.assertFalse(result["ok"])
        self.assertIn("Invalid scope", result["error"])

    def test_capture_workspace_state(self):
        # Seed a workspace
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                "INSERT INTO workspaces(name, created_at, updated_at, last_active_ts, is_active, metadata, active_score, is_pinned, status) "
                "VALUES ('Test WS', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z', 1, '{}', 5.0, 0, 'active')"
            )
            ws_id = cur.lastrowid
            cur.execute(
                "INSERT INTO workspace_entities(workspace_id, entity_id, entity_type, added_at, score, role, last_seen_ts) "
                "VALUES (?, '/test/file.py', 'file', '2026-01-01T00:00:00Z', 2.0, 'primary_file', '2026-01-01T00:00:00Z')",
                (ws_id,)
            )
            self.logger._conn.commit()

        result = self.engine.capture_state("workspace")
        self.assertTrue(result["ok"])
        self.assertIn("checkpoint_id", result)
        self.assertEqual(result["scope"], "workspace")
        self.assertGreater(result["size_bytes"], 0)

    def test_capture_context_state(self):
        # Seed some events
        self.logger.log_event("terminal", "test_command", {"cmd": "ls"})
        self.logger.log_event("system", "test_event", {"data": "test"})

        result = self.engine.capture_state("context")
        self.assertTrue(result["ok"])
        self.assertEqual(result["scope"], "context")

    def test_capture_plan_state(self):
        # Seed a goal (schema: title, description, status, priority, created_at, updated_at)
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                "INSERT INTO goals(title, description, status, priority, created_at, updated_at) "
                "VALUES ('Test goal', 'description', 'active', 5, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
            )
            self.logger._conn.commit()

        result = self.engine.capture_state("plan")
        self.assertTrue(result["ok"])
        self.assertEqual(result["scope"], "plan")

    def test_capture_action_state(self):
        # Seed exec events
        self.logger.log_event("system", "exec.started", {"plan_id": "test"})
        self.logger.log_event("system", "action.executed", {"tool": "shell_exec"})

        result = self.engine.capture_state("action")
        self.assertTrue(result["ok"])
        self.assertEqual(result["scope"], "action")

    def test_capture_all_scopes(self):
        for scope in VALID_SCOPES:
            result = self.engine.capture_state(scope)
            # Some may fail due to empty data, but should not throw
            self.assertIn("ok", result)

    # ── List ──

    def test_list_checkpoints_empty(self):
        checkpoints = self.engine.list_checkpoints()
        self.assertEqual(len(checkpoints), 0)

    def test_list_checkpoints_with_scope_filter(self):
        self.logger.log_event("system", "test", {"data": "x"})
        self.engine.capture_state("context")
        self.engine.capture_state("context")

        # Add a workspace too
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                "INSERT INTO workspaces(name, created_at, updated_at, last_active_ts, is_active, metadata, active_score, is_pinned, status) "
                "VALUES ('WS', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z', 1, '{}', 1.0, 0, 'active')"
            )
            self.logger._conn.commit()
        self.engine.capture_state("workspace")

        ctx_only = self.engine.list_checkpoints(scope="context")
        self.assertEqual(len(ctx_only), 2)

        all_chk = self.engine.list_checkpoints()
        self.assertEqual(len(all_chk), 3)

    def test_list_checkpoints_limit(self):
        self.logger.log_event("system", "test", {})
        for _ in range(5):
            self.engine.capture_state("context")

        limited = self.engine.list_checkpoints(limit=3)
        self.assertEqual(len(limited), 3)

    # ── Get ──

    def test_get_checkpoint_not_found(self):
        result = self.engine.get_checkpoint(9999)
        self.assertIsNone(result)

    def test_get_checkpoint_with_data(self):
        self.logger.log_event("system", "test", {"data": "hello"})
        cap = self.engine.capture_state("context")
        self.assertTrue(cap["ok"])

        checkpoint = self.engine.get_checkpoint(cap["checkpoint_id"])
        self.assertIsNotNone(checkpoint)
        self.assertEqual(checkpoint["scope"], "context")
        self.assertIsInstance(checkpoint["checkpoint_data"], dict)

    # ── Restore ──

    def test_restore_not_found(self):
        result = self.engine.restore_checkpoint(9999)
        self.assertFalse(result["ok"])

    def test_restore_workspace_checkpoint(self):
        # Create workspace, capture, modify, restore
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                "INSERT INTO workspaces(name, created_at, updated_at, last_active_ts, is_active, metadata, active_score, is_pinned, status) "
                "VALUES ('Original WS', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z', 1, '{}', 5.0, 0, 'active')"
            )
            ws_id = cur.lastrowid
            self.logger._conn.commit()

        cap = self.engine.capture_state("workspace")
        self.assertTrue(cap["ok"])

        # Modify workspace
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("UPDATE workspaces SET name='Modified WS' WHERE id=?", (ws_id,))
            self.logger._conn.commit()

        # Restore
        result = self.engine.restore_checkpoint(cap["checkpoint_id"])
        self.assertTrue(result["ok"])
        self.assertEqual(result["scope"], "workspace")
        self.assertGreater(result.get("items_restored", 0), 0)

    def test_restore_context_readonly(self):
        self.logger.log_event("system", "test", {})
        cap = self.engine.capture_state("context")
        self.assertTrue(cap["ok"])

        result = self.engine.restore_checkpoint(cap["checkpoint_id"])
        self.assertTrue(result["ok"])
        self.assertEqual(result.get("items_restored"), 0)
        self.assertIn("read-only", result.get("note", ""))

    def test_restore_action_readonly(self):
        self.logger.log_event("system", "exec.started", {})
        cap = self.engine.capture_state("action")
        self.assertTrue(cap["ok"])

        result = self.engine.restore_checkpoint(cap["checkpoint_id"])
        self.assertTrue(result["ok"])
        self.assertEqual(result.get("items_restored"), 0)

    # ── Cleanup ──

    def test_cleanup_by_age(self):
        self.logger.log_event("system", "test", {})
        cap = self.engine.capture_state("context")
        self.assertTrue(cap["ok"])

        # Artificially age the checkpoint
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                "UPDATE recovery_checkpoints SET created_at='2020-01-01T00:00:00Z' WHERE id=?",
                (cap["checkpoint_id"],)
            )
            self.logger._conn.commit()

        result = self.engine.cleanup_old(max_age_hours=1)
        self.assertGreater(result["deleted_by_age"], 0)

    def test_cleanup_by_count(self):
        self.logger.log_event("system", "test", {})
        for _ in range(5):
            self.engine.capture_state("context")

        result = self.engine.cleanup_old(max_per_scope=2)
        self.assertGreater(result["deleted_by_count"], 0)

    def test_auto_prune_on_capture(self):
        """Verify that capturing beyond MAX_CHECKPOINTS_PER_SCOPE auto-prunes."""
        self.logger.log_event("system", "test", {})
        # Create many checkpoints in a bounded scope
        for _ in range(55):
            self.engine.capture_state("context")

        checkpoints = self.engine.list_checkpoints(scope="context", limit=100)
        self.assertLessEqual(len(checkpoints), MAX_CHECKPOINTS_PER_SCOPE)

    # ── Status ──

    def test_get_status(self):
        status = self.engine.get_status()
        self.assertIn("total_checkpoints", status)
        self.assertIn("scopes", status)

    def test_get_status_with_data(self):
        self.logger.log_event("system", "test", {})
        self.engine.capture_state("context")
        self.engine.capture_state("context")

        status = self.engine.get_status()
        self.assertEqual(status["total_checkpoints"], 2)
        self.assertIn("context", status["scopes"])

    # ── Event Emission ──

    def test_capture_emits_event(self):
        self.logger.log_event("system", "test", {})
        self.engine.capture_state("context")

        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT COUNT(*) FROM events WHERE event='recovery.checkpoint_created'")
            count = cur.fetchone()[0]
        self.assertGreater(count, 0)

    def test_restore_emits_event(self):
        self.logger.log_event("system", "test", {})
        cap = self.engine.capture_state("context")
        self.engine.restore_checkpoint(cap["checkpoint_id"])

        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT COUNT(*) FROM events WHERE event='recovery.restored'")
            count = cur.fetchone()[0]
        self.assertGreater(count, 0)


# ══════════════════════════════════════════════════════════════════════════
# PART 2: Resource Monitor Tests
# ══════════════════════════════════════════════════════════════════════════

class TestResourceMonitor(unittest.TestCase):
    """Tests for anion_resource_monitor.py"""

    def setUp(self):
        self.logger = _make_logger()
        self.monitor = ResourceMonitor(self.logger)

    def test_sample_returns_dict(self):
        stats = self.monitor.sample()
        self.assertIsInstance(stats, dict)
        self.assertIn("cpu_percent", stats)
        self.assertIn("memory_percent", stats)
        self.assertIn("load_level", stats)
        self.assertIn("ts", stats)

    def test_sample_cached(self):
        """Second call within TTL should return cached result."""
        stats1 = self.monitor.sample()
        stats2 = self.monitor.sample()
        self.assertEqual(stats1["ts"], stats2["ts"])

    def test_load_level_nominal(self):
        """Low metrics classify as nominal."""
        level = self.monitor._classify_level(30.0, 40.0)
        self.assertEqual(level, LOAD_NOMINAL)

    def test_load_level_elevated_cpu(self):
        level = self.monitor._classify_level(75.0, 40.0)
        self.assertEqual(level, LOAD_ELEVATED)

    def test_load_level_elevated_memory(self):
        level = self.monitor._classify_level(30.0, 80.0)
        self.assertEqual(level, LOAD_ELEVATED)

    def test_load_level_critical_cpu(self):
        level = self.monitor._classify_level(95.0, 40.0)
        self.assertEqual(level, LOAD_CRITICAL)

    def test_load_level_critical_memory(self):
        level = self.monitor._classify_level(30.0, 95.0)
        self.assertEqual(level, LOAD_CRITICAL)

    def test_load_level_boundary_nominal(self):
        """CPU at 69.9% should be nominal."""
        level = self.monitor._classify_level(69.9, 74.9)
        self.assertEqual(level, LOAD_NOMINAL)

    def test_load_level_boundary_elevated(self):
        """CPU exactly at threshold should be elevated."""
        level = self.monitor._classify_level(70.0, 50.0)
        self.assertEqual(level, LOAD_ELEVATED)

    def test_load_level_boundary_critical(self):
        """CPU exactly at critical threshold should be critical."""
        level = self.monitor._classify_level(90.0, 50.0)
        self.assertEqual(level, LOAD_CRITICAL)

    # ── Backpressure ──

    def test_should_defer_nominal_never(self):
        """Under nominal load, nothing is deferred."""
        self.monitor._last_sample = {
            "cpu_percent": 30.0, "memory_percent": 40.0,
            "load_level": LOAD_NOMINAL, "ts": "now",
            "memory_total_mb": 8192, "memory_used_mb": 3200,
        }
        self.monitor._last_sample_ts = time.time()

        self.assertFalse(self.monitor.should_defer(PRIORITY_LOW))
        self.assertFalse(self.monitor.should_defer(PRIORITY_MEDIUM))
        self.assertFalse(self.monitor.should_defer(PRIORITY_HIGH))
        self.assertFalse(self.monitor.should_defer(PRIORITY_CRITICAL))

    def test_should_defer_elevated_low_only(self):
        """Under elevated load, only LOW priority is deferred."""
        self.monitor._last_sample = {
            "cpu_percent": 80.0, "memory_percent": 60.0,
            "load_level": LOAD_ELEVATED, "ts": "now",
            "memory_total_mb": 8192, "memory_used_mb": 5000,
        }
        self.monitor._last_sample_ts = time.time()

        self.assertTrue(self.monitor.should_defer(PRIORITY_LOW))
        self.assertFalse(self.monitor.should_defer(PRIORITY_MEDIUM))
        self.assertFalse(self.monitor.should_defer(PRIORITY_HIGH))
        self.assertFalse(self.monitor.should_defer(PRIORITY_CRITICAL))

    def test_should_defer_critical_all_except_critical(self):
        """Under critical load, everything except CRITICAL priority is deferred."""
        self.monitor._last_sample = {
            "cpu_percent": 95.0, "memory_percent": 50.0,
            "load_level": LOAD_CRITICAL, "ts": "now",
            "memory_total_mb": 8192, "memory_used_mb": 7000,
        }
        self.monitor._last_sample_ts = time.time()

        self.assertTrue(self.monitor.should_defer(PRIORITY_LOW))
        self.assertTrue(self.monitor.should_defer(PRIORITY_MEDIUM))
        self.assertTrue(self.monitor.should_defer(PRIORITY_HIGH))
        self.assertFalse(self.monitor.should_defer(PRIORITY_CRITICAL))

    # ── Backpressure Config ──

    def test_backpressure_nominal(self):
        self.monitor._last_sample = {
            "cpu_percent": 30.0, "memory_percent": 40.0,
            "load_level": LOAD_NOMINAL, "ts": "now",
            "memory_total_mb": 8192, "memory_used_mb": 3200,
        }
        self.monitor._last_sample_ts = time.time()

        config = self.monitor.get_backpressure_config()
        self.assertEqual(config["suggestion_interval_factor"], 1.0)
        self.assertTrue(config["llm_allowed"])
        self.assertEqual(config["queue_max_factor"], 1.0)

    def test_backpressure_critical(self):
        self.monitor._last_sample = {
            "cpu_percent": 95.0, "memory_percent": 50.0,
            "load_level": LOAD_CRITICAL, "ts": "now",
            "memory_total_mb": 8192, "memory_used_mb": 7000,
        }
        self.monitor._last_sample_ts = time.time()

        config = self.monitor.get_backpressure_config()
        self.assertEqual(config["suggestion_interval_factor"], 4.0)
        self.assertFalse(config["llm_allowed"])
        self.assertEqual(config["queue_max_factor"], 0.5)

    # ── Status ──

    def test_get_status(self):
        status = self.monitor.get_status()
        self.assertIn("current_stats", status)
        self.assertIn("load_level", status)
        self.assertIn("thresholds", status)
        self.assertIn("backpressure", status)

    # ── Level Change Event ──

    def test_level_change_emits_event(self):
        self.monitor._last_level = LOAD_NOMINAL
        self.monitor._last_sample = {
            "cpu_percent": 95.0, "memory_percent": 50.0,
            "load_level": LOAD_CRITICAL, "ts": "now",
            "memory_total_mb": 8192, "memory_used_mb": 7000,
        }
        self.monitor._last_sample_ts = time.time()

        self.monitor.get_load_level()

        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT COUNT(*) FROM events WHERE event='resource.level_changed'")
            count = cur.fetchone()[0]
        self.assertGreater(count, 0)


# ══════════════════════════════════════════════════════════════════════════
# PART 3: Circuit Breaker Tests
# ══════════════════════════════════════════════════════════════════════════

class TestCircuitBreaker(unittest.TestCase):
    """Tests for CircuitBreaker core."""

    def test_initial_state_closed(self):
        cb = CircuitBreaker("test", failure_threshold=3)
        self.assertEqual(cb.state, STATE_CLOSED)

    def test_successful_call(self):
        cb = CircuitBreaker("test")
        result, success = cb.call(lambda: 42)
        self.assertEqual(result, 42)
        self.assertTrue(success)
        self.assertEqual(cb.state, STATE_CLOSED)

    def test_failure_counting(self):
        cb = CircuitBreaker("test", failure_threshold=3)
        for _ in range(2):
            try:
                cb.call(lambda: 1/0)
            except ZeroDivisionError:
                pass
        self.assertEqual(cb.state, STATE_CLOSED)
        self.assertEqual(cb._failure_count, 2)

    def test_opens_after_threshold(self):
        cb = CircuitBreaker("test", failure_threshold=3)
        for _ in range(3):
            try:
                cb.call(lambda: 1/0)
            except ZeroDivisionError:
                pass
        self.assertEqual(cb.state, STATE_OPEN)

    def test_open_circuit_rejects_calls(self):
        cb = CircuitBreaker("test", failure_threshold=2)
        for _ in range(2):
            try:
                cb.call(lambda: 1/0)
            except ZeroDivisionError:
                pass

        self.assertEqual(cb.state, STATE_OPEN)
        with self.assertRaises(CircuitOpenError):
            cb.call(lambda: 42)

    def test_half_open_after_timeout(self):
        cb = CircuitBreaker("test", failure_threshold=2, recovery_timeout_sec=0.1)
        for _ in range(2):
            try:
                cb.call(lambda: 1/0)
            except ZeroDivisionError:
                pass

        self.assertEqual(cb.state, STATE_OPEN)
        time.sleep(0.25)  # Well beyond 0.1s recovery timeout
        self.assertEqual(cb.state, STATE_HALF_OPEN)

    def test_half_open_success_closes(self):
        cb = CircuitBreaker("test", failure_threshold=2, recovery_timeout_sec=0.1)
        for _ in range(2):
            try:
                cb.call(lambda: 1/0)
            except ZeroDivisionError:
                pass

        time.sleep(0.25)  # Well beyond 0.1s recovery timeout
        result, success = cb.call(lambda: "recovered")
        self.assertEqual(result, "recovered")
        self.assertEqual(cb.state, STATE_CLOSED)

    def test_half_open_failure_reopens(self):
        cb = CircuitBreaker("test", failure_threshold=2, recovery_timeout_sec=0.1)
        for _ in range(2):
            try:
                cb.call(lambda: 1/0)
            except ZeroDivisionError:
                pass

        time.sleep(0.25)  # Well beyond 0.1s recovery timeout
        try:
            cb.call(lambda: 1/0)
        except ZeroDivisionError:
            pass
        self.assertEqual(cb.state, STATE_OPEN)

    def test_success_resets_failure_count(self):
        cb = CircuitBreaker("test", failure_threshold=3)
        try:
            cb.call(lambda: 1/0)
        except ZeroDivisionError:
            pass
        self.assertEqual(cb._failure_count, 1)

        cb.call(lambda: "ok")
        self.assertEqual(cb._failure_count, 0)

    def test_reset_manual(self):
        cb = CircuitBreaker("test", failure_threshold=2)
        for _ in range(2):
            try:
                cb.call(lambda: 1/0)
            except ZeroDivisionError:
                pass
        self.assertEqual(cb.state, STATE_OPEN)

        cb.reset()
        self.assertEqual(cb.state, STATE_CLOSED)
        self.assertEqual(cb._failure_count, 0)

    def test_stats(self):
        cb = CircuitBreaker("test_stats")
        cb.call(lambda: 1)
        try:
            cb.call(lambda: 1/0)
        except ZeroDivisionError:
            pass

        stats = cb.get_stats()
        self.assertEqual(stats["name"], "test_stats")
        self.assertEqual(stats["total_calls"], 2)
        self.assertEqual(stats["total_failures"], 1)


class TestComponentGuard(unittest.TestCase):
    """Tests for ComponentGuard with fallback support."""

    def setUp(self):
        self.logger = _make_logger()

    def test_safe_call_success(self):
        guard = ComponentGuard("test", self.logger)
        result = guard.safe_call(lambda: 42, fallback=0)
        self.assertEqual(result, 42)

    def test_safe_call_returns_fallback_on_failure(self):
        guard = ComponentGuard("test", self.logger, failure_threshold=1)
        # First call fails and opens circuit
        guard.safe_call(lambda: 1/0, fallback=-1)
        # Second call gets fallback (circuit is open)
        result = guard.safe_call(lambda: 42, fallback=-1)
        self.assertEqual(result, -1)

    def test_safe_call_logs_fallback_event(self):
        guard = ComponentGuard("test_log", self.logger, failure_threshold=1)
        guard.safe_call(lambda: 1/0, fallback=None)

        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT COUNT(*) FROM events WHERE event='resilience.fallback_used'")
            count = cur.fetchone()[0]
        self.assertGreater(count, 0)

    def test_get_health_healthy(self):
        guard = ComponentGuard("healthy", self.logger)
        guard.safe_call(lambda: 1, fallback=0)

        health = guard.get_health()
        self.assertTrue(health["healthy"])
        self.assertEqual(health["state"], STATE_CLOSED)

    def test_get_health_unhealthy(self):
        guard = ComponentGuard("unhealthy", self.logger, failure_threshold=2)
        guard.safe_call(lambda: 1/0, fallback=None)
        guard.safe_call(lambda: 1/0, fallback=None)

        health = guard.get_health()
        self.assertFalse(health["healthy"])
        self.assertEqual(health["state"], STATE_OPEN)

    def test_circuit_opened_event(self):
        guard = ComponentGuard("evt_test", self.logger, failure_threshold=2)
        guard.safe_call(lambda: 1/0, fallback=None)
        guard.safe_call(lambda: 1/0, fallback=None)
        # Force state check
        guard._check_state_change()

        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT COUNT(*) FROM events WHERE event='resilience.circuit_opened'")
            count = cur.fetchone()[0]
        self.assertGreater(count, 0)


class TestSystemHealthRegistry(unittest.TestCase):
    """Tests for SystemHealthRegistry singleton."""

    def setUp(self):
        SystemHealthRegistry.reset_singleton()
        self.logger = _make_logger()

    def tearDown(self):
        SystemHealthRegistry.reset_singleton()

    def test_singleton(self):
        r1 = SystemHealthRegistry()
        r2 = SystemHealthRegistry()
        self.assertIs(r1, r2)

    def test_register_and_get(self):
        registry = SystemHealthRegistry()
        guard = ComponentGuard("test_reg", self.logger)
        registry.register(guard)

        retrieved = registry.get_guard("test_reg")
        self.assertIs(retrieved, guard)

    def test_system_health_all_healthy(self):
        registry = SystemHealthRegistry()
        guard1 = ComponentGuard("comp1", self.logger)
        guard2 = ComponentGuard("comp2", self.logger)
        registry.register(guard1)
        registry.register(guard2)

        health = registry.get_system_health()
        self.assertTrue(health["overall_healthy"])
        self.assertEqual(health["component_count"], 2)

    def test_system_health_one_unhealthy(self):
        registry = SystemHealthRegistry()
        guard1 = ComponentGuard("good", self.logger)
        guard2 = ComponentGuard("bad", self.logger, failure_threshold=1)
        registry.register(guard1)
        registry.register(guard2)

        guard2.safe_call(lambda: 1/0, fallback=None)

        health = registry.get_system_health()
        self.assertFalse(health["overall_healthy"])
        self.assertFalse(health["components"]["bad"]["healthy"])
        self.assertTrue(health["components"]["good"]["healthy"])

    def test_reset_all(self):
        registry = SystemHealthRegistry()
        guard = ComponentGuard("resettable", self.logger, failure_threshold=1)
        registry.register(guard)
        guard.safe_call(lambda: 1/0, fallback=None)
        self.assertFalse(guard.get_health()["healthy"])

        registry.reset_all()
        self.assertTrue(guard.get_health()["healthy"])

    def test_unregister(self):
        registry = SystemHealthRegistry()
        guard = ComponentGuard("removable", self.logger)
        registry.register(guard)
        registry.unregister("removable")
        self.assertIsNone(registry.get_guard("removable"))


# ══════════════════════════════════════════════════════════════════════════
# PART 4: Performance Tracer Tests
# ══════════════════════════════════════════════════════════════════════════

class TestRingBuffer(unittest.TestCase):
    """Tests for the ring buffer data structure."""

    def test_append_and_get(self):
        buf = RingBuffer(max_size=5)
        buf.append(1.0)
        buf.append(2.0)
        self.assertEqual(buf.get_all(), [1.0, 2.0])

    def test_overflow_eviction(self):
        buf = RingBuffer(max_size=3)
        for i in range(5):
            buf.append(float(i))
        # Should have last 3 items
        self.assertEqual(buf.get_all(), [2.0, 3.0, 4.0])

    def test_len(self):
        buf = RingBuffer(max_size=10)
        buf.append(1.0)
        buf.append(2.0)
        self.assertEqual(len(buf), 2)

    def test_clear(self):
        buf = RingBuffer(max_size=10)
        buf.append(1.0)
        buf.clear()
        self.assertEqual(len(buf), 0)

    def test_max_size_enforcement(self):
        buf = RingBuffer(max_size=100)
        for i in range(200):
            buf.append(float(i))
        self.assertEqual(len(buf), 100)


class TestPercentile(unittest.TestCase):
    """Tests for percentile computation."""

    def test_empty(self):
        self.assertEqual(_percentile([], 50), 0.0)

    def test_single_value(self):
        self.assertEqual(_percentile([5.0], 50), 5.0)

    def test_median(self):
        data = [1.0, 2.0, 3.0, 4.0, 5.0]
        self.assertEqual(_percentile(data, 50), 3.0)

    def test_p95(self):
        data = list(range(1, 101))
        data = [float(x) for x in data]
        p95 = _percentile(data, 95)
        self.assertAlmostEqual(p95, 95.05, places=1)

    def test_p99(self):
        data = [float(x) for x in range(1, 101)]
        p99 = _percentile(data, 99)
        self.assertGreater(p99, 98.0)


class TestPerfTracer(unittest.TestCase):
    """Tests for PerfTracer."""

    def setUp(self):
        self.logger = _make_logger()
        self.tracer = PerfTracer(self.logger)

    def tearDown(self):
        reset_global_tracer()

    def test_record_and_histogram(self):
        self.tracer.record("test.path", 10.0)
        self.tracer.record("test.path", 20.0)
        self.tracer.record("test.path", 30.0)

        hist = self.tracer.get_histogram("test.path")
        self.assertEqual(hist["count"], 3)
        self.assertEqual(hist["min"], 10.0)
        self.assertEqual(hist["max"], 30.0)
        self.assertAlmostEqual(hist["avg"], 20.0, places=1)

    def test_histogram_empty(self):
        hist = self.tracer.get_histogram("nonexistent")
        self.assertEqual(hist["count"], 0)
        self.assertEqual(hist["p50"], 0.0)

    def test_decorator(self):
        @self.tracer.trace("decorated.func")
        def slow_function():
            time.sleep(0.01)
            return "result"

        result = slow_function()
        self.assertEqual(result, "result")

        hist = self.tracer.get_histogram("decorated.func")
        self.assertEqual(hist["count"], 1)
        self.assertGreater(hist["p50"], 0.0)

    def test_context_manager(self):
        with self.tracer.trace_context("ctx.test"):
            time.sleep(0.01)

        hist = self.tracer.get_histogram("ctx.test")
        self.assertEqual(hist["count"], 1)
        self.assertGreater(hist["p50"], 5.0)  # at least 5ms

    def test_context_manager_exception(self):
        """Context manager should record even if exception occurs."""
        try:
            with self.tracer.trace_context("ctx.error"):
                raise ValueError("test error")
        except ValueError:
            pass

        hist = self.tracer.get_histogram("ctx.error")
        self.assertEqual(hist["count"], 1)

    def test_all_histograms(self):
        self.tracer.record("path_a", 10.0)
        self.tracer.record("path_b", 20.0)

        all_hist = self.tracer.get_all_histograms()
        self.assertIn("path_a", all_hist)
        self.assertIn("path_b", all_hist)

    def test_ring_buffer_bounds(self):
        """Verify ring buffer doesn't grow unbounded."""
        for i in range(2000):
            self.tracer.record("bounded.test", float(i))

        hist = self.tracer.get_histogram("bounded.test")
        self.assertLessEqual(hist["count"], 1000)

    # ── Bottleneck Detection ──

    def test_detect_no_bottlenecks(self):
        for _ in range(10):
            self.tracer.record("fast.path", 5.0)

        bottlenecks = self.tracer.detect_bottlenecks(threshold_ms=500.0)
        self.assertEqual(len(bottlenecks), 0)

    def test_detect_bottleneck(self):
        for _ in range(10):
            self.tracer.record("slow.path", 600.0)

        bottlenecks = self.tracer.detect_bottlenecks(threshold_ms=500.0)
        self.assertEqual(len(bottlenecks), 1)
        self.assertEqual(bottlenecks[0]["name"], "slow.path")

    def test_bottleneck_severity(self):
        for _ in range(10):
            self.tracer.record("very.slow", 2000.0)

        bottlenecks = self.tracer.detect_bottlenecks(threshold_ms=500.0)
        self.assertEqual(len(bottlenecks), 1)
        self.assertEqual(bottlenecks[0]["severity"], "high")

    def test_bottleneck_event_emitted(self):
        for _ in range(10):
            self.tracer.record("event.path", 600.0)

        self.tracer.detect_bottlenecks(threshold_ms=500.0)

        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT COUNT(*) FROM events WHERE event='perf.bottleneck_detected'")
            count = cur.fetchone()[0]
        self.assertGreater(count, 0)

    # ── Flush ──

    def test_flush_to_db(self):
        for _ in range(5):
            self.tracer.record("flush.test", 15.0)

        self.tracer.flush()

        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT COUNT(*) FROM perf_traces WHERE trace_name='flush.test'")
            count = cur.fetchone()[0]
        self.assertGreater(count, 0)

    # ── Report ──

    def test_perf_report(self):
        self.tracer.record("report.test", 42.0)
        report = self.tracer.get_perf_report()
        self.assertIn("histograms", report)
        self.assertIn("bottlenecks", report)
        self.assertIn("trace_count", report)
        self.assertEqual(report["trace_count"], 1)

    # ── Clear ──

    def test_clear_all(self):
        self.tracer.record("a", 1.0)
        self.tracer.record("b", 2.0)
        self.tracer.clear_all()
        self.assertEqual(len(self.tracer.get_all_histograms()), 0)

    def test_clear_specific_trace(self):
        self.tracer.record("keep", 1.0)
        self.tracer.record("remove", 2.0)
        self.tracer.clear_trace("remove")

        hist = self.tracer.get_histogram("remove")
        self.assertEqual(hist["count"], 0)
        hist_keep = self.tracer.get_histogram("keep")
        self.assertEqual(hist_keep["count"], 1)

    # ── Thread Safety ──

    def test_concurrent_recording(self):
        """Verify thread-safe recording."""
        errors = []

        def record_many():
            try:
                for i in range(100):
                    self.tracer.record("concurrent.test", float(i))
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=record_many) for _ in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(len(errors), 0)
        hist = self.tracer.get_histogram("concurrent.test")
        self.assertGreater(hist["count"], 0)
        self.assertLessEqual(hist["count"], 1000)  # Ring buffer capped


# ══════════════════════════════════════════════════════════════════════════
# PART 5: Integration Tests
# ══════════════════════════════════════════════════════════════════════════

class TestSchemaInclusion(unittest.TestCase):
    """Verify new tables exist in EventLogger schema."""

    def test_recovery_checkpoints_table(self):
        logger = _make_logger()
        with logger._lock:
            cur = logger._conn.cursor()
            cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='recovery_checkpoints'")
            row = cur.fetchone()
        self.assertIsNotNone(row)

    def test_perf_traces_table(self):
        logger = _make_logger()
        with logger._lock:
            cur = logger._conn.cursor()
            cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='perf_traces'")
            row = cur.fetchone()
        self.assertIsNotNone(row)


class TestModuleImports(unittest.TestCase):
    """Verify all new modules import cleanly with no circular deps."""

    def test_import_recovery(self):
        import anion_recovery
        self.assertIsNotNone(anion_recovery.RecoveryEngine)

    def test_import_resource_monitor(self):
        import anion_resource_monitor
        self.assertIsNotNone(anion_resource_monitor.ResourceMonitor)

    def test_import_circuit_breaker(self):
        import anion_circuit_breaker
        self.assertIsNotNone(anion_circuit_breaker.CircuitBreaker)
        self.assertIsNotNone(anion_circuit_breaker.ComponentGuard)
        self.assertIsNotNone(anion_circuit_breaker.SystemHealthRegistry)

    def test_import_perf(self):
        import anion_perf
        self.assertIsNotNone(anion_perf.PerfTracer)
        self.assertIsNotNone(anion_perf.RingBuffer)


class TestEndToEnd(unittest.TestCase):
    """End-to-end integration tests combining multiple Phase 8 components."""

    def setUp(self):
        self.logger = _make_logger()
        SystemHealthRegistry.reset_singleton()

    def tearDown(self):
        SystemHealthRegistry.reset_singleton()
        reset_global_tracer()

    def test_recovery_with_perf_instrumented(self):
        """Capture recovery checkpoint while perf tracer is active."""
        tracer = PerfTracer(self.logger)
        engine = RecoveryEngine(self.logger)

        with tracer.trace_context("recovery.capture"):
            self.logger.log_event("system", "test", {})
            result = engine.capture_state("context")

        self.assertTrue(result["ok"])
        hist = tracer.get_histogram("recovery.capture")
        self.assertEqual(hist["count"], 1)
        self.assertGreater(hist["p50"], 0.0)

    def test_circuit_breaker_with_resource_monitor(self):
        """Resource monitor sample works through a circuit breaker guard."""
        monitor = ResourceMonitor(self.logger)
        guard = ComponentGuard("resource_test", self.logger)

        result = guard.safe_call(monitor.sample, fallback={})
        self.assertIsInstance(result, dict)
        self.assertIn("cpu_percent", result)

    def test_full_pipeline(self):
        """Test all Phase 8 components working together."""
        tracer = PerfTracer(self.logger)
        recovery = RecoveryEngine(self.logger)
        monitor = ResourceMonitor(self.logger)
        registry = SystemHealthRegistry()

        # Setup guard
        guard = ComponentGuard("pipeline_test", self.logger)
        registry.register(guard)

        # 1. Sample resources
        with tracer.trace_context("pipeline.resource_sample"):
            stats = guard.safe_call(monitor.sample, fallback={})
        self.assertIn("cpu_percent", stats)

        # 2. Capture recovery state
        self.logger.log_event("system", "pipeline_event", {"data": "test"})
        with tracer.trace_context("pipeline.capture"):
            cap = recovery.capture_state("context")
        self.assertTrue(cap["ok"])

        # 3. Check system health
        health = registry.get_system_health()
        self.assertTrue(health["overall_healthy"])

        # 4. Get perf report
        report = tracer.get_perf_report()
        self.assertEqual(report["trace_count"], 2)
        self.assertIn("pipeline.resource_sample", report["histograms"])
        self.assertIn("pipeline.capture", report["histograms"])


# ══════════════════════════════════════════════════════════════════════════
# Run
# ══════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    unittest.main(verbosity=2)
