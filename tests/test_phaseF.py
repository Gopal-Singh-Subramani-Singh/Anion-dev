#!/usr/bin/env python3
"""
test_phaseF.py — Phase F: Deep Intelligence Loop Test Suite

Tests for:
  1. Unified request routing
  2. Request classification
  3. Deterministic grounded handlers
  4. Response composition
  5. Insight synthesis engine
  6. Interruption / timing control
  7. Grounded fallback policy
  8. Ambient presence integration
  9. Meta transparency
  10. Upgraded suggestions & nudges
"""

import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


# ═══════════════════════════════════════════════════════════════════════════
# 1. Request Classification Tests
# ═══════════════════════════════════════════════════════════════════════════

class TestRequestClassification(unittest.TestCase):
    """Verify that requests are consistently categorized."""

    def setUp(self):
        from assistant.request_router import RequestClass, classify_request
        self.classify = classify_request
        self.RC = RequestClass

    def test_grounded_changed_files(self):
        for msg in ["what files changed", "What changed recently?", "what files did I edit"]:
            cls, sub, _ = self.classify(msg)
            self.assertEqual(cls, self.RC.GROUNDED_SYSTEM, f"Failed for: {msg}")
            self.assertEqual(sub, "changed_files")

    def test_grounded_active_context(self):
        for msg in ["what am I working on", "what app is active", "where am I right now"]:
            cls, sub, _ = self.classify(msg)
            self.assertEqual(cls, self.RC.GROUNDED_SYSTEM, f"Failed for: {msg}")
            self.assertEqual(sub, "active_context")

    def test_grounded_resource_state(self):
        for msg in ["what is using CPU", "why is system slow", "ram usage"]:
            cls, sub, _ = self.classify(msg)
            self.assertEqual(cls, self.RC.GROUNDED_SYSTEM, f"Failed for: {msg}")
            self.assertEqual(sub, "resource_state")

    def test_grounded_errors(self):
        for msg in ["what kept failing", "what errors happened", "recent errors"]:
            cls, sub, _ = self.classify(msg)
            self.assertEqual(cls, self.RC.GROUNDED_SYSTEM, f"Failed for: {msg}")
            self.assertEqual(sub, "repeated_errors")

    def test_memory_continuity(self):
        for msg in ["continue where I left off", "what was I doing", "what did I do earlier"]:
            cls, sub, _ = self.classify(msg)
            self.assertEqual(cls, self.RC.MEMORY_CONTINUITY, f"Failed for: {msg}")

    def test_execution_intent(self):
        for msg in ["open terminal", "create a new file", "run tests"]:
            cls, _, _ = self.classify(msg)
            self.assertEqual(cls, self.RC.EXECUTION_INTENT, f"Failed for: {msg}")

    def test_meta_query(self):
        for msg in ["what can you do", "why did you suggest that", "what are you tracking"]:
            cls, _, _ = self.classify(msg)
            self.assertEqual(cls, self.RC.META_QUERY, f"Failed for: {msg}")

    def test_assistant_reasoning_fallback(self):
        for msg in ["help me think about this", "summarize this code", "explain polymorphism"]:
            cls, _, method = self.classify(msg)
            self.assertEqual(cls, self.RC.ASSISTANT_REASONING, f"Failed for: {msg}")
            self.assertEqual(method, "fallback")

    def test_empty_message(self):
        cls, _, method = self.classify("")
        self.assertEqual(cls, self.RC.UNKNOWN)
        self.assertEqual(method, "empty")

    def test_classification_is_deterministic(self):
        """Same input must always produce same classification."""
        msg = "what files changed recently"
        results = [self.classify(msg) for _ in range(10)]
        self.assertTrue(all(r == results[0] for r in results))


# ═══════════════════════════════════════════════════════════════════════════
# 2. Grounded Handlers Tests
# ═══════════════════════════════════════════════════════════════════════════

