#!/usr/bin/env python3
"""
test_phaseK_resource.py — Phase K Resource Control Tests

Tests resource monitoring, policy engine, and intent classification.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "system"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "system", "assistant"))


class TestResourceMonitor(unittest.TestCase):
    """Test the extended resource monitor."""

    def test_snapshot(self):
        from anion_ct import EventLogger
        from anion_resource_control import ResourceMonitor
        logger = EventLogger()
        monitor = ResourceMonitor(logger)
        snap = monitor.snapshot()
        self.assertIn("cpu_percent", snap)
        self.assertIn("memory_percent", snap)
        self.assertIn("load_avg", snap)
        self.assertIn("ts", snap)

    def test_top_processes(self):
        from anion_ct import EventLogger
        from anion_resource_control import ResourceMonitor
        logger = EventLogger()
        monitor = ResourceMonitor(logger)
        top = monitor.top_processes(3)
        self.assertIsInstance(top, list)
        if top:
            self.assertIn("pid", top[0])
            self.assertIn("name", top[0])
            self.assertIn("protected", top[0])


class TestProtectedProcesses(unittest.TestCase):
    """Test the protected process detection."""

    def test_systemd_protected(self):
        from anion_resource_control import _is_protected
        self.assertTrue(_is_protected("systemd"))
        self.assertTrue(_is_protected("systemd-logind"))
        self.assertTrue(_is_protected("dbus-daemon"))

    def test_anion_protected(self):
        from anion_resource_control import _is_protected
        self.assertTrue(_is_protected("aniond"))
        self.assertTrue(_is_protected("anion_agentd"))

    def test_user_app_not_protected(self):
        from anion_resource_control import _is_protected
        self.assertFalse(_is_protected("firefox"))
        self.assertFalse(_is_protected("code"))
        self.assertFalse(_is_protected("spotify"))


class TestResourcePolicyEngine(unittest.TestCase):
    """Test the resource policy engine."""

    def test_no_policy_when_nominal(self):
        from anion_ct import EventLogger
        from anion_resource_control import ResourceMonitor, ResourcePolicyEngine
        logger = EventLogger()
        monitor = ResourceMonitor(logger)
        engine = ResourcePolicyEngine(logger, monitor)
        # In test environment, system is likely nominal
        suggestion = engine.suggest_policy({})
        # May or may not return based on actual load
        if suggestion:
            self.assertIn("policy_type", suggestion)
            self.assertIn("actions", suggestion)
            self.assertTrue(suggestion.get("reversible", False))


class TestCgroupController(unittest.TestCase):
    """Test the cgroup controller safety checks."""

    def test_refuses_protected(self):
        from anion_ct import EventLogger
        from anion_resource_control import CgroupController
        logger = EventLogger()
        controller = CgroupController(logger)
        result = controller.apply_renice(1, "systemd", 10)
        self.assertFalse(result["ok"])
        self.assertIn("protected", result["error"])

    def test_refuses_invalid_nice(self):
        from anion_ct import EventLogger
        from anion_resource_control import CgroupController
        logger = EventLogger()
        controller = CgroupController(logger)
        result = controller.apply_renice(99999, "firefox", -5)
        self.assertFalse(result["ok"])


class TestResourceIntentClassification(unittest.TestCase):
    """Test resource control intent classification."""

    def test_classify_focus_compute(self):
        from assistant.request_router import RequestClass, classify_request
        cls, sub, _ = classify_request("focus compute on my build")
        self.assertEqual(cls, RequestClass.RESOURCE_CONTROL_INTENT)
        self.assertEqual(sub, "focus_compute")

    def test_classify_throttle_background(self):
        from assistant.request_router import RequestClass, classify_request
        cls, sub, _ = classify_request("throttle background apps")
        self.assertEqual(cls, RequestClass.RESOURCE_CONTROL_INTENT)
        self.assertEqual(sub, "throttle_background")

    def test_classify_top_processes(self):
        from assistant.request_router import RequestClass, classify_request
        cls, sub, _ = classify_request("show top processes")
        self.assertEqual(cls, RequestClass.RESOURCE_CONTROL_INTENT)
        self.assertEqual(sub, "top_processes")

    def test_classify_reset_policies(self):
        from assistant.request_router import RequestClass, classify_request
        cls, sub, _ = classify_request("stop throttling")
        self.assertEqual(cls, RequestClass.RESOURCE_CONTROL_INTENT)
        self.assertEqual(sub, "reset_policies")


class TestActivePolicyTracker(unittest.TestCase):
    """Test the active policy tracker."""

    def test_activate_and_list(self):
        from anion_ct import EventLogger
        from anion_resource_control import ActivePolicyTracker
        logger = EventLogger()
        tracker = ActivePolicyTracker(logger)
        policy = {
            "policy_type": "test",
            "title": "Test policy",
            "actions": [],
        }
        record = tracker.activate_policy("test-1", policy, 30)
        self.assertEqual(record["status"], "active")
        active = tracker.list_active()
        self.assertEqual(len(active), 1)

    def test_ambient_status(self):
        from anion_ct import EventLogger
        from anion_resource_control import ActivePolicyTracker
        logger = EventLogger()
        tracker = ActivePolicyTracker(logger)
        # No policies = no status
        self.assertIsNone(tracker.get_ambient_status())
        # Add one
        tracker.activate_policy("test-2", {"policy_type": "focus", "title": "Focus mode", "actions": []}, 30)
        status = tracker.get_ambient_status()
        self.assertIsNotNone(status)
        self.assertIn("Focus mode", status)


if __name__ == "__main__":
    unittest.main()
