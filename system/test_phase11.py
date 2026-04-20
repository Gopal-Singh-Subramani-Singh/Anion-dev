#!/usr/bin/env python3
"""Phase 11: Automation UX Layer — Comprehensive Test Suite"""

import json
import os
import sqlite3
import sys
import time
import unittest
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from anion_automation import (
    Automation, AutomationEngine, validate_automation,
    SUPPORTED_TRIGGERS, SUPPORTED_TOOLS, MAX_ACTIVE_AUTOMATIONS,
    MAX_TRIGGERS_PER_MINUTE, MAX_CASCADE_DEPTH, PRIORITY_MAP,
    _iso_now,
)


class MockEventLogger:
    """Minimal mock that provides SQLite storage for automation tests."""
    def __init__(self):
        import threading
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(":memory:", check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._events = []
        self._init_schema()

    def _init_schema(self):
        cur = self._conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS automations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                automation_id TEXT UNIQUE NOT NULL,
                type TEXT NOT NULL DEFAULT 'rule',
                name TEXT NOT NULL,
                description TEXT DEFAULT '',
                trigger_json TEXT NOT NULL DEFAULT '{}',
                actions_json TEXT NOT NULL DEFAULT '[]',
                priority TEXT DEFAULT 'medium',
                enabled INTEGER DEFAULT 1,
                confidence_score REAL DEFAULT 0.0,
                last_executed_ts TEXT DEFAULT '',
                cooldown_window INTEGER DEFAULT 0,
                created_at TEXT NOT NULL,
                source TEXT DEFAULT 'user'
            )
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_auto_id ON automations(automation_id)")
        self._conn.commit()

    def log_event(self, source, event, metadata):
        self._events.append({"source": source, "event": event, "metadata": metadata})

    def get_events(self, event_name=None):
        if event_name:
            return [e for e in self._events if e["event"] == event_name]
        return list(self._events)


def _make_engine():
    logger = MockEventLogger()
    engine = AutomationEngine(event_logger=logger, bus=None)
    return engine, logger


def _valid_rule_spec(name="Test Rule", trigger_type="workspace_opened", tool="snapshot.create"):
    return {
        "name": name,
        "type": "rule",
        "trigger": {"type": trigger_type},
        "actions": [{"tool": tool, "args": {"reason": "test"}}],
        "priority": "medium",
    }


def _valid_routine_spec(name="Test Routine", tool="snapshot.create"):
    return {
        "name": name,
        "type": "routine",
        "trigger": {"type": "manual"},
        "actions": [{"tool": tool, "args": {"reason": "test"}}],
        "priority": "medium",
    }


# ═══════════════════════════════════════════════════════════════════════════
# 1. Model Tests
# ═══════════════════════════════════════════════════════════════════════════

class TestAutomationModel(unittest.TestCase):
    def test_from_dict_roundtrip(self):
        spec = _valid_rule_spec()
        auto = Automation.from_dict(spec)
        d = auto.to_dict()
        self.assertEqual(d["name"], "Test Rule")
        self.assertEqual(d["type"], "rule")
        self.assertIsInstance(d["trigger"], dict)
        self.assertIsInstance(d["actions"], list)

    def test_from_db_row(self):
        row = {
            "automation_id": "abc-123",
            "type": "routine",
            "name": "My Routine",
            "description": "desc",
            "trigger_json": '{"type":"manual"}',
            "actions_json": '[{"tool":"snapshot.create","args":{}}]',
            "priority": "high",
            "enabled": 1,
            "confidence_score": 0.9,
            "last_executed_ts": "",
            "cooldown_window": 30,
            "created_at": "2026-01-01T00:00:00Z",
            "source": "user",
        }
        auto = Automation.from_db_row(row)
        self.assertEqual(auto.automation_id, "abc-123")
        self.assertEqual(auto.type, "routine")
        self.assertEqual(auto.trigger["type"], "manual")
        self.assertEqual(len(auto.actions), 1)

    def test_defaults(self):
        auto = Automation()
        self.assertEqual(auto.type, "rule")
        self.assertTrue(auto.enabled)
        self.assertEqual(auto.priority, "medium")


# ═══════════════════════════════════════════════════════════════════════════
# 2. Rule Creation & Validation
# ═══════════════════════════════════════════════════════════════════════════

