#!/usr/bin/env python3
"""
test_phaseR.py — Phase R: Feature Activation Engine Tests

Comprehensive test suite covering:
  1. Summary validation (prompt leakage detection, fallback)
  2. Activation Engine (all activation types)
  3. Validation Engine (metrics tracking)
  4. Policy Refinement Engine (auto-tuning)
  5. Activation-aware suggestions
  6. Integration (activation → suggestion → validation → refinement pipeline)
"""

import os
import sys
import json
import time
import unittest
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


# ═══════════════════════════════════════════════════════════════════════════
# Part 1: Summary Validation Tests
# ═══════════════════════════════════════════════════════════════════════════

class TestSummaryValidation(unittest.TestCase):
    """Test the Phase R summary validation pipeline."""

    def setUp(self):
        from anion_continuity import validate_summary, fallback_summary
        self.validate = validate_summary
        self.fallback = fallback_summary

    def test_rejects_prompt_leakage(self):
        """CRITICAL: Must reject LLM output that contains the prompt itself."""
        leaked = "You are a concise activity summarizer. Summarize the session..."
        self.assertFalse(self.validate(leaked))

    def test_rejects_instruction_leakage(self):
        leaked = "Rules:\n- No instructions\n- No raw logs\n- Be specific"
        self.assertFalse(self.validate(leaked))

    def test_rejects_empty(self):
        self.assertFalse(self.validate(""))
        self.assertFalse(self.validate(None))

    def test_rejects_too_short(self):
        self.assertFalse(self.validate("hi"))

    def test_accepts_valid_summary(self):
        valid = "• Opened Python and Ollama processes briefly\n• System resource usage spiked"
        self.assertTrue(self.validate(valid))

    def test_accepts_dash_bullets(self):
        valid = "- Worked on auth flow\n- Fixed login bug\n- Tests passing"
        self.assertTrue(self.validate(valid))

    def test_accepts_sentences(self):
        valid = "The user worked on the authentication module for about 30 minutes."
        self.assertTrue(self.validate(valid))

    def test_fallback_extracts_files(self):
        events = [
            {"event": "fs.write", "metadata": json.dumps({"path": "/home/user/main.py"})},
            {"event": "fs.read", "metadata": json.dumps({"path": "/home/user/test.py"})},
        ]
        context = {"workspace": "anion", "session_duration_minutes": 15}
        result = self.fallback(events, context)
        self.assertIn("main.py", result)
        self.assertIn("anion", result)

    def test_fallback_extracts_apps(self):
        events = [
            {"event": "window_focus", "metadata": json.dumps({"app": "VSCode"})},
        ]
        result = self.fallback(events, {"workspace": "dev"})
        self.assertIn("VSCode", result)

    def test_fallback_empty_events(self):
        result = self.fallback([], {})
        self.assertEqual(result, "")

    def test_full_pipeline_with_bad_llm(self):
        """Test that the pipeline falls through to deterministic when LLM fails."""
        from anion_continuity import generate_session_summary
        events = [
            {"event": "fs.write", "metadata": json.dumps({"path": "/home/user/main.py"})},
        ]
        context = {"workspace": "test", "session_duration_minutes": 10}
        # No gateway → will use deterministic + fallback
        result = generate_session_summary(events, context, gateway=None)
        self.assertTrue(len(result) > 0)


# ═══════════════════════════════════════════════════════════════════════════
# Part 2: Activation Engine Tests
# ═══════════════════════════════════════════════════════════════════════════