class TestGroundedHandlers(unittest.TestCase):
    """Verify deterministic handlers return grounded responses."""

    def setUp(self):
        from assistant.grounded_handlers import GroundedHandlers
        self.handlers = GroundedHandlers()

    def test_changed_files_with_data(self):
        ctx = {"recent_files": [{"path": "/home/user/main.py"}, {"path": "/home/user/test.py"}]}
        result = self.handlers.handle_changed_files(ctx, {})
        self.assertIn("main.py", result["text"])
        self.assertIn("test.py", result["text"])
        self.assertGreater(result["confidence"], 0)
        self.assertFalse(result["text"].startswith("I don't have"))

    def test_changed_files_no_data(self):
        result = self.handlers.handle_changed_files({}, {})
        self.assertIn("don't have", result["text"])
        self.assertEqual(result["confidence"], 0.0)

    def test_active_context_with_data(self):
        ctx = {
            "workspace": "anion-dev",
            "active_window": "VSCode",
            "recent_files": [{"path": "/src/main.py"}],
        }
        result = self.handlers.handle_active_context(ctx, {})
        self.assertIn("anion-dev", result["text"])
        self.assertIn("VSCode", result["text"])
        self.assertGreater(result["confidence"], 0)

    def test_active_context_no_data(self):
        result = self.handlers.handle_active_context({}, {})
        self.assertIn("don't have", result["text"])

    def test_resource_state_with_data(self):
        ctx = {"cpu_percent": 92.5, "ram_percent": 65.0, "active_window": "cargo"}
        result = self.handlers.handle_resource_state(ctx, {})
        self.assertIn("92", result["text"])
        self.assertGreater(result["confidence"], 0.5)

    def test_resource_state_high_cpu_has_offer(self):
        ctx = {"cpu_percent": 95.0, "ram_percent": 70.0}
        result = self.handlers.handle_resource_state(ctx, {})
        self.assertTrue(result["has_offer"])

    def test_resource_state_no_data(self):
        result = self.handlers.handle_resource_state({}, {})
        self.assertIn("don't have", result["text"])

    def test_continuity_resume_with_summary(self):
        cont = {"last_session_summary": "• Worked on user.py\n• Unfinished auth refactor"}
        result = self.handlers.handle_continuity("continuity_resume", {}, {}, cont)
        self.assertIn("unfinished", result["text"].lower())
        self.assertTrue(result["has_offer"])

    def test_continuity_no_data(self):
        result = self.handlers.handle_continuity("continuity_past", {}, {}, None)
        self.assertIn("don't have", result["text"])

    def test_errors_no_data(self):
        result = self.handlers.handle_repeated_errors({}, {})
        self.assertIn("No recent errors", result["text"])

    def test_errors_from_continuity(self):
        cont = {"last_session_summary": "• Error: ModuleNotFoundError in test_phaseC.py"}
        result = self.handlers.handle_repeated_errors({}, {}, cont)
        self.assertIn("error", result["text"].lower())

    def test_no_speculation(self):
        """Grounded handlers must never speculate beyond evidence."""
        result = self.handlers.handle_changed_files({}, {})
        # Should NOT contain speculative phrases
        for phrase in ["you might want to", "try checking", "perhaps", "maybe"]:
            self.assertNotIn(phrase, result["text"].lower(),
                             f"Found speculative phrase '{phrase}' in fallback response")


# ═══════════════════════════════════════════════════════════════════════════
# 3. Response Composition Tests
# ═══════════════════════════════════════════════════════════════════════════

class TestResponseComposer(unittest.TestCase):
    """Verify response style is natural and concise."""

    def setUp(self):
        from assistant.response_composer import (
            compose_fallback_response,
            compose_grounded_response,
        )
        self.compose = compose_grounded_response
        self.fallback = compose_fallback_response

    def test_observation_only(self):
        text = self.compose("CPU is at 92%")
        self.assertEqual(text, "CPU is at 92%.")

    def test_observation_and_interpretation(self):
        text = self.compose("CPU is at 92%", "this looks like a build process")
        self.assertIn("92%", text)
        self.assertIn("build process", text)

    def test_observation_interpretation_offer(self):
        text = self.compose(
            "Recently changed: `main.py`, `test.py`",
            "Most activity around testing",
            "Want a summary?"
        )
        self.assertIn("main.py", text)
        self.assertIn("Want a summary?", text)

    def test_empty_observation(self):
        text = self.compose("")
        self.assertEqual(text, "")

    def test_fallback_known_topic(self):
        text = self.fallback("file changes")
        self.assertIn("don't have", text)
        self.assertNotIn("you might want", text.lower())

    def test_fallback_unknown_topic(self):
        text = self.fallback("cosmic rays")
        self.assertIn("don't have", text)