class TestRuleCreation(unittest.TestCase):
    def test_create_valid_rule(self):
        engine, _ = _make_engine()
        auto, err = engine.create_automation(_valid_rule_spec())
        self.assertIsNotNone(auto)
        self.assertEqual(err, "")
        self.assertEqual(auto.type, "rule")
        self.assertTrue(auto.automation_id)

    def test_reject_empty_name(self):
        engine, _ = _make_engine()
        spec = _valid_rule_spec(name="")
        auto, err = engine.create_automation(spec)
        self.assertIsNone(auto)
        self.assertIn("Name", err)

    def test_reject_invalid_type(self):
        engine, _ = _make_engine()
        spec = _valid_rule_spec()
        spec["type"] = "invalid"
        auto, err = engine.create_automation(spec)
        self.assertIsNone(auto)
        self.assertIn("type", err)

    def test_reject_invalid_priority(self):
        engine, _ = _make_engine()
        spec = _valid_rule_spec()
        spec["priority"] = "ultra"
        auto, err = engine.create_automation(spec)
        self.assertIsNone(auto)
        self.assertIn("priority", err)

    def test_reject_unsupported_trigger(self):
        engine, _ = _make_engine()
        spec = _valid_rule_spec(trigger_type="unsupported_event")
        auto, err = engine.create_automation(spec)
        self.assertIsNone(auto)
        self.assertIn("trigger", err.lower())

    def test_reject_unsupported_tool(self):
        engine, _ = _make_engine()
        spec = _valid_rule_spec(tool="dangerous.rm_rf")
        auto, err = engine.create_automation(spec)
        self.assertIsNone(auto)
        self.assertIn("tool", err.lower())

    def test_reject_no_actions(self):
        engine, _ = _make_engine()
        spec = _valid_rule_spec()
        spec["actions"] = []
        auto, err = engine.create_automation(spec)
        self.assertIsNone(auto)
        self.assertIn("action", err.lower())

    def test_reject_rule_with_manual_trigger(self):
        engine, _ = _make_engine()
        spec = _valid_rule_spec(trigger_type="manual")
        auto, err = engine.create_automation(spec)
        self.assertIsNone(auto)
        self.assertIn("manual", err.lower())

    def test_reject_routine_with_non_manual_trigger(self):
        engine, _ = _make_engine()
        spec = _valid_routine_spec()
        spec["trigger"] = {"type": "workspace_opened"}
        auto, err = engine.create_automation(spec)
        self.assertIsNone(auto)
        self.assertIn("manual", err.lower())

    def test_reject_conflicting_rules(self):
        engine, _ = _make_engine()
        engine.create_automation(_valid_rule_spec("Rule A"))
        auto, err = engine.create_automation(_valid_rule_spec("Rule B"))
        self.assertIsNone(auto)
        self.assertIn("conflict", err.lower())

    def test_reject_recursive_trigger(self):
        engine, _ = _make_engine()
        spec = {
            "name": "Self Trigger",
            "type": "rule",
            "trigger": {"type": "explicit_event", "event_name": "automation.executed"},
            "actions": [{"tool": "snapshot.create", "args": {}}],
        }
        auto, err = engine.create_automation(spec)
        self.assertIsNone(auto)
        self.assertIn("recursive", err.lower())


# ═══════════════════════════════════════════════════════════════════════════
# 3. Routine System
# ═══════════════════════════════════════════════════════════════════════════

class TestRoutineSystem(unittest.TestCase):
    def test_create_routine(self):
        engine, _ = _make_engine()
        auto, err = engine.create_automation(_valid_routine_spec())
        self.assertIsNotNone(auto)
        self.assertEqual(auto.type, "routine")
        self.assertEqual(auto.trigger["type"], "manual")

    def test_run_routine(self):
        engine, logger = _make_engine()
        auto, _ = engine.create_automation(_valid_routine_spec())
        result = engine.run_routine(auto.automation_id)
        self.assertTrue(result.get("ok") or result.get("status") == "DRY_RUN")

    def test_run_nonexistent_routine(self):
        engine, _ = _make_engine()
        result = engine.run_routine("nonexistent-id")
        self.assertFalse(result["ok"])

    def test_run_disabled_routine(self):
        engine, _ = _make_engine()
        auto, _ = engine.create_automation(_valid_routine_spec())
        engine.disable_automation(auto.automation_id)
        result = engine.run_routine(auto.automation_id)
        self.assertFalse(result["ok"])

    def test_run_rule_as_routine_fails(self):
        engine, _ = _make_engine()
        auto, _ = engine.create_automation(_valid_rule_spec())
        result = engine.run_routine(auto.automation_id)
        self.assertFalse(result["ok"])
        self.assertIn("routine", result["error"].lower())