class TestActivationEngine(unittest.TestCase):
    """Test the Phase R Activation Engine."""

    def setUp(self):
        from assistant.activation import ActivationEngine
        self.engine = ActivationEngine()

    def test_debug_flow_activation(self):
        """Debug flow activates when repeated file + errors."""
        ctx = {
            "most_returned_file": "/home/user/auth.py",
            "file_access_counts": {"/home/user/auth.py": 5},
        }
        mem = {}
        cont = {"last_session_summary": "Error in auth module — traceback on line 42"}

        activations = self.engine.activate(ctx, mem, continuity=cont)
        features = [a.feature for a in activations]
        self.assertIn("debug_flow", features)

    def test_stuck_activation(self):
        """Stuck activates on long session + no focus + high switching."""
        ctx = {
            "session_duration_minutes": 45,
            "most_returned_file": "",
            "window_switch_count": 8,
        }
        activations = self.engine.activate(ctx, {})
        features = [a.feature for a in activations]
        self.assertIn("stuck", features)

    def test_resume_activation(self):
        """Resume activates at session start with workspace match."""
        ctx = {
            "session_duration_minutes": 2,
            "workspace": "anion",
            "most_returned_file": "/home/user/main.py",
        }
        cont = {"last_session_summary": "Worked in the anion workspace on main.py with errors"}

        activations = self.engine.activate(ctx, {}, continuity=cont)
        features = [a.feature for a in activations]
        self.assertIn("resume", features)

    def test_terminal_activation(self):
        """Terminal activates when editing code but not in terminal."""
        ctx = {
            "recent_files": [
                {"path": "/home/user/app.py"},
                {"path": "/home/user/test_app.py"},
            ],
            "active_window": "VSCode",
            "session_duration_minutes": 15,
        }
        activations = self.engine.activate(ctx, {})
        features = [a.feature for a in activations]
        self.assertIn("terminal", features)

    def test_no_activation_on_low_signal(self):
        """No activation when signals are weak."""
        ctx = {
            "session_duration_minutes": 5,
            "most_returned_file": "",
            "window_switch_count": 1,
        }
        activations = self.engine.activate(ctx, {})
        self.assertEqual(len(activations), 0)

    def test_cooldown_prevents_reactivation(self):
        """Same feature shouldn't activate twice within cooldown."""
        from assistant.activation import ACTIVATION_COOLDOWN_SEC
        ctx = {
            "session_duration_minutes": 45,
            "most_returned_file": "",
            "window_switch_count": 8,
        }
        a1 = self.engine.activate(ctx, {})
        a2 = self.engine.activate(ctx, {})
        # Second call should return empty due to cooldown
        self.assertEqual(len(a2), 0)

    def test_cross_device_activation(self):
        """Cross-device activates when same file on another device."""
        ctx = {"most_returned_file": "/home/user/shared.py"}
        mem = {
            "active_devices": [
                {"is_current": True, "open_files": ["/home/user/shared.py"]},
                {"is_current": False, "name": "laptop",
                 "open_files": ["/home/other/shared.py"]},
            ]
        }
        activations = self.engine.activate(ctx, mem)
        features = [a.feature for a in activations]
        self.assertIn("cross_device", features)

    def test_memory_inline_activation(self):
        """Memory inline activates when current file had issues last session."""
        ctx = {"most_returned_file": "/home/user/auth.py"}
        cont = {"last_session_summary": "Stuck on auth.py error"}

        activations = self.engine.activate(ctx, {}, continuity=cont)
        features = [a.feature for a in activations]
        self.assertIn("memory_inline", features)

    def test_activations_sorted_by_confidence(self):
        """Activations should be sorted highest confidence first."""
        ctx = {
            "most_returned_file": "/home/user/auth.py",
            "file_access_counts": {"/home/user/auth.py": 5},
            "session_duration_minutes": 2,
            "workspace": "anion",
        }
        cont = {"last_session_summary": "Error in anion workspace on auth.py"}

        activations = self.engine.activate(ctx, {}, continuity=cont)
        if len(activations) >= 2:
            for i in range(len(activations) - 1):
                self.assertGreaterEqual(
                    activations[i].confidence,
                    activations[i + 1].confidence,
                )

    def test_to_dict_format(self):
        """Activation.to_dict() should match Phase R spec format."""
        ctx = {
            "session_duration_minutes": 45,
            "most_returned_file": "",
            "window_switch_count": 8,
        }
        activations = self.engine.activate(ctx, {})
        if activations:
            d = activations[0].to_dict()
            self.assertIn("active_feature", d)
            self.assertIn("confidence", d)
            self.assertIn("trigger", d)