# ═══════════════════════════════════════════════════════════════════════════
# 4. Insight Synthesis Tests
# ═══════════════════════════════════════════════════════════════════════════

class TestInsightEngine(unittest.TestCase):
    """Verify insight patterns fire correctly."""

    def setUp(self):
        from assistant.insights import InsightEngine
        self.engine = InsightEngine()

    def test_stuck_debugging_fires(self):
        ctx = {
            "most_returned_file": "/home/user/src/user.py",
            "file_access_counts": {"/home/user/src/user.py": 8},
            "session_duration_minutes": 45,
        }
        cont = {"last_session_summary": "• Error in user.py\n• Traceback in auth module"}
        insight = self.engine.synthesize(ctx, cont)
        self.assertIsNotNone(insight)
        self.assertEqual(insight.kind, "stuck_debugging")
        self.assertIn("user.py", insight.text)
        self.assertGreater(insight.confidence, 0.5)

    def test_build_pressure_fires(self):
        ctx = {
            "cpu_percent": 95.0,
            "active_window": "Terminal",
            "recent_files": [{"path": "main.py"}, {"path": "test.py"}, {"path": "lib.rs"}],
        }
        insight = self.engine.synthesize(ctx)
        self.assertIsNotNone(insight)
        self.assertEqual(insight.kind, "build_pressure")

    def test_context_switching_fires(self):
        ctx = {
            "window_switch_count": 12,
            "recent_files": [{"path": f"file{i}.py"} for i in range(8)],
        }
        insight = self.engine.synthesize(ctx)
        self.assertIsNotNone(insight)
        self.assertEqual(insight.kind, "context_switching")

    def test_flow_state_suppresses(self):
        ctx = {
            "session_duration_minutes": 45,
            "window_switch_count": 1,
            "most_returned_file": "/home/user/main.py",
            "idle_state": False,
        }
        insight = self.engine.synthesize(ctx)
        self.assertIsNotNone(insight)
        self.assertEqual(insight.kind, "flow")
        self.assertTrue(insight.suppress_nudges)

    def test_resume_ready_fires(self):
        ctx = {
            "workspace": "anion",
            "most_returned_file": "/home/user/main.py",
            "session_duration_minutes": 3,
        }
        cont = {
            "last_session_summary": "• Worked in anion workspace on main.py\n• Unfinished refactor",
        }
        # Reset cooldown
        self.engine._last_insight_times.clear()
        insight = self.engine.synthesize(ctx, cont)
        self.assertIsNotNone(insight)
        self.assertEqual(insight.kind, "resume_ready")

    def test_at_most_one_insight(self):
        """Should return at most one insight per call."""
        ctx = {
            "cpu_percent": 95.0,
            "active_window": "Terminal",
            "window_switch_count": 12,
            "recent_files": [{"path": f"file{i}.py"} for i in range(8)],
        }
        insight = self.engine.synthesize(ctx)
        self.assertIsNotNone(insight)
        # Should be exactly one, whichever has highest confidence

    def test_cooldown_prevents_repeat(self):
        """Same insight type should not fire within cooldown."""
        ctx = {
            "window_switch_count": 12,
            "recent_files": [{"path": f"file{i}.py"} for i in range(8)],
        }
        i1 = self.engine.synthesize(ctx)
        self.assertIsNotNone(i1)
        i2 = self.engine.synthesize(ctx)
        self.assertIsNone(i2)  # should be None due to cooldown

    def test_insight_evidence_based(self):
        """Insights must have at least 2 signals."""
        ctx = {"most_returned_file": "/home/user/main.py"}
        # Not enough signals for stuck_debugging
        insight = self.engine.synthesize(ctx)
        # Should not fire stuck_debugging with only 1 weak signal
        if insight:
            self.assertGreaterEqual(len(insight.signals), 2)