# ═══════════════════════════════════════════════════════════════════════════
# 4. CRUD Operations
# ═══════════════════════════════════════════════════════════════════════════

class TestCRUDOperations(unittest.TestCase):
    def test_list_all(self):
        engine, _ = _make_engine()
        engine.create_automation(_valid_rule_spec("R1", trigger_type="idle_state"))
        engine.create_automation(_valid_routine_spec("Routine1"))
        autos = engine.list_automations()
        self.assertEqual(len(autos), 2)

    def test_list_filter_by_type(self):
        engine, _ = _make_engine()
        engine.create_automation(_valid_rule_spec("R1", trigger_type="idle_state"))
        engine.create_automation(_valid_routine_spec("Routine1"))
        rules = engine.list_automations("rule")
        routines = engine.list_automations("routine")
        self.assertEqual(len(rules), 1)
        self.assertEqual(len(routines), 1)

    def test_get_automation(self):
        engine, _ = _make_engine()
        auto, _ = engine.create_automation(_valid_rule_spec())
        found = engine.get_automation(auto.automation_id)
        self.assertIsNotNone(found)
        self.assertEqual(found.name, "Test Rule")

    def test_enable_disable(self):
        engine, _ = _make_engine()
        auto, _ = engine.create_automation(_valid_rule_spec())
        self.assertTrue(engine.disable_automation(auto.automation_id))
        found = engine.get_automation(auto.automation_id)
        self.assertFalse(found.enabled)
        self.assertTrue(engine.enable_automation(auto.automation_id))
        found = engine.get_automation(auto.automation_id)
        self.assertTrue(found.enabled)

    def test_delete(self):
        engine, _ = _make_engine()
        auto, _ = engine.create_automation(_valid_rule_spec())
        self.assertTrue(engine.delete_automation(auto.automation_id))
        self.assertIsNone(engine.get_automation(auto.automation_id))

    def test_delete_nonexistent(self):
        engine, _ = _make_engine()
        self.assertFalse(engine.delete_automation("no-such-id"))


# ═══════════════════════════════════════════════════════════════════════════
# 5. Execution Pipeline
# ═══════════════════════════════════════════════════════════════════════════

class TestExecutionPipeline(unittest.TestCase):
    def test_trigger_evaluation_basic(self):
        engine, logger = _make_engine()
        engine.create_automation(_valid_rule_spec(trigger_type="idle_state"))
        state = {"recent_activity_level": 0}
        behavior = {"focus_state": "idle"}
        results = engine.evaluate_triggers(state, behavior)
        # Should trigger (idle_state matches)
        triggered = logger.get_events("automation.triggered")
        self.assertGreaterEqual(len(triggered), 1)

    def test_no_trigger_when_disabled(self):
        engine, logger = _make_engine()
        auto, _ = engine.create_automation(_valid_rule_spec(trigger_type="idle_state"))
        engine.disable_automation(auto.automation_id)
        state = {"recent_activity_level": 0}
        behavior = {"focus_state": "idle"}
        engine.evaluate_triggers(state, behavior)
        triggered = logger.get_events("automation.triggered")
        self.assertEqual(len(triggered), 0)

    def test_dry_run_without_exec_engine(self):
        engine, _ = _make_engine()
        auto, _ = engine.create_automation(_valid_routine_spec())
        result = engine.run_routine(auto.automation_id)
        self.assertEqual(result.get("status"), "DRY_RUN")


# ═══════════════════════════════════════════════════════════════════════════
# 6. Rollback
# ═══════════════════════════════════════════════════════════════════════════

