#!/usr/bin/env python3
"""
Phase 2 Hardening Tests — Execution Engine, Safety, Rollback, Confidence,
Explainability, Process Tagging, Concurrency, Observability, Security
i am gopal, gopal singh, helloooooooo
Comprehensive test suite validating:
  - Deterministic execution ordering
  - Blocked unsafe actions (filesystem, commands, injection)
  - Rollback correctness & idempotency
  - Confidence routing correctness
  - Explainability completeness
  - Process tagging lifecycle
  - Timeout handling
  - Concurrency limits
  - Input sanitization
  - Privilege escalation prevention
  - Structured result objects
  - Observability event emission
"""
import math
import os
import sys
import json
import time
import shutil
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch, PropertyMock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from anion_exec import (
    ExecutionEngine,
    ExecutionResult,
    ConfidenceRouter,
    ExplainabilityStore,
    ProcessTagger,
    RollbackManager,
    validate_path,
    sanitize_path,
    check_dangerous_command,
    classify_action_risk,
    assert_not_root,
    DEFAULT_BLOCKED_PATHS,
    _SAFE_COMMANDS_SET,
)


class MockBus:
    """Mock D-Bus for testing without real services."""
    def get(self, service_name, *args):
        mock = MagicMock()
        mock.Search.return_value = "[]"
        mock.GetRecentContexts.return_value = "[]"
        mock.StartScan.return_value = "{}"
        mock.GetDuplicates.return_value = "{}"
        return mock


# ═══════════════════════════════════════════════════════════════════════════
# PART 1: Deterministic Execution Tests
# ═══════════════════════════════════════════════════════════════════════════

class DeterministicExecutionTest(unittest.TestCase):
    """Verify deterministic execution ordering and structured results."""

    def setUp(self):
        self.bus = MockBus()
        self.engine = ExecutionEngine(self.bus)
        self.engine.event_logger = None  # Disable event logging for tests

    def test_same_plan_produces_same_sequence(self):
        """Same plan input must always produce identical action sequences."""
        plan = {
            "id": "test-det-1",
            "steps": [
                {"tool": "system.run_safe_command", "args": {"command": "echo a"}, "step_index": 1},
                {"tool": "system.run_safe_command", "args": {"command": "echo b"}, "step_index": 0},
                {"tool": "system.run_safe_command", "args": {"command": "echo c"}, "step_index": 2},
            ]
        }

        results = []
        for _ in range(3):
            completed = threading.Event()
            captured_steps = []

            def cb(status, steps):
                captured_steps.extend([s.get("output", "") for s in steps])
                completed.set()

            # Reset idempotency guard
            self.engine._executed_actions.clear()
            self.engine.execute_plan(dict(plan), callback=cb)
            completed.wait(timeout=10)
            results.append(list(captured_steps))

        # All 3 runs must produce identical output order
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[1], results[2])
        # Step_index 0 (echo b) must come first
        self.assertIn("b", results[0][0])

    def test_stable_sorting_with_duplicate_indices(self):
        """Steps with same index must maintain insertion order (stable sort)."""
        plan = {
            "id": "test-stable",
            "steps": [
                {"tool": "system.run_safe_command", "args": {"command": "echo first"}, "step_index": 0},
                {"tool": "system.run_safe_command", "args": {"command": "echo second"}, "step_index": 0},
            ]
        }

        completed = threading.Event()
        captured = []

        def cb(status, steps):
            captured.extend(steps)
            completed.set()

        self.engine.execute_plan(plan, callback=cb)
        completed.wait(timeout=10)

        self.assertEqual(len(captured), 2)
        self.assertIn("first", captured[0].get("output", ""))
        self.assertIn("second", captured[1].get("output", ""))

    def test_structured_result_object(self):
        """ExecutionResult must have all required fields."""
        r = ExecutionResult(
            status="success",
            action_id="test-123",
            outputs="hello",
            latency_ms=42,
            tool="echo",
            confidence=0.95,
            route_mode="auto",
        )
        d = r.to_dict()
        self.assertEqual(d["status"], "success")
        self.assertEqual(d["action_id"], "test-123")
        self.assertEqual(d["outputs"], "hello")
        self.assertIn("error", d)
        self.assertIn("latency_ms", d)
        self.assertIn("tool", d)
        self.assertIn("confidence", d)
        self.assertIn("route_mode", d)

    def test_no_silent_failures(self):
        """Every execution must return a result, even on failure."""
        plan = {
            "id": "test-fail",
            "steps": [
                {"tool": "unknown_tool_xyz", "args": {}},
            ]
        }

        completed = threading.Event()
        captured_status = []

        def cb(status, steps):
            captured_status.append(status)
            completed.set()

        self.engine.execute_plan(plan, callback=cb)
        completed.wait(timeout=10)

        self.assertEqual(captured_status[0], "FAILED")

    def test_idempotency_guard(self):
        """Same action_id must not execute twice."""
        action_id = "idem-test-001"

        # Execute first time
        plan1 = {
            "id": "test-idem",
            "steps": [
                {"tool": "system.run_safe_command", "args": {"command": "echo hello"},
                 "action_id": action_id},
            ]
        }
        completed1 = threading.Event()
        def cb1(status, steps): completed1.set()
        self.engine.execute_plan(plan1, callback=cb1)
        completed1.wait(timeout=10)

        # Verify the action_id was tracked
        with self.engine._executed_lock:
            self.assertIn(action_id, self.engine._executed_actions)

        # Execute same action_id again — step should be idempotent skip
        plan2 = {
            "id": "test-idem-2",
            "steps": [
                {"tool": "system.run_safe_command", "args": {"command": "echo hello"},
                 "action_id": action_id},
            ]
        }
        completed2 = threading.Event()
        captured = []
        def cb2(status, steps):
            captured.extend(steps)
            completed2.set()
        self.engine.execute_plan(plan2, callback=cb2)
        completed2.wait(timeout=10)

        # The step should have been skipped with idempotent output
        self.assertIn("idempotent skip", captured[0].get("output", ""))