# ═══════════════════════════════════════════════════════════════════════════
# 5. Interruption / Timing Tests
# ═══════════════════════════════════════════════════════════════════════════

class TestInterruptionTimer(unittest.TestCase):
    """Verify timing and suppression logic."""

    def setUp(self):
        from assistant.interruption import InterruptionTimer
        self.timer = InterruptionTimer()

    def test_suppress_during_typing(self):
        self.timer.on_user_input()
        result = self.timer.should_surface_now(focus_state="active")
        self.assertFalse(result)

    def test_allow_after_idle_recovery(self):
        # No recent typing, idle recovery boost
        self.timer._last_user_input_time = time.time() - 60
        from assistant.insights import Insight
        insight = Insight(kind="resume_ready", text="Resume", confidence=0.8, signals=["a", "b"])
        result = self.timer.should_surface_now(insight=insight, focus_state="interruptible", idle_recovery=True)
        self.assertTrue(result)

    def test_suppress_low_confidence(self):
        self.timer._last_user_input_time = time.time() - 60
        from assistant.insights import Insight
        insight = Insight(kind="test", text="weak", confidence=0.2, signals=["a"])
        result = self.timer.should_surface_now(insight=insight, focus_state="active")
        self.assertFalse(result)

    def test_focused_state_high_cost(self):
        cost = self.timer.interruption_cost("focused")
        self.assertGreaterEqual(cost, 0.7)

    def test_idle_state_low_cost(self):
        cost = self.timer.interruption_cost("idle")
        self.assertEqual(cost, 0.0)

    def test_strong_insight_bypasses_focus(self):
        """Strong insights should bypass some focus suppression."""
        self.timer._last_user_input_time = time.time() - 120
        from assistant.insights import Insight
        insight = Insight(kind="stuck", text="critical", confidence=0.85, signals=["a", "b", "c"])
        result = self.timer.should_surface_now(insight=insight, focus_state="active")
        self.assertTrue(result)


# ═══════════════════════════════════════════════════════════════════════════
# 6. Fallback Policy Tests
# ═══════════════════════════════════════════════════════════════════════════

class TestFallbackPolicy(unittest.TestCase):
    """Verify grounded fallback responses are explicit and non-speculative."""

    def setUp(self):
        from assistant.grounded_handlers import GroundedHandlers
        self.handlers = GroundedHandlers()

    def test_missing_files_explicit(self):
        result = self.handlers.handle_changed_files({}, {})
        self.assertIn("don't have", result["text"])
        self.assertNotIn("you might want", result["text"].lower())
        self.assertNotIn("check a file manager", result["text"].lower())

    def test_missing_context_explicit(self):
        result = self.handlers.handle_active_context({}, {})
        self.assertIn("don't have", result["text"])

    def test_missing_resources_explicit(self):
        result = self.handlers.handle_resource_state({}, {})
        self.assertIn("don't have", result["text"])

    def test_no_generic_advice(self):
        """Fallback must never give generic LLM-style advice."""
        for handler in [
            self.handlers.handle_changed_files,
            self.handlers.handle_active_context,
            self.handlers.handle_resource_state,
        ]:
            result = handler({}, {})
            text = result["text"].lower()
            for phrase in ["try using", "you could", "consider checking", "perhaps"]:
                self.assertNotIn(phrase, text)


# ═══════════════════════════════════════════════════════════════════════════
# 7. Meta Transparency Tests
# ═══════════════════════════════════════════════════════════════════════════