class TestRollback(unittest.TestCase):
    def test_rollback_no_execution(self):
        engine, _ = _make_engine()
        auto, _ = engine.create_automation(_valid_routine_spec())
        result = engine.rollback_automation(auto.automation_id)
        self.assertFalse(result["ok"])
        self.assertIn("rollback", result["error"].lower())

    def test_rollback_nonexistent(self):
        engine, _ = _make_engine()
        result = engine.rollback_automation("no-id")
        self.assertFalse(result["ok"])

    def test_rollback_after_execution(self):
        engine, _ = _make_engine()
        auto, _ = engine.create_automation(_valid_routine_spec())
        engine.run_routine(auto.automation_id)
        result = engine.rollback_automation(auto.automation_id)
        # Without exec engine, rollback reports unavailable
        self.assertFalse(result["ok"])


# ═══════════════════════════════════════════════════════════════════════════
# 7. Loop Prevention
# ═══════════════════════════════════════════════════════════════════════════

class TestLoopPrevention(unittest.TestCase):
    def test_cooldown_enforcement(self):
        engine, logger = _make_engine()
        auto, _ = engine.create_automation(
            {**_valid_rule_spec(trigger_type="idle_state"), "cooldown_window": 3600}
        )
        state = {"recent_activity_level": 0}
        behavior = {"focus_state": "idle"}
        engine.evaluate_triggers(state, behavior)
        triggered1 = len(logger.get_events("automation.triggered"))
        engine.evaluate_triggers(state, behavior)
        triggered2 = len(logger.get_events("automation.triggered"))
        # Second evaluation should not trigger due to cooldown
        self.assertEqual(triggered1, triggered2)

    def test_cascade_depth_limit(self):
        engine, _ = _make_engine()
        engine._cascade_depth = MAX_CASCADE_DEPTH
        results = engine.evaluate_triggers({}, {})
        self.assertEqual(results, [])

    def test_trigger_rate_limiting(self):
        engine, _ = _make_engine()
        engine._trigger_timestamps = [time.time()] * MAX_TRIGGERS_PER_MINUTE
        results = engine.evaluate_triggers({}, {})
        self.assertEqual(results, [])

    def test_execution_guard(self):
        engine, logger = _make_engine()
        auto, _ = engine.create_automation(_valid_rule_spec(trigger_type="idle_state"))
        # Simulate already executing
        engine._executing[auto.automation_id] = True
        engine._cooldowns.pop(auto.automation_id, None)
        state = {"recent_activity_level": 0}
        behavior = {"focus_state": "idle"}
        engine.evaluate_triggers(state, behavior)
        triggered = logger.get_events("automation.triggered")
        self.assertEqual(len(triggered), 0)


# ═══════════════════════════════════════════════════════════════════════════
# 8. Behavior Integration
# ═══════════════════════════════════════════════════════════════════════════

class TestBehaviorIntegration(unittest.TestCase):
    def test_suppress_low_priority_during_focus(self):
        engine, _ = _make_engine()
        auto = Automation(priority="low")
        self.assertTrue(engine._should_suppress(auto, "focused"))

    def test_suppress_medium_priority_during_focus(self):
        engine, _ = _make_engine()
        auto = Automation(priority="medium")
        self.assertTrue(engine._should_suppress(auto, "focused"))

    def test_critical_always_passes(self):
        engine, _ = _make_engine()
        auto = Automation(priority="critical")
        self.assertFalse(engine._should_suppress(auto, "focused"))

    def test_high_passes_during_focus(self):
        engine, _ = _make_engine()
        auto = Automation(priority="high")
        self.assertFalse(engine._should_suppress(auto, "focused"))

    def test_no_suppression_when_active(self):
        engine, _ = _make_engine()
        auto = Automation(priority="medium")
        self.assertFalse(engine._should_suppress(auto, "active"))

    def test_queue_and_release(self):
        engine, _ = _make_engine()
        auto = Automation(automation_id="q1", priority="medium")
        engine._enqueue_suppressed(auto)
        self.assertEqual(len(engine._suppressed_queue), 1)
        released = engine._release_suppressed("active")
        self.assertEqual(len(released), 1)
        self.assertEqual(len(engine._suppressed_queue), 0)

    def test_no_release_during_focus(self):
        engine, _ = _make_engine()
        auto = Automation(automation_id="q2", priority="low")
        engine._enqueue_suppressed(auto)
        released = engine._release_suppressed("focused")
        self.assertEqual(len(released), 0)

    def test_dedup_queue(self):
        engine, _ = _make_engine()
        auto = Automation(automation_id="dup1", priority="medium")
        engine._enqueue_suppressed(auto)
        engine._enqueue_suppressed(auto)
        self.assertEqual(len(engine._suppressed_queue), 1)