# ═══════════════════════════════════════════════════════════════════════════
# PART 2: Safety Layer Tests
# ═══════════════════════════════════════════════════════════════════════════

class SafetyLayerTest(unittest.TestCase):
    """Test filesystem protection, command filtering, and permission gating."""

    def test_block_root_path(self):
        """Operations on / must be blocked."""
        self.assertFalse(validate_path("/"))

    def test_block_etc(self):
        """Operations on /etc must be blocked."""
        self.assertFalse(validate_path("/etc/passwd"))
        self.assertFalse(validate_path("/etc"))

    def test_block_bin(self):
        """Operations on /bin must be blocked."""
        self.assertFalse(validate_path("/bin/bash"))

    def test_block_usr(self):
        """Operations on /usr must be blocked."""
        self.assertFalse(validate_path("/usr/local/bin"))

    def test_block_dev(self):
        """Operations on /dev must be blocked."""
        self.assertFalse(validate_path("/dev/sda"))

    def test_block_sys(self):
        """Operations on /sys must be blocked."""
        self.assertFalse(validate_path("/sys/class"))

    def test_block_proc(self):
        """Operations on /proc must be blocked."""
        self.assertFalse(validate_path("/proc/1/status"))

    def test_allow_home_path(self):
        """User home paths should be allowed."""
        self.assertTrue(validate_path(os.path.expanduser("~/Documents/test.txt")))
        self.assertTrue(validate_path(os.path.expanduser("~/test_dir")))

    def test_block_path_traversal(self):
        """Path traversal with .. must be blocked."""
        self.assertFalse(validate_path("../../etc/passwd"))
        self.assertFalse(validate_path("/home/user/../../../etc/passwd"))

    def test_block_null_bytes(self):
        """Null bytes in paths must be blocked."""
        self.assertFalse(validate_path("/home/user\x00/file"))

    def test_block_empty_path(self):
        """Empty paths must be blocked."""
        self.assertFalse(validate_path(""))
        self.assertFalse(validate_path("   "))

    def test_configurable_blocked_paths(self):
        """Custom blocked paths list should work."""
        custom = ["/custom/blocked"]
        self.assertFalse(validate_path("/custom/blocked/file", custom))
        self.assertTrue(validate_path("/home/user/file", custom))

    def test_sanitize_path(self):
        """Path sanitization removes null bytes and resolves."""
        p = sanitize_path("~/test\x00file")
        self.assertNotIn("\x00", p)
        self.assertTrue(os.path.isabs(p))

    def test_sanitize_empty(self):
        """Empty path sanitization returns empty."""
        self.assertEqual(sanitize_path(""), "")

    # ── Dangerous command detection ──

    def test_detect_rm_rf_root(self):
        """rm -rf / must be detected."""
        self.assertIsNotNone(check_dangerous_command("rm -rf /"))
        self.assertIsNotNone(check_dangerous_command("rm -rf /*"))
        self.assertIsNotNone(check_dangerous_command("rm -fr /"))

    def test_detect_fork_bomb(self):
        """Fork bombs must be detected."""
        self.assertIsNotNone(check_dangerous_command(":(){ :|:& };:"))

    def test_detect_dd_overwrite(self):
        """dd overwrite of system devices must be detected."""
        self.assertIsNotNone(check_dangerous_command("dd if=/dev/zero of=/dev/sda"))

    def test_detect_mkfs(self):
        """mkfs must be detected."""
        self.assertIsNotNone(check_dangerous_command("mkfs.ext4 /dev/sda1"))

    def test_detect_wipefs(self):
        """wipefs must be detected."""
        self.assertIsNotNone(check_dangerous_command("wipefs -a /dev/sda"))

    def test_safe_commands_pass(self):
        """Safe commands should not trigger danger detection."""
        self.assertIsNone(check_dangerous_command("ls -la"))
        self.assertIsNone(check_dangerous_command("echo hello"))
        self.assertIsNone(check_dangerous_command("cat /home/user/file.txt"))

    def test_empty_command_detected(self):
        """Empty commands should be flagged."""
        self.assertIsNotNone(check_dangerous_command(""))

    # ── Action risk classification ──

    def test_classify_safe_actions(self):
        """Read-only tools are classified as safe."""
        self.assertEqual(classify_action_risk("search.query", {}), "safe")
        self.assertEqual(classify_action_risk("context.get_recent", {}), "safe")
        self.assertEqual(classify_action_risk("fs.open_file", {}), "safe")

    def test_classify_sensitive_actions(self):
        """File operations with safe paths are sensitive."""
        self.assertEqual(
            classify_action_risk("fs.create_dir", {"path": os.path.expanduser("~/test")}),
            "sensitive")

    def test_classify_dangerous_actions(self):
        """Operations targeting system paths are dangerous."""
        self.assertEqual(
            classify_action_risk("fs.create_dir", {"path": "/etc/test"}),
            "dangerous")
        self.assertEqual(
            classify_action_risk("system.run_safe_command", {"command": "rm -rf /"}),
            "dangerous")

    # ── Privilege escalation ──

    def test_not_root_assertion(self):
        """assert_not_root should not raise for normal users."""
        if os.geteuid() != 0:
            # Should not raise
            assert_not_root()
        else:
            with self.assertRaises(PermissionError):
                assert_not_root()

    # ── Safety blocking in execution ──

    def test_execution_blocks_unsafe_path(self):
        """Execution engine must block operations on /etc."""
        bus = MockBus()
        engine = ExecutionEngine(bus)
        engine.event_logger = None

        plan = {
            "id": "test-block",
            "steps": [
                {"tool": "fs.create_dir", "args": {"path": "/etc/test_blocked"}},
            ]
        }

        completed = threading.Event()
        captured_status = []

        def cb(status, steps):
            captured_status.append(status)
            completed.set()

        engine.execute_plan(plan, callback=cb)
        completed.wait(timeout=10)

        self.assertEqual(captured_status[0], "FAILED")

    def test_execution_blocks_dangerous_command(self):
        """Execution engine must block rm -rf / type commands."""
        bus = MockBus()
        engine = ExecutionEngine(bus)
        engine.event_logger = None

        plan = {
            "id": "test-block-cmd",
            "steps": [
                {"tool": "system.run_safe_command",
                 "args": {"command": "rm -rf /"}},
            ]
        }

        completed = threading.Event()
        captured_status = []

        def cb(status, steps):
            captured_status.append(status)
            completed.set()

        engine.execute_plan(plan, callback=cb)
        completed.wait(timeout=10)

        self.assertEqual(captured_status[0], "FAILED")

    def test_shell_injection_blocked(self):
        """Shell metacharacters in arguments must be blocked."""
        bus = MockBus()
        engine = ExecutionEngine(bus)
        engine.event_logger = None

        plan = {
            "id": "test-inject",
            "steps": [
                {"tool": "system.run_safe_command",
                 "args": {"command": "echo hello; rm -rf /"}},
            ]
        }

        completed = threading.Event()
        captured_status = []

        def cb(status, steps):
            captured_status.append(status)
            completed.set()

        engine.execute_plan(plan, callback=cb)
        completed.wait(timeout=10)

        self.assertEqual(captured_status[0], "FAILED")

    def test_non_allowlisted_command_blocked(self):
        """Commands not in allowlist must be blocked."""
        bus = MockBus()
        engine = ExecutionEngine(bus)
        engine.event_logger = None

        plan = {
            "id": "test-allowlist",
            "steps": [
                {"tool": "system.run_safe_command",
                 "args": {"command": "curl http://evil.com"}},
            ]
        }

        completed = threading.Event()
        captured_status = []

        def cb(status, steps):
            captured_status.append(status)
            completed.set()

        engine.execute_plan(plan, callback=cb)
        completed.wait(timeout=10)

        self.assertEqual(captured_status[0], "FAILED")