class TestMetaTransparency(unittest.TestCase):
    """Verify meta queries return real signal explanations."""

    def setUp(self):
        from assistant.insights import InsightEngine
        from assistant.meta_explain import MetaExplainer
        self.insight_engine = InsightEngine()
        self.meta = MetaExplainer(insight_engine=self.insight_engine)

    def test_capabilities_returns_list(self):
        result = self.meta.explain("capabilities", "what can you do", {}, None)
        self.assertIsNotNone(result)
        self.assertIn("track", result["text"].lower())

    def test_tracking_with_context(self):
        ctx = {"active_window": "VSCode", "workspace": "anion", "cpu_percent": 45.0}
        result = self.meta.explain("explain_tracking", "what are you tracking", ctx, None)
        self.assertIsNotNone(result)
        self.assertIn("VSCode", result["text"])

    def test_tracking_without_context(self):
        result = self.meta.explain("explain_tracking", "what are you tracking", {}, None)
        self.assertIsNotNone(result)
        self.assertIn("not actively tracking", result["text"])

    def test_memory_with_continuity(self):
        cont = {
            "last_session_summary": "• Worked on auth module\n• Hit errors",
            "patterns": ["User frequently edits user.py"],
        }
        result = self.meta.explain("explain_memory", "what do you remember", {}, cont)
        self.assertIsNotNone(result)
        self.assertIn("auth module", result["text"])

    def test_explain_source_with_route(self):
        from assistant.request_router import RequestMeta
        route = RequestMeta()
        route.used_deterministic_handler = True
        route.handler_name = "changed_files"
        result = self.meta.explain("explain_source", "how do you know that", {}, None, route)
        self.assertIsNotNone(result)
        self.assertIn("deterministic", result["text"].lower())


# ═══════════════════════════════════════════════════════════════════════════
# 8. Request Router Integration Tests
# ═══════════════════════════════════════════════════════════════════════════

class TestRequestRouter(unittest.TestCase):
    """Verify the full routing pipeline."""

    def setUp(self):
        from assistant.grounded_handlers import GroundedHandlers
        from assistant.insights import InsightEngine
        from assistant.meta_explain import MetaExplainer
        from assistant.request_router import RequestRouter

        self.insight = InsightEngine()
        self.grounded = GroundedHandlers()
        self.meta = MetaExplainer(insight_engine=self.insight)
        self.router = RequestRouter(
            grounded_handlers=self.grounded,
            insight_engine=self.insight,
            meta_explainer=self.meta,
        )

    def test_grounded_query_uses_handler(self):
        ctx = {"recent_files": [{"path": "/src/main.py"}]}
        result = self.router.route("what files changed", ctx, {})
        self.assertFalse(result.get("needs_llm", True))
        self.assertIn("main.py", result["content"])
        meta = result["meta"]
        self.assertTrue(meta["used_deterministic_handler"])
        self.assertEqual(meta["route_type"], "deterministic")

    def test_reasoning_query_needs_llm(self):
        result = self.router.route("explain polymorphism", {}, {})
        self.assertTrue(result.get("needs_llm", True))
        self.assertEqual(result["meta"]["request_class"], "assistant_reasoning_query")

    def test_meta_query_uses_handler(self):
        ctx = {"active_window": "VSCode", "workspace": "anion", "cpu_percent": 50}
        result = self.router.route("what are you tracking", ctx, {})
        self.assertFalse(result.get("needs_llm", True))
        self.assertIn("VSCode", result["content"])

    def test_execution_intent_falls_through(self):
        result = self.router.route("open terminal", {}, {})
        # Execution intents return None to let existing plan path handle
        self.assertTrue(result.get("needs_llm", True))
        self.assertEqual(result["meta"]["request_class"], "execution_intent")

    def test_route_metadata_logged(self):
        ctx = {"cpu_percent": 90.0, "ram_percent": 60.0}
        result = self.router.route("cpu usage", ctx, {})
        meta = result["meta"]
        self.assertIn("request_id", meta)
        self.assertEqual(meta["request_class"], "grounded_system_query")
        self.assertIn("latency_ms", meta)

    def test_continuity_query_routed(self):
        cont = {"last_session_summary": "• Worked on user.py"}
        result = self.router.route("what was I doing", {}, {}, continuity_context=cont)
        self.assertFalse(result.get("needs_llm", True))
        self.assertIn("user.py", result["content"])