# ═══════════════════════════════════════════════════════════════════════════
# 9. Performance
# ═══════════════════════════════════════════════════════════════════════════

class TestPerformance(unittest.TestCase):
    def test_max_automations_limit(self):
        engine, _ = _make_engine()
        created = 0
        for i in range(MAX_ACTIVE_AUTOMATIONS):
            auto, err = engine.create_automation({
                "name": f"Routine_{i}_{uuid.uuid4().hex[:6]}",
                "type": "routine",
                "trigger": {"type": "manual"},
                "actions": [{"tool": "snapshot.create", "args": {"reason": f"auto_{i}"}}],
            })
            if auto:
                created += 1
        self.assertEqual(created, MAX_ACTIVE_AUTOMATIONS)
        # Next should fail
        auto, err = engine.create_automation({
            "name": "Over Limit",
            "type": "routine",
            "trigger": {"type": "manual"},
            "actions": [{"tool": "snapshot.list", "args": {"extra": True}}],
        })
        self.assertIsNone(auto)
        self.assertIn("maximum", err.lower())


# ═══════════════════════════════════════════════════════════════════════════
# 10. Determinism
# ═══════════════════════════════════════════════════════════════════════════

class TestDeterminism(unittest.TestCase):
    def test_same_trigger_same_behavior(self):
        engine1, log1 = _make_engine()
        engine2, log2 = _make_engine()
        spec = _valid_rule_spec(trigger_type="idle_state")
        engine1.create_automation(spec)
        engine2.create_automation(spec)
        state = {"recent_activity_level": 0}
        behavior = {"focus_state": "idle"}
        engine1.evaluate_triggers(state, behavior)
        engine2.evaluate_triggers(state, behavior)
        t1 = len(log1.get_events("automation.triggered"))
        t2 = len(log2.get_events("automation.triggered"))
        self.assertEqual(t1, t2)


# ═══════════════════════════════════════════════════════════════════════════
# 11. Observability
# ═══════════════════════════════════════════════════════════════════════════

class TestObservability(unittest.TestCase):
    def test_creation_events(self):
        engine, logger = _make_engine()
        engine.create_automation(_valid_rule_spec())
        events = logger.get_events("automation.created")
        self.assertEqual(len(events), 1)
        self.assertIn("automation_id", events[0]["metadata"])

    def test_rejection_events(self):
        engine, logger = _make_engine()
        engine.create_automation(_valid_rule_spec(name=""))
        events = logger.get_events("automation.rejected")
        self.assertEqual(len(events), 1)

    def test_enable_disable_events(self):
        engine, logger = _make_engine()
        auto, _ = engine.create_automation(_valid_rule_spec())
        engine.disable_automation(auto.automation_id)
        engine.enable_automation(auto.automation_id)
        disabled = logger.get_events("automation.disabled")
        enabled = logger.get_events("automation.enabled")
        self.assertGreaterEqual(len(disabled), 1)
        self.assertGreaterEqual(len(enabled), 1)

    def test_trigger_events(self):
        engine, logger = _make_engine()
        engine.create_automation(_valid_rule_spec(trigger_type="idle_state"))
        engine.evaluate_triggers({"recent_activity_level": 0}, {"focus_state": "idle"})
        triggered = logger.get_events("automation.triggered")
        self.assertGreaterEqual(len(triggered), 1)
        meta = triggered[0]["metadata"]
        self.assertIn("automation_id", meta)
        self.assertIn("timestamp", meta)


# ═══════════════════════════════════════════════════════════════════════════
# 12. Explainability
# ═══════════════════════════════════════════════════════════════════════════

class TestExplainability(unittest.TestCase):
    def test_explain_existing(self):
        engine, _ = _make_engine()
        auto, _ = engine.create_automation(_valid_rule_spec())
        expl = engine.explain_automation(auto.automation_id)
        self.assertFalse(expl["incomplete"])
        self.assertEqual(expl["name"], "Test Rule")
        self.assertIn("trigger_condition", expl)
        self.assertIn("actions_summary", expl)
        self.assertIn("confidence_score", expl)

    def test_explain_nonexistent(self):
        engine, _ = _make_engine()
        expl = engine.explain_automation("no-id")
        self.assertTrue(expl["incomplete"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
