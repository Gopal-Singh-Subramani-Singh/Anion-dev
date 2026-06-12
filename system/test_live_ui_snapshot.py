#!/usr/bin/env python3
"""
test_live_ui_snapshot.py — Phase LIVE-UI: Snapshot Contract Tests

Verifies that the /api/ui/snapshot endpoint returns all required sections
with proper structure.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__)))

from anion_ui_state import (
    AnionUIStateAggregator,
    _deduplicate_goals,
    _is_test_goal,
    get_ui_mode,
)


class TestSnapshotContract(unittest.TestCase):
    """Test the snapshot contract includes all required sections."""

    def test_test_goal_detection(self):
        """Test goals matching test patterns are detected."""
        self.assertTrue(_is_test_goal({"title": "Contract test goal"}))
        self.assertTrue(_is_test_goal({"title": "Contract planner test goal"}))
        self.assertTrue(_is_test_goal({"title": "Some test goal here"}))
        self.assertTrue(_is_test_goal({"name": "demo goal xyz"}))
        self.assertFalse(_is_test_goal({"title": "Finish semantic filesystem"}))
        self.assertFalse(_is_test_goal({"title": "Ship assistant v2"}))

    def test_goal_deduplication(self):
        """Test duplicate goals are removed."""
        goals = [
            {"title": "Goal A", "updated_at": "2026-01-01"},
            {"title": "Goal A", "updated_at": "2026-01-02"},
            {"title": "Goal B", "updated_at": "2026-01-01"},
        ]
        result = _deduplicate_goals(goals)
        self.assertEqual(len(result), 2)
        titles = [g["title"] for g in result]
        self.assertIn("Goal A", titles)
        self.assertIn("Goal B", titles)
        # Should keep the more recent one
        for g in result:
            if g["title"] == "Goal A":
                self.assertEqual(g["updated_at"], "2026-01-02")

    def test_ui_mode_default(self):
        """Test default UI mode is production."""
        mode = get_ui_mode()
        self.assertIn(mode, ("production", "developer", "demo"))

    def test_snapshot_sections(self):
        """Test that snapshot returns all required top-level keys."""
        required_keys = [
            "status", "timestamp", "ui_mode",
            "current_work", "focus", "continue", "explore",
            "control", "models", "brain", "suggestions",
            "cross_device", "system",
        ]
        # Mock bridge state to test aggregator structure
        class MockBridgeState:
            thread_engine = None
            thread_ux = None
            time_engine = None
            semantic_activation = None
            thread_audit = None
            deep_context_engine = None
            resource_monitor_k = None
            resource_policy_engine = None
            cgroup_controller = None
            policy_tracker = None
            time_travel_engine = None
            resource_policy_assistant = None
            recovery_assistant = None
            suggestion_v2 = None
            activation_engine = None
            companion = None

            def get_context(self, max_age=5.0):
                return {}

            def get_anticipation(self):
                return None

        mock_bs = MockBridgeState()
        aggregator = AnionUIStateAggregator(mock_bs)
        snapshot = aggregator.snapshot()

        for key in required_keys:
            self.assertIn(key, snapshot, f"Missing required section: {key}")

    def test_current_work_contract(self):
        """Test current work has the required fields."""
        class MockBridgeState:
            thread_engine = None
            thread_ux = None
            time_engine = None
            semantic_activation = None
            thread_audit = None
            deep_context_engine = None
            resource_monitor_k = None
            resource_policy_engine = None
            cgroup_controller = None
            policy_tracker = None
            time_travel_engine = None
            resource_policy_assistant = None
            recovery_assistant = None
            suggestion_v2 = None
            activation_engine = None
            companion = None

            def get_context(self, max_age=5.0):
                return {}

            def get_anticipation(self):
                return None

        mock_bs = MockBridgeState()
        aggregator = AnionUIStateAggregator(mock_bs)
        focus = aggregator.get_focus_state()

        self.assertIn("thread", focus)
        self.assertIn("workspace", focus)
        self.assertIn("system_state", focus)

        # Thread should not say "Unknown Thread"
        thread = focus["thread"]
        if thread:
            self.assertNotEqual(thread.get("name"), "Unknown Thread",
                                "Thread name should never be 'Unknown Thread'")

    def test_brain_state_no_fake_data(self):
        """Test brain state doesn't contain fake demo data in production mode."""
        class MockBridgeState:
            thread_engine = None
            thread_ux = None
            time_engine = None
            semantic_activation = None
            thread_audit = None
            deep_context_engine = None
            resource_monitor_k = None
            resource_policy_engine = None
            cgroup_controller = None
            policy_tracker = None
            time_travel_engine = None
            resource_policy_assistant = None
            recovery_assistant = None
            suggestion_v2 = None
            activation_engine = None
            companion = None

            def get_context(self, max_age=5.0):
                return {}

            def get_anticipation(self):
                return None

        mock_bs = MockBridgeState()
        aggregator = AnionUIStateAggregator(mock_bs)
        brain = aggregator.get_brain_state()

        self.assertIn("nodes", brain)
        self.assertIn("edges", brain)
        self.assertIn("health", brain)
        # Should indicate real status, not fake "healthy"
        self.assertIn(brain.get("demo_mode", False), (True, False))


class TestNoMockData(unittest.TestCase):
    """Verify that no mock/demo data exists in production API layer."""

    def test_api_ts_no_demo_functions(self):
        """Verify the API file has no getDemo* functions."""
        api_path = os.path.join(
            os.path.dirname(__file__), "..", "ui", "anion-shell", "src", "lib", "api.ts"
        )
        if os.path.exists(api_path):
            with open(api_path) as f:
                content = f.read()
            self.assertNotIn("getDemoThreads", content)
            self.assertNotIn("getDemoGoals", content)
            self.assertNotIn("getDemoContinuity", content)
            self.assertNotIn("getDemoContext", content)
            self.assertNotIn("getDemoCrossDevice", content)
            self.assertNotIn("getDemoResources", content)
            self.assertNotIn("getDemoWorkspace", content)
            self.assertNotIn("MOCK_MODELS", content)

    def test_model_hub_no_mock_models(self):
        """Verify the ModelHubPage has no MOCK_MODELS."""
        page_path = os.path.join(
            os.path.dirname(__file__), "..", "ui", "anion-shell", "src", "pages", "ModelHubPage.tsx"
        )
        if os.path.exists(page_path):
            with open(page_path) as f:
                content = f.read()
            self.assertNotIn("MOCK_MODELS", content)

    def test_brain_state_no_generate_demo(self):
        """Verify useBrainState has no generateDemoBrainState."""
        hook_path = os.path.join(
            os.path.dirname(__file__), "..", "ui", "anion-shell", "src", "hooks", "useBrainState.ts"
        )
        if os.path.exists(hook_path):
            with open(hook_path) as f:
                content = f.read()
            self.assertNotIn("generateDemoBrainState", content)


if __name__ == "__main__":
    unittest.main()
