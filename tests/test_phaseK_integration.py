#!/usr/bin/env python3
"""
test_phaseK_integration.py — Phase K Integration Tests

Tests the full pipeline:
  - Intent → Router → Handler → Response flow
  - DB table creation
  - Cross-module interplay
  - No regressions on Phase F/G/H++ patterns
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "system"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "system", "assistant"))


class TestPhaseKRequestRouterIntegration(unittest.TestCase):
    """Test that Phase K intents don't regress existing classifications."""

    def test_existing_grounded_still_works(self):
        from assistant.request_router import RequestClass, classify_request
        cls, sub, _ = classify_request("what files changed today")
        self.assertEqual(cls, RequestClass.GROUNDED_SYSTEM)
        self.assertEqual(sub, "changed_files")

    def test_existing_continuity_still_works(self):
        from assistant.request_router import RequestClass, classify_request
        cls, sub, _ = classify_request("continue where i left off")
        self.assertEqual(cls, RequestClass.MEMORY_CONTINUITY)
        self.assertEqual(sub, "continuity_resume")

    def test_existing_meta_still_works(self):
        from assistant.request_router import RequestClass, classify_request
        cls, sub, _ = classify_request("what can you do")
        self.assertEqual(cls, RequestClass.META_QUERY)
        self.assertEqual(sub, "capabilities")

    def test_existing_environment_still_works(self):
        from assistant.request_router import RequestClass, classify_request
        cls, sub, _ = classify_request("open terminal for me")
        self.assertEqual(cls, RequestClass.EXECUTION_ENVIRONMENT)
        self.assertEqual(sub, "launch_app")

    def test_existing_resource_state_still_works(self):
        from assistant.request_router import RequestClass, classify_request
        cls, sub, _ = classify_request("cpu usage right now")
        self.assertEqual(cls, RequestClass.GROUNDED_SYSTEM)
        self.assertEqual(sub, "resource_state")

    def test_generic_query_falls_through(self):
        from assistant.request_router import RequestClass, classify_request
        cls, sub, _ = classify_request("explain quantum computing")
        self.assertEqual(cls, RequestClass.ASSISTANT_REASONING)


class TestPhaseKRouterWithHandlers(unittest.TestCase):
    """Test the router with Phase K handlers attached."""

    def test_triage_route(self):
        from anion_deep_context import DeepContextEngine
        from assistant.request_router import RequestRouter

        router = RequestRouter(
            deep_context_engine=DeepContextEngine(),
        )
        result = router.route("find duplicates", {}, {})
        self.assertIn("content", result)
        self.assertEqual(result["meta"]["request_class"], "triage_intent")
        self.assertFalse(result.get("needs_llm", True))

    def test_deep_context_route(self):
        from anion_deep_context import DeepContextEngine
        from assistant.request_router import RequestRouter

        engine = DeepContextEngine()
        router = RequestRouter(deep_context_engine=engine)
        result = router.route("what do you see", {}, {})
        self.assertIn("content", result)
        self.assertEqual(result["meta"]["request_class"], "deep_context_query")

    def test_time_travel_route_without_engine(self):
        from assistant.request_router import RequestRouter
        router = RequestRouter()
        result = router.route("take a snapshot", {}, {})
        # Without recovery assistant, should fall through to LLM
        self.assertTrue(result.get("needs_llm", False))

    def test_time_travel_route_with_engine(self):
        from anion_ct import EventLogger
        from anion_time_travel import TimeTravelEngine, ensure_snapshot_tables
        from assistant.recovery_assistant import RecoveryAssistant
        from assistant.request_router import RequestRouter

        logger = EventLogger()
        ensure_snapshot_tables(logger)
        tt = TimeTravelEngine(logger)
        recovery = RecoveryAssistant(time_travel_engine=tt)
        router = RequestRouter(recovery_assistant=recovery)
        result = router.route("list snapshots", {}, {})
        self.assertIn("content", result)
        self.assertFalse(result.get("needs_llm", True))


class TestPhaseKDBTables(unittest.TestCase):
    """Test that Phase K DB tables are created correctly."""

    def test_tables_created(self):
        from anion_ct import EventLogger
        logger = EventLogger()
        with logger._lock:
            cur = logger._conn.cursor()
            # Check deep_context_events
            cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='deep_context_events'")
            self.assertIsNotNone(cur.fetchone())
            # Check resource_policies
            cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='resource_policies'")
            self.assertIsNotNone(cur.fetchone())
            # Check snapshots
            cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='snapshots'")
            self.assertIsNotNone(cur.fetchone())


class TestPhaseKModuleImports(unittest.TestCase):
    """Test that all Phase K modules import cleanly."""

    def test_import_deep_context(self):
        import anion_deep_context
        self.assertTrue(hasattr(anion_deep_context, "DeepContextEngine"))

    def test_import_resource_control(self):
        import anion_resource_control
        self.assertTrue(hasattr(anion_resource_control, "ResourceMonitor"))
        self.assertTrue(hasattr(anion_resource_control, "ResourcePolicyEngine"))
        self.assertTrue(hasattr(anion_resource_control, "CgroupController"))

    def test_import_time_travel(self):
        import anion_time_travel
        self.assertTrue(hasattr(anion_time_travel, "TimeTravelEngine"))

    def test_import_triage_suggestions(self):
        from assistant import triage_suggestions
        self.assertTrue(hasattr(triage_suggestions, "TriageSuggestionEngine"))

    def test_import_context_visibility(self):
        from assistant import context_visibility
        self.assertTrue(hasattr(context_visibility, "ContextVisibilityEngine"))

    def test_import_resource_policy(self):
        from assistant import resource_policy
        self.assertTrue(hasattr(resource_policy, "ResourcePolicyAssistant"))

    def test_import_recovery_assistant(self):
        from assistant import recovery_assistant
        self.assertTrue(hasattr(recovery_assistant, "RecoveryAssistant"))


if __name__ == "__main__":
    unittest.main()