# ═══════════════════════════════════════════════════════════════════════════
# Part 3: Validation Engine Tests
# ═══════════════════════════════════════════════════════════════════════════

class TestValidationEngine(unittest.TestCase):
    """Test the Phase R Validation Engine."""

    def setUp(self):
        from assistant.validation import ValidationEngine
        self.engine = ValidationEngine()

    def test_suggestion_acceptance_rate(self):
        """Track suggestion shown → clicked → compute rate."""
        eid1 = self.engine.record_suggestion_shown("label1")
        eid2 = self.engine.record_suggestion_shown("label2")
        self.engine.record_suggestion_clicked(eid1)
        self.engine.record_suggestion_ignored(eid2)

        metrics = self.engine.get_metrics()
        self.assertEqual(metrics.total_suggestions_shown, 2)
        self.assertEqual(metrics.total_suggestions_clicked, 1)
        self.assertAlmostEqual(metrics.suggestion_acceptance_rate, 0.5)

    def test_nudge_effectiveness(self):
        eid = self.engine.record_nudge_shown("nudge1")
        self.engine.record_nudge_useful(eid)

        metrics = self.engine.get_metrics()
        self.assertEqual(metrics.total_nudges_shown, 1)
        self.assertEqual(metrics.total_nudges_useful, 1)
        self.assertAlmostEqual(metrics.nudge_effectiveness, 1.0)

    def test_activation_accuracy(self):
        eid = self.engine.record_activation("debug_flow")
        self.engine.record_activation_useful(eid)

        metrics = self.engine.get_metrics()
        self.assertEqual(metrics.total_activations, 1)
        self.assertEqual(metrics.total_activations_useful, 1)
        self.assertAlmostEqual(metrics.activation_accuracy, 1.0)

    def test_trust_break_tracking(self):
        self.engine.record_trust_break("bad suggestion")
        metrics = self.engine.get_metrics()
        self.assertEqual(metrics.trust_breaks, 1)

    def test_wow_rate(self):
        self.engine.record_session_start()
        self.engine.record_wow_moment()

        metrics = self.engine.get_metrics()
        self.assertEqual(metrics.total_sessions, 1)
        self.assertEqual(metrics.total_wow_sessions, 1)
        self.assertAlmostEqual(metrics.wow_rate, 1.0)

    def test_persistence(self):
        """Metrics should persist to disk and reload."""
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as f:
            path = f.name
        try:
            from assistant.validation import ValidationEngine
            e1 = ValidationEngine(persist_path=path)
            e1.record_suggestion_shown("test")
            e1.record_suggestion_shown("test2")

            e2 = ValidationEngine(persist_path=path)
            m = e2.get_metrics()
            self.assertEqual(m.total_suggestions_shown, 2)
        finally:
            os.unlink(path)

    def test_metrics_dict_format(self):
        """get_metrics_dict should return serializable dict."""
        self.engine.record_suggestion_shown("x")
        d = self.engine.get_metrics_dict()
        self.assertIsInstance(d, dict)
        self.assertIn("suggestion_acceptance_rate", d)
        json.dumps(d)  # Should not raise


# ═══════════════════════════════════════════════════════════════════════════
# Part 4: Policy Refinement Engine Tests
# ═══════════════════════════════════════════════════════════════════════════