# ═══════════════════════════════════════════════════════════════════════════
# 9. Ambient Presence Integration Tests
# ═══════════════════════════════════════════════════════════════════════════

class TestAmbientPresenceIntegration(unittest.TestCase):
    """Verify ambient presence shows insight previews."""

    def test_insight_preview_formatting(self):
        from assistant.presence_formatter import format_insight_preview
        text = format_insight_preview("You're back in the same unfinished auth flow.")
        self.assertEqual(text, "You're back in the same unfinished auth flow.")

    def test_insight_preview_truncation(self):
        from assistant.presence_formatter import format_insight_preview
        long_text = "A" * 100
        text = format_insight_preview(long_text, max_len=20)
        self.assertEqual(len(text), 20)
        self.assertTrue(text.endswith("…"))

    def test_status_with_insight(self):
        from assistant.presence_formatter import (
            format_anion_status,
            format_status_emoji,
        )
        status = format_anion_status(has_insight=True)
        self.assertEqual(status, "has insight")
        emoji = format_status_emoji(has_insight=True)
        self.assertEqual(emoji, "◆")

    def test_insight_priority_over_nudge(self):
        from assistant.presence_formatter import format_anion_status
        status = format_anion_status(has_insight=True, has_nudge=True)
        self.assertEqual(status, "has insight")


# ═══════════════════════════════════════════════════════════════════════════
# 10. Upgraded Suggestions Tests
# ═══════════════════════════════════════════════════════════════════════════

class TestUpgradedSuggestions(unittest.TestCase):
    """Verify Phase F grounded suggestions."""

    def setUp(self):
        from assistant.suggestions import SuggestionEngine
        self.engine = SuggestionEngine()

    def test_grounded_review_changes(self):
        ctx = {"most_returned_file": "/home/user/main.py", "session_duration_minutes": 30}
        chip = self.engine._grounded_review_changes(ctx, {}, None, None)
        self.assertIsNotNone(chip)
        self.assertIn("main.py", chip.label)

    def test_grounded_cpu_check(self):
        ctx = {"cpu_percent": 92.0}
        chip = self.engine._grounded_check_cpu(ctx, {}, None, None)
        self.assertIsNotNone(chip)
        self.assertIn("CPU", chip.label)

    def test_grounded_cpu_below_threshold(self):
        ctx = {"cpu_percent": 30.0}
        chip = self.engine._grounded_check_cpu(ctx, {}, None, None)
        self.assertIsNone(chip)

    def test_grounded_workspace_summary(self):
        ctx = {
            "workspace": "anion",
            "recent_files": [{"path": f"f{i}.py"} for i in range(5)],
            "session_duration_minutes": 45,
        }
        chip = self.engine._grounded_workspace_summary(ctx, {}, None, None)
        self.assertIsNotNone(chip)
        self.assertIn("anion", chip.label)


# ═══════════════════════════════════════════════════════════════════════════
# 11. Upgraded Nudges Tests
# ═══════════════════════════════════════════════════════════════════════════

class TestUpgradedNudges(unittest.TestCase):
    """Verify Phase F evidence-backed nudge wording."""

    def test_cpu_spike_build_context(self):
        from assistant.nudges import NudgeEngine
        engine = NudgeEngine()
        ctx = {
            "cpu_percent": 95,
            "active_window": "Terminal",
            "active_window_title": "cargo build",
        }
        nudge = engine._check_cpu_spike(ctx, time.time())
        self.assertIsNotNone(nudge)
        self.assertIn("dev build", nudge.text)
        self.assertTrue(nudge.metadata.get("is_build_context"))

    def test_cpu_spike_non_build(self):
        from assistant.nudges import NudgeEngine
        engine = NudgeEngine()
        ctx = {"cpu_percent": 95, "active_window": "Firefox"}
        nudge = engine._check_cpu_spike(ctx, time.time())
        self.assertIsNotNone(nudge)
        self.assertIn("Firefox", nudge.text)
        self.assertFalse(nudge.metadata.get("is_build_context"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
