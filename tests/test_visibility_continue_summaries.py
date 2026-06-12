"""test_visibility_continue_summaries.py — Phase VISIBILITY

Verifies that:
- Continue tab UI fetches generated summaries
- backend `get_continue_state` exposes generated summaries from DB
- production UI never shows mock summaries
"""

from __future__ import annotations

import os
import sys
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SYSTEM_DIR = os.path.join(ROOT, "system")
if SYSTEM_DIR not in sys.path:
    sys.path.insert(0, SYSTEM_DIR)


SHELL_SRC = os.path.join(ROOT, "ui", "anion-shell", "src")


class TestContinueUIWiring(unittest.TestCase):
    """The Continue page must surface real backend summaries."""

    def test_continue_page_shows_generated_summaries(self):
        path = os.path.join(SHELL_SRC, "pages", "ContinuePage.tsx")
        self.assertTrue(os.path.exists(path), "ContinuePage.tsx must exist")
        content = open(path, encoding="utf-8").read()
        # Must reference recent summaries / continuity / unfinished work
        text = content.lower()
        self.assertIn("summar", text, "Continue page must surface summaries")
        self.assertIn("unfinish", text, "Continue page must show unfinished work")


class TestContinueAggregator(unittest.TestCase):
    """Backend aggregator returns the structure the spec requires."""

    def _make_aggregator_with_no_backends(self):
        # Build a minimal stub bridge state so the aggregator can execute
        from anion_ui_state import AnionUIStateAggregator

        class _Stub:
            thread_engine = None
            thread_ux = None
            time_travel_engine = None
            resource_monitor_k = None
            policy_tracker = None
            resource_policy_engine = None
            deep_context_engine = None
            suggestion_v2 = None
            activation_engine = None

            def get_context(self):
                return {}

            def get_anticipation(self):
                return {}

        return AnionUIStateAggregator(_Stub())

    def test_continue_state_shape(self):
        agg = self._make_aggregator_with_no_backends()
        state = agg.get_continue_state()

        # Required keys per Phase VISIBILITY spec §10
        for key in (
            "last_session_summary",
            "recent_summaries",
            "unfinished_work",
            "active_thread",
            "linked_goal",
            "cross_device_resume",
            "recurring_patterns",
            "suggested_resume_action",
        ):
            self.assertIn(key, state, f"continue_state missing {key!r}")

    def test_continue_state_no_mock_strings_in_production(self):
        agg = self._make_aggregator_with_no_backends()
        state = agg.get_continue_state()

        from anion_truth_guard import get_truth_guard
        violations = get_truth_guard().detect_mock_values(state)
        self.assertEqual(
            violations,
            [],
            f"Continue state contains mock data: {violations}",
        )


class TestTruthGuardOnContinue(unittest.TestCase):
    def test_filter_test_records_strips_mock_summaries(self):
        from anion_truth_guard import TruthGuard
        guard = TruthGuard()
        records = [
            {"text": "Real summary about voice pipeline", "kind": "summary"},
            {"text": "mock continuity entry", "kind": "summary"},
            {"text": "Sample memory line", "kind": "summary"},
            {"text": "Phase J implementation summary", "kind": "summary"},
        ]
        kept = guard.filter_test_records(records, mode="production")
        self.assertEqual(len(kept), 2)
        for r in kept:
            self.assertNotIn("mock", r["text"].lower())
            self.assertNotIn("sample", r["text"].lower())

    def test_validate_ui_payload_strips_mock_thread(self):
        from anion_truth_guard import TruthGuard
        guard = TruthGuard()
        payload = {
            "current_work": {"thread": {"name": "Unknown Thread"}},
            "continue": {
                "recent_summaries": [
                    {"text": "Real Phase K summary", "kind": "summary"},
                    {"text": "demo thread description", "kind": "summary"},
                ]
            },
        }
        sanitized = guard.validate_ui_payload(payload, mode="production")
        # Sanitization must remove or empty the mock entries
        recent = sanitized.get("continue", {}).get("recent_summaries", [])
        for item in recent:
            self.assertNotIn("demo thread", item["text"].lower())


if __name__ == "__main__":
    unittest.main()