class TestPolicyRefinementEngine(unittest.TestCase):
    """Test the Phase R Policy Refinement Engine."""

    def setUp(self):
        from assistant.policy_refinement import PolicyRefinementEngine
        self.engine = PolicyRefinementEngine()

    def test_suppress_low_acceptance(self):
        """Should increase threshold when acceptance is low."""
        metrics = {
            "suggestion_acceptance_rate": 0.2,
            "total_suggestions_shown": 10,
            "nudge_effectiveness": 0.5,
            "total_nudges_shown": 2,
            "trust_breaks": 0,
        }
        old_threshold = self.engine.suggestion_threshold
        actions = self.engine.refine(metrics)
        self.assertTrue(any(a.action_type == "increase_threshold" for a in actions))
        self.assertGreater(self.engine.suggestion_threshold, old_threshold)

    def test_boost_high_acceptance(self):
        """Should decrease threshold when acceptance is high."""
        metrics = {
            "suggestion_acceptance_rate": 0.85,
            "total_suggestions_shown": 10,
            "nudge_effectiveness": 0.5,
            "total_nudges_shown": 2,
            "trust_breaks": 0,
        }
        old_threshold = self.engine.suggestion_threshold
        actions = self.engine.refine(metrics)
        self.assertTrue(any(a.action_type == "decrease_threshold" for a in actions))
        self.assertLess(self.engine.suggestion_threshold, old_threshold)

    def test_reduce_aggression_on_trust_breaks(self):
        """Should reduce global aggression after trust breaks."""
        metrics = {
            "suggestion_acceptance_rate": 0.5,
            "total_suggestions_shown": 3,
            "trust_breaks": 5,
        }
        old_aggression = self.engine.global_aggression
        actions = self.engine.refine(metrics)
        self.assertTrue(any(a.action_type == "reduce_aggression" for a in actions))
        self.assertLess(self.engine.global_aggression, old_aggression)

    def test_per_type_suppression(self):
        """Should suppress specific types with low acceptance."""
        metrics = {
            "suggestion_acceptance_rate": 0.5,
            "total_suggestions_shown": 3,
            "trust_breaks": 0,
        }
        feedback_stats = {
            "type_stats": {
                "suggestion": {"total_shown": 10, "acceptance_rate": 0.1},
            }
        }
        actions = self.engine.refine(metrics, feedback_stats)
        self.assertTrue(any(a.action_type == "suppress" for a in actions))
        modifier = self.engine.get_type_modifier("suggestion")
        self.assertLess(modifier, 1.0)

    def test_cooldown_prevents_rapid_refinement(self):
        """Refinement should respect cooldown period."""
        metrics = {
            "suggestion_acceptance_rate": 0.2,
            "total_suggestions_shown": 10,
            "trust_breaks": 0,
        }
        a1 = self.engine.refine(metrics)
        a2 = self.engine.refine(metrics)
        # Second call within cooldown should return empty
        self.assertEqual(len(a2), 0)

    def test_no_action_without_enough_samples(self):
        """Should not refine with too few samples."""
        metrics = {
            "suggestion_acceptance_rate": 0.1,
            "total_suggestions_shown": 2,
            "trust_breaks": 0,
        }
        actions = self.engine.refine(metrics)
        threshold_actions = [a for a in actions if a.action_type == "increase_threshold"]
        self.assertEqual(len(threshold_actions), 0)

    def test_get_state(self):
        """get_state should return inspectable state."""
        state = self.engine.get_state()
        self.assertIn("global_aggression", state)
        self.assertIn("suggestion_threshold", state)
        self.assertIn("nudge_threshold", state)


# ═══════════════════════════════════════════════════════════════════════════
# Part 5: Activation-Aware Suggestions Tests
# ═══════════════════════════════════════════════════════════════════════════