# ═══════════════════════════════════════════════════════════════════════════
# PART 3: Rollback System Tests
# ═══════════════════════════════════════════════════════════════════════════

class RollbackSystemTest(unittest.TestCase):
    """Test state capture, idempotent rollback, and partial failure handling."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.manager = RollbackManager(event_logger=None)

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_create_dir_rollback(self):
        """Rollback of fs.create_dir should remove the created directory."""
        test_dir = os.path.join(self.tmpdir, "rollback_test_dir")
        action_id = "rb-test-001"

        # Capture pre-state
        self.manager.capture_pre_state(action_id, "fs.create_dir", {"path": test_dir})

        # Simulate action
        os.makedirs(test_dir, exist_ok=True)
        self.assertTrue(os.path.isdir(test_dir))

        # Rollback
        result = self.manager.rollback(action_id)
        self.assertTrue(result["ok"])
        self.assertEqual(result["result"], "success")
        self.assertFalse(os.path.exists(test_dir))

    def test_move_rollback(self):
        """Rollback of fs.move should restore the file to original location."""
        src = os.path.join(self.tmpdir, "original.txt")
        dst = os.path.join(self.tmpdir, "moved.txt")
        action_id = "rb-test-002"

        # Create source file
        with open(src, "w") as f:
            f.write("test content")

        # Capture pre-state
        self.manager.capture_pre_state(action_id, "fs.move", {"src": src, "dest": dst})

        # Simulate action
        shutil.move(src, dst)
        self.assertFalse(os.path.exists(src))
        self.assertTrue(os.path.exists(dst))

        # Rollback
        result = self.manager.rollback(action_id)
        self.assertTrue(result["ok"])
        self.assertTrue(os.path.exists(src))
        self.assertFalse(os.path.exists(dst))

    def test_idempotent_rollback(self):
        """Multiple rollback calls must not corrupt state."""
        test_dir = os.path.join(self.tmpdir, "idem_dir")
        action_id = "rb-test-003"

        self.manager.capture_pre_state(action_id, "fs.create_dir", {"path": test_dir})
        os.makedirs(test_dir, exist_ok=True)

        # First rollback
        r1 = self.manager.rollback(action_id)
        self.assertTrue(r1["ok"])
        self.assertEqual(r1["result"], "success")

        # Second rollback — should be no-op
        r2 = self.manager.rollback(action_id)
        self.assertTrue(r2["ok"])
        self.assertEqual(r2["result"], "already_rolled_back")
        self.assertEqual(r2["duration_ms"], 0)

        # Third rollback — still no-op
        r3 = self.manager.rollback(action_id)
        self.assertTrue(r3["ok"])
        self.assertEqual(r3["result"], "already_rolled_back")

    def test_rollback_no_snapshot(self):
        """Rollback without captured state should return error."""
        result = self.manager.rollback("nonexistent-action")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "no_snapshot_found")

    def test_rollback_preserves_non_empty_dir(self):
        """Create dir rollback should not delete dirs with user content."""
        test_dir = os.path.join(self.tmpdir, "has_content")
        action_id = "rb-test-004"

        self.manager.capture_pre_state(action_id, "fs.create_dir", {"path": test_dir})
        os.makedirs(test_dir, exist_ok=True)

        # User creates content inside
        with open(os.path.join(test_dir, "user_file.txt"), "w") as f:
            f.write("user data")

        # Rollback should NOT delete the dir (it's not empty)
        result = self.manager.rollback(action_id)
        self.assertTrue(result["ok"])
        # Dir still exists because it has content
        self.assertTrue(os.path.exists(test_dir))

    def test_rollback_result_has_duration(self):
        """Rollback results must include duration_ms."""
        action_id = "rb-test-005"
        test_dir = os.path.join(self.tmpdir, "dur_test")

        self.manager.capture_pre_state(action_id, "fs.create_dir", {"path": test_dir})
        os.makedirs(test_dir, exist_ok=True)

        result = self.manager.rollback(action_id)
        self.assertIn("duration_ms", result)
        self.assertIsInstance(result["duration_ms"], int)
        self.assertGreaterEqual(result["duration_ms"], 0)

    def test_get_snapshot(self):
        """get_snapshot should return captured pre-state."""
        action_id = "rb-test-006"
        self.manager.capture_pre_state(action_id, "fs.create_dir", {"path": "/tmp/test"})

        snap = self.manager.get_snapshot(action_id)
        self.assertIsNotNone(snap)
        self.assertEqual(snap["tool"], "fs.create_dir")
        self.assertIn("captured_at", snap)

    def test_get_snapshot_missing(self):
        """get_snapshot for unknown action returns None."""
        self.assertIsNone(self.manager.get_snapshot("nonexistent"))


# ═══════════════════════════════════════════════════════════════════════════
# PART 4: Confidence Scoring Tests
# ═══════════════════════════════════════════════════════════════════════════

class ConfidenceScoringTest(unittest.TestCase):
    """Test deterministic confidence scoring and threshold routing."""

    def test_deterministic_score(self):
        """Same input must yield same confidence score."""
        args = {"command": "echo hello"}
        score1 = ConfidenceRouter.compute_confidence("system.run_safe_command", args)
        score2 = ConfidenceRouter.compute_confidence("system.run_safe_command", args)
        score3 = ConfidenceRouter.compute_confidence("system.run_safe_command", args)

        self.assertEqual(score1, score2)
        self.assertEqual(score2, score3)

    def test_range_enforcement(self):
        """Confidence must be clamped to 0.0–1.0."""
        for tool in ["search.query", "fs.create_dir", "fs.move", "system.run_safe_command",
                      "unknown_tool", "context.get_recent"]:
            score = ConfidenceRouter.compute_confidence(tool, {})
            self.assertGreaterEqual(score, 0.0, f"{tool}: score {score} < 0.0")
            self.assertLessEqual(score, 1.0, f"{tool}: score {score} > 1.0")

    def test_safe_tools_high_confidence(self):
        """Read-only tools should have high confidence."""
        score = ConfidenceRouter.compute_confidence("search.query", {})
        self.assertGreater(score, 0.8)

        score = ConfidenceRouter.compute_confidence("context.get_recent", {})
        self.assertGreater(score, 0.8)

    def test_dangerous_tools_low_confidence(self):
        """Dangerous actions should have low confidence."""
        score = ConfidenceRouter.compute_confidence("fs.create_dir", {"path": "/etc/test"})
        self.assertLess(score, 0.4)

    def test_routing_auto(self):
        """Confidence > 0.8 routes to auto execution."""
        self.assertEqual(ConfidenceRouter.route(0.85), "auto")
        self.assertEqual(ConfidenceRouter.route(0.95), "auto")
        self.assertEqual(ConfidenceRouter.route(1.0), "auto")

    def test_routing_confirm(self):
        """Confidence 0.4–0.8 routes to confirmation."""
        self.assertEqual(ConfidenceRouter.route(0.5), "confirm")
        self.assertEqual(ConfidenceRouter.route(0.7), "confirm")
        self.assertEqual(ConfidenceRouter.route(0.4), "confirm")

    def test_routing_suggest(self):
        """Confidence < 0.4 routes to suggestion only."""
        self.assertEqual(ConfidenceRouter.route(0.3), "suggest")
        self.assertEqual(ConfidenceRouter.route(0.1), "suggest")
        self.assertEqual(ConfidenceRouter.route(0.0), "suggest")

    def test_route_clamps_input(self):
        """Route should handle out-of-range confidence gracefully."""
        self.assertEqual(ConfidenceRouter.route(-0.5), "suggest")
        self.assertEqual(ConfidenceRouter.route(1.5), "auto")

    def test_allowlisted_command_boosts_confidence(self):
        """Commands in allowlist should get a confidence boost."""
        safe_score = ConfidenceRouter.compute_confidence(
            "system.run_safe_command", {"command": "echo hello"})
        # echo is in allowlist, base is 0.75 * 0.8 + 0.15 = 0.75
        self.assertGreater(safe_score, 0.5)


# ═══════════════════════════════════════════════════════════════════════════
# PART 5: Explainability Tests
# ═══════════════════════════════════════════════════════════════════════════

class ExplainabilityTest(unittest.TestCase):
    """Test explanation recording, query safety, and missing data handling."""

    def setUp(self):
        self.store = ExplainabilityStore(event_logger=None)

    def test_record_and_explain(self):
        """Recorded explanation should be retrievable."""
        self.store.record(
            action_id="exp-001",
            intent_source="plan:test",
            reasoning="Test explanation for echo command",
            contributing_events=["event-1", "event-2"],
            confidence=0.85,
            tool="system.run_safe_command",
            args={"command": "echo hello"},
        )

        result = self.store.explain("exp-001")
        self.assertEqual(result["action_id"], "exp-001")
        self.assertEqual(result["intent_source"], "plan:test")
        self.assertIn("Test explanation", result["reasoning_summary"])
        self.assertEqual(len(result["contributing_events"]), 2)
        self.assertAlmostEqual(result["confidence_score"], 0.85, places=2)
        self.assertFalse(result["incomplete"])

    def test_explain_missing_action(self):
        """Explaining a non-existent action returns incomplete result."""
        result = self.store.explain("nonexistent-action")
        self.assertTrue(result["incomplete"])
        self.assertEqual(result["error"], "not_found")
        self.assertEqual(result["action_id"], "nonexistent-action")

    def test_explain_never_crashes(self):
        """explain() must never raise an exception."""
        # Even with corrupted internal state
        self.store._store = None  # Corrupt state
        result = self.store.explain("test")
        # Should return error dict, not crash
        self.assertIn("action_id", result)
        self.assertTrue(result.get("incomplete", True))

    def test_size_limit_truncation(self):
        """Large explanations should be truncated to MAX_EXPLANATION_SIZE."""
        huge_reasoning = "x" * 10000
        self.store.record(
            action_id="exp-big",
            intent_source="plan:test",
            reasoning=huge_reasoning,
            contributing_events=[f"event-{i}" for i in range(100)],
            confidence=0.5,
        )

        result = self.store.explain("exp-big")
        # Reasoning should be truncated
        self.assertLess(len(result["reasoning_summary"]), 1100)
        # Contributing events limited
        self.assertLessEqual(len(result["contributing_events"]), 20)

    def test_confidence_clamped(self):
        """Confidence in explanations should be clamped to 0.0–1.0."""
        self.store.record(action_id="exp-clamp", confidence=1.5)
        result = self.store.explain("exp-clamp")
        self.assertLessEqual(result["confidence_score"], 1.0)

        self.store.record(action_id="exp-clamp2", confidence=-0.5)
        result = self.store.explain("exp-clamp2")
        self.assertGreaterEqual(result["confidence_score"], 0.0)

    def test_partial_explanation(self):
        """Missing optional fields should still produce valid result."""
        self.store.record(action_id="exp-partial")
        result = self.store.explain("exp-partial")
        self.assertFalse(result["incomplete"])
        self.assertIn("action_id", result)
        self.assertEqual(result["intent_source"], "")


# ═══════════════════════════════════════════════════════════════════════════
# PART 6: Process Tagging Tests
# ═══════════════════════════════════════════════════════════════════════════

class ProcessTaggingTest(unittest.TestCase):
    """Test PID mapping, lookup safety, cleanup, and race conditions."""

    def setUp(self):
        self.tagger = ProcessTagger(event_logger=None)

    def test_tag_and_lookup(self):
        """Tagged process should be retrievable."""
        pid = os.getpid()  # Use current process (guaranteed alive)
        self.assertTrue(self.tagger.tag(pid, "intent-001", "action-001"))

        ctx = self.tagger.get_process_context(pid)
        self.assertTrue(ctx["found"])
        self.assertEqual(ctx["intent_id"], "intent-001")
        self.assertEqual(ctx["action_id"], "action-001")
        self.assertTrue(ctx["alive"])

    def test_lookup_unknown_pid(self):
        """Looking up unknown PID must return structured not_found, not crash."""
        ctx = self.tagger.get_process_context(999999999)
        self.assertFalse(ctx["found"])
        self.assertEqual(ctx["pid"], 999999999)

    def test_lookup_never_crashes(self):
        """get_process_context must never raise an exception."""
        # Negative PID
        ctx = self.tagger.get_process_context(-1)
        self.assertFalse(ctx["found"])

        # Zero PID
        ctx = self.tagger.get_process_context(0)
        self.assertIn("found", ctx)

    def test_cleanup_stale_entries(self):
        """Cleanup should remove entries for dead processes."""
        # Tag a fake PID that's definitely dead
        fake_pid = 99999998
        self.tagger.tag(fake_pid, "intent-stale")

        # Verify it's tagged
        ctx = self.tagger.get_process_context(fake_pid)
        self.assertTrue(ctx["found"])

        # Cleanup
        removed = self.tagger.cleanup()
        self.assertGreaterEqual(removed, 1)

        # Verify it's gone
        ctx = self.tagger.get_process_context(fake_pid)
        self.assertFalse(ctx["found"])

    def test_explicit_removal(self):
        """Explicit removal should work."""
        pid = os.getpid()
        self.tagger.tag(pid, "intent-rm")
        self.assertTrue(self.tagger.remove(pid))
        self.assertFalse(self.tagger.remove(pid))  # Already removed

    def test_remove_nonexistent(self):
        """Removing nonexistent PID returns False, no crash."""
        self.assertFalse(self.tagger.remove(999999997))

    def test_concurrent_tagging(self):
        """Concurrent tagging should not corrupt state."""
        errors = []

        def tag_worker(i):
            try:
                self.tagger.tag(os.getpid() + i, f"intent-{i}", f"action-{i}")
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=tag_worker, args=(i,)) for i in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5)

        self.assertEqual(errors, [])

    def test_race_condition_process_exit_before_tag(self):
        """Tagging a process that exited before tag completes should not crash."""
        import subprocess
        # Start and immediately kill a process
        proc = subprocess.Popen(["sleep", "0"])
        proc.wait()
        dead_pid = proc.pid

        # Tagging dead process should still succeed (records it)
        result = self.tagger.tag(dead_pid, "intent-race")
        self.assertTrue(result)


# ═══════════════════════════════════════════════════════════════════════════
# PART 7: Timeout Handling Tests
# ═══════════════════════════════════════════════════════════════════════════

class TimeoutHandlingTest(unittest.TestCase):
    """Test per-action and global plan timeout enforcement."""

    def setUp(self):
        self.bus = MockBus()
        self.engine = ExecutionEngine(self.bus)
        self.engine.event_logger = None

    def test_command_timeout(self):
        """Long-running commands should be terminated on timeout."""
        plan = {
            "id": "test-timeout",
            "steps": [
                {"tool": "system.run_safe_command",
                 "args": {"command": "cat /dev/urandom", "timeout": 1}},
            ]
        }

        completed = threading.Event()
        captured_steps = []

        def cb(status, steps):
            captured_steps.extend(steps)
            completed.set()

        self.engine.execute_plan(plan, callback=cb)
        completed.wait(timeout=10)

        self.assertIn(captured_steps[0].get("status"), ("failed", "timeout"))

    def test_sleep_cap(self):
        """Sleep tool should cap at 60 seconds."""
        bus = MockBus()
        engine = ExecutionEngine(bus)
        engine.event_logger = None

        plan = {
            "id": "test-sleep-cap",
            "steps": [
                {"tool": "system.sleep", "args": {"seconds": 1}},  # Should work
            ]
        }

        completed = threading.Event()
        captured = []

        def cb(status, steps):
            captured.append(status)
            completed.set()

        engine.execute_plan(plan, callback=cb)
        completed.wait(timeout=10)

        self.assertEqual(captured[0], "COMPLETED")


# ═══════════════════════════════════════════════════════════════════════════
# PART 8: Concurrency Tests
# ═══════════════════════════════════════════════════════════════════════════

class ConcurrencyTest(unittest.TestCase):
    """Test concurrency limits and non-blocking behavior."""

    def test_semaphore_exists(self):
        """Engine must have a concurrency semaphore."""
        bus = MockBus()
        engine = ExecutionEngine(bus)
        self.assertIsNotNone(engine._action_semaphore)

    def test_execution_is_non_blocking(self):
        """execute_plan must return immediately (non-blocking)."""
        bus = MockBus()
        engine = ExecutionEngine(bus)
        engine.event_logger = None

        plan = {
            "id": "test-nonblock",
            "steps": [
                {"tool": "system.sleep", "args": {"seconds": 2}},
            ]
        }

        t0 = time.time()
        engine.execute_plan(plan)
        elapsed = time.time() - t0

        # Must return within 100ms (it's non-blocking)
        self.assertLess(elapsed, 0.1)


# ═══════════════════════════════════════════════════════════════════════════
# PART 9: Input Sanitization & Security Tests
# ═══════════════════════════════════════════════════════════════════════════

class InputSanitizationTest(unittest.TestCase):
    """Test input sanitization and injection prevention."""

    def test_pipe_injection(self):
        """Pipe characters in commands must be blocked."""
        bus = MockBus()
        engine = ExecutionEngine(bus)
        engine.event_logger = None

        plan = {
            "id": "test-pipe",
            "steps": [
                {"tool": "system.run_safe_command",
                 "args": {"command": "echo hello | rm -rf /"}},
            ]
        }

        completed = threading.Event()
        captured = []

        def cb(status, steps):
            captured.append(status)
            completed.set()

        engine.execute_plan(plan, callback=cb)
        completed.wait(timeout=10)

        self.assertEqual(captured[0], "FAILED")

    def test_backtick_injection(self):
        """Backtick command substitution must be blocked."""
        bus = MockBus()
        engine = ExecutionEngine(bus)
        engine.event_logger = None

        plan = {
            "id": "test-backtick",
            "steps": [
                {"tool": "system.run_safe_command",
                 "args": {"command": "echo `whoami`"}},
            ]
        }

        completed = threading.Event()
        captured = []

        def cb(status, steps):
            captured.append(status)
            completed.set()

        engine.execute_plan(plan, callback=cb)
        completed.wait(timeout=10)

        self.assertEqual(captured[0], "FAILED")

    def test_dollar_injection(self):
        """Dollar command substitution must be blocked."""
        bus = MockBus()
        engine = ExecutionEngine(bus)
        engine.event_logger = None

        plan = {
            "id": "test-dollar",
            "steps": [
                {"tool": "system.run_safe_command",
                 "args": {"command": "echo $(whoami)"}},
            ]
        }

        completed = threading.Event()
        captured = []

        def cb(status, steps):
            captured.append(status)
            completed.set()

        engine.execute_plan(plan, callback=cb)
        completed.wait(timeout=10)

        self.assertEqual(captured[0], "FAILED")

    def test_path_traversal_in_fs_ops(self):
        """Path traversal in filesystem ops must be blocked."""
        bus = MockBus()
        engine = ExecutionEngine(bus)
        engine.event_logger = None

        plan = {
            "id": "test-traversal",
            "steps": [
                {"tool": "fs.create_dir",
                 "args": {"path": "../../../../../../etc/evil"}},
            ]
        }

        completed = threading.Event()
        captured = []

        def cb(status, steps):
            captured.append(status)
            completed.set()

        engine.execute_plan(plan, callback=cb)
        completed.wait(timeout=10)

        self.assertEqual(captured[0], "FAILED")


# ═══════════════════════════════════════════════════════════════════════════
# PART 10: Observability Tests
# ═══════════════════════════════════════════════════════════════════════════

class ObservabilityTest(unittest.TestCase):
    """Test that all required events are emitted with correct structure."""

    def setUp(self):
        self.bus = MockBus()
        self.engine = ExecutionEngine(self.bus)
        self.captured_events = []

        # Mock event logger to capture events
        mock_logger = MagicMock()
        def capture_event(source, event, meta):
            self.captured_events.append({"source": source, "event": event, "meta": meta})
        mock_logger.log_event = capture_event
        self.engine.event_logger = mock_logger

    def test_action_executed_event(self):
        """action.executed event must be emitted on success."""
        plan = {
            "id": "test-obs-exec",
            "steps": [
                {"tool": "system.run_safe_command", "args": {"command": "echo hello"}},
            ]
        }

        completed = threading.Event()
        def cb(s, st): completed.set()
        self.engine.execute_plan(plan, callback=cb)
        completed.wait(timeout=10)

        exec_events = [e for e in self.captured_events if e["event"] == "action.executed"]
        self.assertGreaterEqual(len(exec_events), 1)
        meta = exec_events[0]["meta"]
        self.assertIn("action_id", meta)
        self.assertIn("latency_ms", meta)
        self.assertIn("tool", meta)

    def test_action_routed_event(self):
        """action.routed event must be emitted with mode."""
        plan = {
            "id": "test-obs-route",
            "steps": [
                {"tool": "system.run_safe_command", "args": {"command": "echo routed"}},
            ]
        }

        completed = threading.Event()
        def cb(s, st): completed.set()
        self.engine.execute_plan(plan, callback=cb)
        completed.wait(timeout=10)

        route_events = [e for e in self.captured_events if e["event"] == "action.routed"]
        self.assertGreaterEqual(len(route_events), 1)
        meta = route_events[0]["meta"]
        self.assertIn("mode", meta)
        self.assertIn(meta["mode"], ("auto", "confirm", "suggest"))
        self.assertIn("confidence", meta)

    def test_action_failed_event(self):
        """action.failed event must be emitted on failure."""
        plan = {
            "id": "test-obs-fail",
            "steps": [
                {"tool": "unknown_tool", "args": {}},
            ]
        }

        completed = threading.Event()
        def cb(s, st): completed.set()
        self.engine.execute_plan(plan, callback=cb)
        completed.wait(timeout=10)

        fail_events = [e for e in self.captured_events if e["event"] == "action.failed"]
        self.assertGreaterEqual(len(fail_events), 1)
        meta = fail_events[0]["meta"]
        self.assertIn("error", meta)
        self.assertIn("action_id", meta)

    def test_action_blocked_event(self):
        """action.blocked event must be emitted for safety violations."""
        plan = {
            "id": "test-obs-block",
            "steps": [
                {"tool": "fs.create_dir", "args": {"path": "/etc/blocked_test"}},
            ]
        }

        completed = threading.Event()
        def cb(s, st): completed.set()
        self.engine.execute_plan(plan, callback=cb)
        completed.wait(timeout=10)

        # The action is classified as dangerous, so it should be blocked
        # OR it fails with "Unsafe path blocked" — either way, a failure event is emitted
        all_events = [e["event"] for e in self.captured_events]
        has_block_or_fail = any(
            ev in ("action.blocked", "action.failed") for ev in all_events
        )
        self.assertTrue(has_block_or_fail, f"Expected block/fail event, got: {all_events}")

    def test_exec_started_finished_events(self):
        """exec.started and exec.finished events must be emitted."""
        plan = {
            "id": "test-obs-lifecycle",
            "steps": [
                {"tool": "system.run_safe_command", "args": {"command": "echo lifecycle"}},
            ]
        }

        completed = threading.Event()
        def cb(s, st): completed.set()
        self.engine.execute_plan(plan, callback=cb)
        completed.wait(timeout=10)

        event_names = [e["event"] for e in self.captured_events]
        self.assertIn("exec.started", event_names)
        self.assertIn("exec.finished", event_names)

    def test_rollback_events(self):
        """Rollback events must be emitted."""
        mock_logger = MagicMock()
        events = []
        def capture(source, event, meta):
            events.append({"event": event, "meta": meta})
        mock_logger.log_event = capture

        mgr = RollbackManager(event_logger=mock_logger)
        tmpdir = tempfile.mkdtemp()
        try:
            test_dir = os.path.join(tmpdir, "rb_event_test")
            mgr.capture_pre_state("rb-ev-001", "fs.create_dir", {"path": test_dir})
            os.makedirs(test_dir, exist_ok=True)
            mgr.rollback("rb-ev-001")

            rb_events = [e for e in events if e["event"] == "rollback.executed"]
            self.assertGreaterEqual(len(rb_events), 1)
            self.assertIn("action_id", rb_events[0]["meta"])
            self.assertIn("duration_ms", rb_events[0]["meta"])
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

    def test_explain_events(self):
        """Explain events must be emitted."""
        mock_logger = MagicMock()
        events = []
        def capture(source, event, meta):
            events.append({"event": event, "meta": meta})
        mock_logger.log_event = capture

        store = ExplainabilityStore(event_logger=mock_logger)
        store.record(action_id="exp-ev-001", reasoning="test")
        store.explain("exp-ev-001")

        event_names = [e["event"] for e in events]
        self.assertIn("explain.requested", event_names)
        self.assertIn("explain.generated", event_names)

    def test_process_tag_events(self):
        """Process tag events must be emitted."""
        mock_logger = MagicMock()
        events = []
        def capture(source, event, meta):
            events.append({"event": event, "meta": meta})
        mock_logger.log_event = capture

        tagger = ProcessTagger(event_logger=mock_logger)
        tagger.tag(os.getpid(), "intent-ev", "action-ev")

        tag_events = [e for e in events if e["event"] == "process.tagged"]
        self.assertGreaterEqual(len(tag_events), 1)
        self.assertEqual(tag_events[0]["meta"]["pid"], os.getpid())


# ═══════════════════════════════════════════════════════════════════════════
# PART 11: Integration / Edge Case Tests
# ═══════════════════════════════════════════════════════════════════════════

class EdgeCaseTest(unittest.TestCase):
    """Edge cases and integration scenarios."""

    def test_empty_plan(self):
        """Empty plan should complete successfully."""
        bus = MockBus()
        engine = ExecutionEngine(bus)
        engine.event_logger = None

        plan = {"id": "test-empty", "steps": []}

        completed = threading.Event()
        captured = []

        def cb(status, steps):
            captured.append(status)
            completed.set()

        engine.execute_plan(plan, callback=cb)
        completed.wait(timeout=10)

        self.assertEqual(captured[0], "COMPLETED")

    def test_cancellation(self):
        """Plans should respect cancellation events."""
        bus = MockBus()
        engine = ExecutionEngine(bus)
        engine.event_logger = None

        cancel = threading.Event()
        cancel.set()  # Cancel immediately

        plan = {
            "id": "test-cancel",
            "steps": [
                {"tool": "system.sleep", "args": {"seconds": 5}},
            ]
        }

        completed = threading.Event()
        captured = []

        def cb(status, steps):
            captured.append(status)
            completed.set()

        engine.execute_plan(plan, callback=cb, cancel_event=cancel)
        completed.wait(timeout=10)

        self.assertEqual(captured[0], "CANCELLED")

    def test_resume_skips_completed(self):
        """Steps with status=success should be skipped on resume."""
        bus = MockBus()
        engine = ExecutionEngine(bus)
        engine.event_logger = None

        plan = {
            "id": "test-resume",
            "steps": [
                {"tool": "system.run_safe_command", "args": {"command": "echo skip"},
                 "status": "success"},  # Already completed
                {"tool": "system.run_safe_command", "args": {"command": "echo run"}},
            ]
        }

        completed = threading.Event()
        captured = []

        def cb(status, steps):
            captured.extend(steps)
            completed.set()

        engine.execute_plan(plan, callback=cb)
        completed.wait(timeout=10)

        # First step should still be "success", second should have been executed
        self.assertEqual(captured[0]["status"], "success")
        self.assertEqual(captured[1]["status"], "success")

    def test_plan_without_id(self):
        """Plan without ID should get auto-generated ID and not crash."""
        bus = MockBus()
        engine = ExecutionEngine(bus)
        engine.event_logger = None

        plan = {
            "steps": [
                {"tool": "system.run_safe_command", "args": {"command": "echo no_id"}},
            ]
        }

        completed = threading.Event()
        captured = []

        def cb(status, steps):
            captured.append(status)
            completed.set()

        engine.execute_plan(plan, callback=cb)
        completed.wait(timeout=10)

        self.assertEqual(captured[0], "COMPLETED")

    def test_malformed_step_no_crash(self):
        """Steps with missing fields must not crash the engine."""
        bus = MockBus()
        engine = ExecutionEngine(bus)
        engine.event_logger = None

        plan = {
            "id": "test-malformed",
            "steps": [
                {},  # Completely empty step
                {"tool": ""},  # Empty tool name
            ]
        }

        completed = threading.Event()
        captured = []

        def cb(status, steps):
            captured.append(status)
            completed.set()

        engine.execute_plan(plan, callback=cb)
        completed.wait(timeout=10)

        # Should fail but not crash
        self.assertEqual(captured[0], "FAILED")


if __name__ == "__main__":
    unittest.main(verbosity=2)