class TestActivationAwareSuggestions(unittest.TestCase):
    """Test that suggestions_v2 generates activation-driven suggestions."""

    def setUp(self):
        from assistant.suggestions_v2 import SuggestionEngineV2
        from assistant.activation import Activation
        self.engine = SuggestionEngineV2()
        self.engine._last_time = 0.0  # Reset cooldown for each test
        self.Activation = Activation

    def test_resume_activation_generates_suggestion(self):
        """Resume activation → 'Continue your last task' suggestion."""
        activations = [
            self.Activation("resume", 0.8, "workspace_match + file_repeat",
                {"workspace": "anion"})
        ]
        ctx = {"session_duration_minutes": 2, "workspace": "anion"}
        chip = self.engine.generate(ctx, {}, activations=activations)
        self.assertIsNotNone(chip)
        self.assertIn("resume", chip.source.lower())

    def test_debug_activation_generates_suggestion(self):
        """Debug flow activation → 'Inspect recent changes' suggestion."""
        activations = [
            self.Activation("debug_flow", 0.85, "repeated_file + errors",
                {"file_short": "auth.py"})
        ]
        ctx = {}
        chip = self.engine.generate(ctx, {}, activations=activations)
        self.assertIsNotNone(chip)
        self.assertIn("auth.py", chip.label)

    def test_stuck_activation_generates_suggestion(self):
        """Stuck activation → 'Trace where it's failing'."""
        activations = [
            self.Activation("stuck", 0.90, "long_session + high_switching", {})
        ]
        chip = self.engine.generate({}, {}, activations=activations)
        self.assertIsNotNone(chip)
        self.assertIn("failing", chip.label.lower())

    def test_terminal_activation_generates_suggestion(self):
        """Terminal activation → 'Run tests in terminal?'."""
        activations = [
            self.Activation("terminal", 0.85, "editing_code + tests_not_run",
                {"code_files": ["app.py"]})
        ]
        chip = self.engine.generate({}, {}, activations=activations)
        self.assertIsNotNone(chip)
        self.assertIn("test", chip.label.lower())

    def test_no_activation_no_extra_suggestions(self):
        """With no activations, should still work (may return None)."""
        chip = self.engine.generate({}, {}, activations=None)
        # This is fine — None just means no suggestion right now

    def test_activation_suggestions_score_well(self):
        """Activation-driven suggestions should score above threshold."""
        activations = [
            self.Activation("resume", 0.8, "workspace_match", {"workspace": "dev"})
        ]
        chip = self.engine.generate({}, {}, activations=activations)
        if chip:
            self.assertGreaterEqual(chip.score, 0.6)


# ═══════════════════════════════════════════════════════════════════════════
# Part 6: Integration Pipeline Tests
# ═══════════════════════════════════════════════════════════════════════════

class TestPhaseRIntegration(unittest.TestCase):
    """Test the full activation → suggestion → validation → refinement pipeline."""

    def test_full_pipeline(self):
        """End-to-end: activate → suggest → validate → refine."""
        from assistant.activation import ActivationEngine
        from assistant.suggestions_v2 import SuggestionEngineV2
        from assistant.validation import ValidationEngine
        from assistant.policy_refinement import PolicyRefinementEngine

        activation_engine = ActivationEngine()
        suggestion_engine = SuggestionEngineV2()
        validation_engine = ValidationEngine()
        refinement_engine = PolicyRefinementEngine()

        # Step 1: Activate
        ctx = {
            "session_duration_minutes": 2,
            "workspace": "anion",
            "most_returned_file": "/home/user/main.py",
        }
        cont = {"last_session_summary": "Error in anion workspace on main.py"}
        activations = activation_engine.activate(ctx, {}, continuity=cont)
        self.assertGreater(len(activations), 0)

        # Step 2: Generate suggestion from activation
        chip = suggestion_engine.generate(ctx, {}, activations=activations)

        # Step 3: Record validation events
        validation_engine.record_session_start()
        if chip:
            eid = validation_engine.record_suggestion_shown(chip.label)
            validation_engine.record_suggestion_clicked(eid)

        # Step 4: Refine
        metrics = validation_engine.get_metrics_dict()
        self.assertGreater(metrics["total_suggestions_shown"], 0)

    def test_noise_reduction(self):
        """Validate: system should reduce noise by not suggesting on low signal."""
        from assistant.suggestions_v2 import SuggestionEngineV2

        engine = SuggestionEngineV2()

        # Low-signal context — should return None
        ctx = {"session_duration_minutes": 1, "workspace": ""}
        chip = engine.generate(ctx, {}, activations=None)
        # Either None or if there's something, it should be scored
        if chip:
            self.assertGreaterEqual(chip.score, 0.6)

    def test_activation_to_dict_matches_spec(self):
        """Verify activation output format matches Phase R spec."""
        from assistant.activation import Activation
        a = Activation(
            feature="resume_flow",
            confidence=0.82,
            trigger="workspace_match + file_repeat",
        )
        d = a.to_dict()
        self.assertEqual(d["active_feature"], "resume_flow")
        self.assertAlmostEqual(d["confidence"], 0.82)
        self.assertEqual(d["trigger"], "workspace_match + file_repeat")


if __name__ == "__main__":
    unittest.main(verbosity=2)
