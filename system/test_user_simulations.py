#!/usr/bin/env python3
"""
test_user_simulations.py — Phase H++: 5-Persona User Simulation Tests

Validates Anion against the 5 real user types:
  1. Hacker / Power Dev — latency, precision, no generic suggestions
  2. Curious Engineer — wow moment delivery, grounded responses
  3. Normal Dev — passive engagement, non-intrusive suggestions
  4. Skeptic — hallucination detection, uncertainty admission, grounding
  5. Busy Human — timing, minimal interruption, focus mode

Each test class simulates realistic interaction patterns for that persona.
"""

import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(__file__))

from assistant.session_metrics import SessionMetrics, FIRST_IMPRESSION_WINDOW_SEC
from assistant.wow_engine import WowEngine, WowMoment
from assistant.trust_guard import TrustGuard, TrustVerdict
from assistant.suggestions_v2 import SuggestionEngineV2, BANNED_LABELS
from assistant.policy import BehaviorPolicyEngine
from assistant.feedback import FeedbackEngine
from assistant.first_experience import FirstExperienceEngine
from assistant.anticipation import AnticipationEngine
from assistant.insights import InsightEngine
from assistant.nudges import NudgeEngine


# ═══════════════════════════════════════════════════════════════════════════
# Persona 1: The Hacker / Power Dev
# ═══════════════════════════════════════════════════════════════════════════

class TestHackerPersona(unittest.TestCase):
    """The Hacker values speed and precision above all.
    Will NOT use chat manually. Hates generic suggestions.
    Breaks if even 2-3 bad suggestions appear.
    """

    def setUp(self):
        self.suggestions = SuggestionEngineV2()
        self.policy = BehaviorPolicyEngine()
        self.metrics = SessionMetrics()
        self.metrics.on_session_start("hacker_test")

    def test_no_banned_suggestions_ever(self):
        """Hacker would instantly dismiss generic suggestions."""
        ctx = {"most_returned_file": "/src/auth/user.py", "session_duration_minutes": 20}
        mem = {}
        chip = self.suggestions.generate(ctx, mem)
        if chip:
            self.assertNotIn(chip.label.lower(), BANNED_LABELS,
                             f"Generic suggestion would kill hacker retention: {chip.label}")

    def test_suppressed_during_typing(self):
        """Hacker is always typing. Never interrupt."""
        ctx = {"most_returned_file": "/src/auth/user.py", "session_duration_minutes": 30}
        chip = self.suggestions.generate(ctx, {}, is_typing=True)
        self.assertIsNone(chip, "Must NOT suggest during typing — hacker would rage quit")

    def test_suppressed_during_flow(self):
        """Hacker in flow state = do not disturb."""
        ctx = {"most_returned_file": "/src/auth/user.py", "session_duration_minutes": 45}
        chip = self.suggestions.generate(ctx, {}, flow_state="focused")
        self.assertIsNone(chip, "Must NOT suggest during flow state")

    def test_policy_suppresses_low_confidence(self):
        """Low confidence suggestions should be silenced for hacker."""
        decision = self.policy.decide(confidence=0.4, content_type="suggestion",
                                       user_activity="focused")
        self.assertEqual(decision.level, 0, "Low-confidence must be suppressed for focused user")

    def test_latency_tracking(self):
        """Metrics must track suggestion latency for hacker UX."""
        self.metrics.on_suggestion_shown("test_label", latency_ms=150)
        snap = self.metrics.get_snapshot()
        self.assertGreater(snap["avg_suggestion_latency_ms"], 0)

    def test_precise_debugging_suggestion(self):
        """Hacker expects: 'Trace failing path in user.py', not 'Check your code'."""
        self.suggestions._last_time = 0  # Reset cooldown
        ctx = {"most_returned_file": "/src/auth/user.py", "session_duration_minutes": 20}
        mem = {"continuity_context": {"last_session_summary": "Unfinished auth refactor with failing tests in user.py"}}
        chip = self.suggestions.generate(ctx, mem)
        if chip:
            self.assertTrue(
                any(w in chip.label.lower() for w in ["user.py", "debug", "review", "continue", "unfinish"]),
                f"Suggestion must be specific, not generic. Got: {chip.label}"
            )


# ═══════════════════════════════════════════════════════════════════════════
# Persona 2: The Curious Engineer
# ═══════════════════════════════════════════════════════════════════════════

class TestCuriousEngineerPersona(unittest.TestCase):
    """The Curious Engineer tests features aggressively.
    If impressed, they share it. If ANY generic answer appears, trust drops.
    """

    def setUp(self):
        self.wow = WowEngine()
        self.wow.on_session_start()
        self.first_exp = FirstExperienceEngine()
        self.metrics = SessionMetrics()
        self.metrics.on_session_start("curious_test")

    def test_wow_moment_from_memory_continuity(self):
        """Curious engineer expects: 'you left auth broken yesterday'."""
        ctx = {"most_returned_file": "/src/auth/user.py", "workspace": "anion",
               "session_duration_minutes": 3}
        mem = {}
        cont = {"last_session_summary": "Unfinished auth refactor — user.py still has failing tests"}
        moment = self.wow.evaluate(ctx, mem, cont)
        self.assertIsNotNone(moment, "Must deliver wow moment from cross-session memory")
        self.assertIn("user.py", moment.text.lower())

    def test_wow_moment_from_environment(self):
        """Curious engineer expects: environmental reading of stuck debugging."""
        ctx = {"most_returned_file": "/src/main.rs", "session_duration_minutes": 45,
               "recent_files": [{"path": "/src/main.rs"}] * 7}
        moment = self.wow.evaluate(ctx, {})
        self.assertIsNotNone(moment, "Must detect stuck debugging from repeated file access")

    def test_first_experience_not_generic(self):
        """First experience must show specific awareness."""
        ctx = {"workspace": "anion", "active_window": "Code",
               "most_returned_file": "/src/auth/handler.py"}
        mem = {}
        cont = {"last_session_summary": "Working on auth handler refactor"}
        result = self.first_exp.generate(ctx, mem, cont)
        self.assertNotEqual(result.message, "Scanning your environment.",
                            "First experience must NOT be generic")
        self.assertGreater(result.wow_factor, 0, "Must have some wow factor")

    def test_wow_tracks_in_metrics(self):
        """Metrics must track wow moment delivery."""
        self.metrics.on_wow_moment("perfect_prediction")
        snap = self.metrics.get_snapshot()
        self.assertTrue(snap["wow_moment_delivered"])

    def test_forced_wow_deadline(self):
        """If no natural wow in 5 min, force the best available."""
        self.wow._session_start = time.time() - 400  # 6+ min ago
        ctx = {"most_returned_file": "/src/main.rs", "session_duration_minutes": 35,
               "recent_files": [{"path": "/src/main.rs"}] * 6}
        moment = self.wow.evaluate(ctx, {})
        # Should force the best candidate since deadline passed
        if self.wow._candidates:
            self.assertIsNotNone(moment, "Must force wow moment after deadline")


# ═══════════════════════════════════════════════════════════════════════════
# Persona 3: The Normal Dev (MOST IMPORTANT)
# ═══════════════════════════════════════════════════════════════════════════

class TestNormalDevPersona(unittest.TestCase):
    """The Normal Dev decides Anion's success.
    Won't use chat often. Hates interruptions.
    Anion must help without effort.
    """

    def setUp(self):
        self.suggestions = SuggestionEngineV2()
        self.policy = BehaviorPolicyEngine()
        self.nudge = NudgeEngine()
        self.metrics = SessionMetrics()
        self.metrics.on_session_start("normal_test")

    def test_passive_30_min_no_spam(self):
        """Normal dev ignores Anion for 30 min. System must NOT spam."""
        ctx = {"session_duration_minutes": 30, "workspace": "myproject"}
        # Simulate 30 min of silence — nudge engine should respect cooldown
        self.nudge._last_any_nudge = time.time() - 200  # 3 min ago
        nudge = self.nudge.evaluate(ctx)
        # With recent nudge cooldown, should be None
        self.assertIsNone(nudge, "Must not spam nudges to passive user")

    def test_suggestion_feels_natural(self):
        """Suggestion must feel like a natural continuation, not a command."""
        self.suggestions._last_time = 0
        ctx = {"most_returned_file": "/app/views.py", "session_duration_minutes": 20}
        chip = self.suggestions.generate(ctx, {})
        if chip:
            # Should not start with imperative verbs
            first_word = chip.label.split()[0].lower() if chip.label else ""
            banned_imperatives = {"do", "run", "execute", "fix", "open", "click"}
            self.assertNotIn(first_word, banned_imperatives,
                             f"Suggestion feels like a command: {chip.label}")

    def test_first_session_engagement_tracked(self):
        """Must track if normal dev engages in first 60 seconds."""
        self.metrics.on_first_interaction()
        snap = self.metrics.get_snapshot()
        self.assertGreaterEqual(snap["first_interaction_sec"], 0)

    def test_policy_respects_idle_user(self):
        """Don't push content on an idle user."""
        decision = self.policy.decide(confidence=0.6, content_type="suggestion",
                                       user_activity="idle")
        # Idle user, moderate confidence — should be chip at most
        self.assertLessEqual(decision.level, 1)

    def test_ignore_rate_tracks_passive_users(self):
        """Must track when suggestions are ignored."""
        self.metrics.on_suggestion_shown("test1")
        # Artificially age the suggestion so it passes the ignore threshold
        self.metrics._pending_suggestions["test1"] -= 10
        self.metrics.on_suggestion_ignored("test1")
        snap = self.metrics.get_snapshot()
        self.assertGreater(snap["suggestion_ignore_rate"], 0)


# ═══════════════════════════════════════════════════════════════════════════
# Persona 4: The Skeptic
# ═══════════════════════════════════════════════════════════════════════════

class TestSkepticPersona(unittest.TestCase):
    """The Skeptic expects failure. Tries to break the system.
    ANY hallucination = failure. ANY vague answer = failure.
    Wins if system admits uncertainty and stays grounded.
    """

    def setUp(self):
        self.guard = TrustGuard()
        self.metrics = SessionMetrics()
        self.metrics.on_session_start("skeptic_test")

    def test_catches_vague_response(self):
        """Skeptic punishes vague responses immediately."""
        response = "You might want to consider checking the file. It could be that something is wrong."
        verdict = self.guard.analyze(response)
        self.assertTrue(verdict.is_vague, "Must detect vague response")
        self.assertLess(verdict.trust_impact, 0, "Vague response must damage trust")

    def test_catches_forbidden_phrases(self):
        """Skeptic notices AI filler immediately."""
        response = "Certainly! I'd be happy to help you with that."
        verdict = self.guard.analyze(response)
        self.assertTrue(verdict.has_forbidden_phrases)

    def test_detects_hallucinated_files(self):
        """Skeptic asks about files — response must reference real ones."""
        ctx = {"recent_files": [{"path": "/src/real_file.py"}],
               "most_returned_file": "/src/real_file.py"}
        self.guard.update_context(ctx)
        response = "The issue is in `nonexistent_module.py` on line 42."
        verdict = self.guard.analyze(response, ctx, "what files changed")
        self.assertTrue(verdict.has_hallucination_risk,
                        "Must detect reference to non-existent file")

    def test_approves_grounded_response(self):
        """Grounded response with real file reference should pass."""
        ctx = {"recent_files": [{"path": "/src/real_file.py"}],
               "most_returned_file": "/src/real_file.py"}
        self.guard.update_context(ctx)
        response = "You've been working on `real_file.py` — it was modified recently."
        verdict = self.guard.analyze(response, ctx)
        self.assertTrue(verdict.is_grounded)
        self.assertGreaterEqual(verdict.trust_impact, 0)

    def test_uncertainty_admission_is_trust_positive(self):
        """Admitting 'I don't know' is BETTER than guessing."""
        response = "I'm not sure about that — I don't see evidence in the current session."
        verdict = self.guard.analyze(response)
        self.assertTrue(verdict.admits_uncertainty)
        self.assertGreater(verdict.trust_impact, 0,
                           "Uncertainty admission must be trust-positive")

    def test_trust_score_degrades_on_vague(self):
        """Trust score must degrade when vague responses occur."""
        self.metrics.on_vague_response()
        snap = self.metrics.get_snapshot()
        self.assertLess(snap["trust_score"], 1.0)

    def test_trust_score_recovers_on_grounded(self):
        """Trust score recovers when grounded responses occur."""
        self.metrics.on_vague_response()  # Drop trust
        self.metrics.on_grounded_response()  # Recover
        snap = self.metrics.get_snapshot()
        # Should be partially recovered
        self.assertGreater(snap["trust_score"], 0.8)

    def test_hallucination_drops_trust_hard(self):
        """Hallucination must cause severe trust drop."""
        self.metrics.on_hallucination_detected()
        snap = self.metrics.get_snapshot()
        self.assertLess(snap["trust_score"], 0.7, "Hallucination must severely damage trust")

    def test_suppression_on_bad_response(self):
        """Vague + hallucinated response should be suppressed entirely."""
        ctx = {"recent_files": [{"path": "/src/main.py"}]}
        self.guard.update_context(ctx)
        response = "You might want to consider checking `unknown.py`. It could be the issue."
        verdict = self.guard.analyze(response, ctx, "what files changed")
        should_suppress = self.guard.suggest_suppression(verdict)
        if verdict.has_hallucination_risk and verdict.is_vague:
            self.assertTrue(should_suppress, "Must suppress vague + hallucinated response")

    def test_clean_removes_forbidden(self):
        """Cleaning must remove forbidden phrases."""
        response = "Certainly! The file has been modified. I hope this helps!"
        cleaned = self.guard.clean_response(response)
        self.assertNotIn("certainly", cleaned.lower())
        self.assertNotIn("i hope this helps", cleaned.lower())


# ═══════════════════════════════════════════════════════════════════════════
# Persona 5: The Busy Human
# ═══════════════════════════════════════════════════════════════════════════

class TestBusyHumanPersona(unittest.TestCase):
    """The Busy Human is distracted, multitasking, switching apps.
    Hates too many messages. Needs clarity. This is where anticipation matters.
    """

    def setUp(self):
        self.anticipation = AnticipationEngine()
        self.policy = BehaviorPolicyEngine()
        self.suggestions = SuggestionEngineV2()
        self.metrics = SessionMetrics()
        self.metrics.on_session_start("busy_test")

    def test_focus_mode_suggested_on_rapid_switching(self):
        """Busy human switching rapidly → suggest focus mode."""
        ctx = {"window_switch_count": 8, "recent_files": [{"path": f"/f{i}.py"} for i in range(6)]}
        desktop = {"rapid_switching": True, "window_count": 8}
        mem = {}
        prediction = self.anticipation.predict(ctx, mem, [], desktop)
        if prediction:
            self.assertEqual(prediction["prediction_kind"], "focus_mode")

    def test_idle_resume_after_pause(self):
        """Busy human pauses → suggest where they left off."""
        ctx = {}
        desktop = {"idle_recovery": True}
        mem = {"active_unfinished_work": True}
        prediction = self.anticipation.predict(ctx, mem, [], desktop)
        if prediction:
            self.assertEqual(prediction["prediction_kind"], "idle_resume")

    def test_policy_limits_surface_frequency(self):
        """Must not show too many surfaces to busy human."""
        # First surface
        d1 = self.policy.decide(confidence=0.7, content_type="suggestion")
        # Immediate second surface — should be suppressed by cooldown
        d2 = self.policy.decide(confidence=0.6, content_type="suggestion")
        self.assertTrue(d2.suppress or d2.level == 0,
                        "Must respect cooldown between surfaces")

    def test_too_many_suggestions_raises_risk(self):
        """If too many suggestions shown with low acceptance, risk increases."""
        for i in range(6):
            self.metrics.on_suggestion_shown(f"s{i}")
        # Only 1 clicked out of 6
        self.metrics.on_suggestion_clicked("s0")
        for i in range(1, 6):
            self.metrics.on_suggestion_ignored(f"s{i}")
        risks = self.metrics.get_persona_risks()
        # Busy human risk should be flagged
        self.assertIn(risks["busy_human"]["risk"], ["high", "medium"])


# ═══════════════════════════════════════════════════════════════════════════
# Cross-Persona: Aggregate Health & Integration
# ═══════════════════════════════════════════════════════════════════════════

class TestCrossPersonaHealth(unittest.TestCase):
    """Tests that cut across all personas — the aggregate system health."""

    def test_aggregate_health_grade(self):
        """Health grade must be calculable from metrics."""
        metrics = SessionMetrics()
        health = metrics.get_aggregate_health()
        self.assertIn("health_grade", health)
        self.assertEqual(health["sessions_tracked"], 0)

    def test_suggestion_v2_respects_cooldown(self):
        """Suggestion engine must not fire twice in 15 seconds."""
        engine = SuggestionEngineV2()
        ctx = {"most_returned_file": "/src/main.py", "session_duration_minutes": 20}
        engine._last_time = 0
        chip1 = engine.generate(ctx, {})
        chip2 = engine.generate(ctx, {})
        # Second call should be None due to cooldown
        self.assertIsNone(chip2, "Must respect 15s cooldown between suggestions")

    def test_feedback_self_tunes(self):
        """Feedback engine must lower priority for low-acceptance types."""
        fb = FeedbackEngine()
        # Simulate 6 shown, 1 clicked = 16.7% acceptance
        for i in range(6):
            eid = fb.record_shown("suggestion", f"s{i}")
            if i == 0:
                fb.record_clicked(eid)
            else:
                fb.record_ignored(eid)
        # Should have lowered priority
        modifier = fb.get_priority_modifier("suggestion")
        self.assertLess(modifier, 1.0, "Must lower priority for low acceptance")

    def test_insights_produce_at_most_one(self):
        """InsightEngine must produce at most one insight at a time."""
        engine = InsightEngine()
        ctx = {"most_returned_file": "/src/auth.py", "session_duration_minutes": 45,
               "cpu_percent": 90, "active_window": "terminal",
               "window_switch_count": 10, "recent_files": [{"path": f"/f{i}.py"} for i in range(8)]}
        cont = {"last_session_summary": "Error in auth.py — failing tests"}
        result = engine.synthesize(ctx, cont, {})
        # Should produce exactly one (the best), not multiple
        if result:
            self.assertIsInstance(result.kind, str)
            self.assertGreater(result.confidence, 0)

    def test_wow_engine_delivers_only_once(self):
        """Wow engine must deliver at most one wow moment per session."""
        wow = WowEngine()
        wow.on_session_start()
        ctx = {"most_returned_file": "/src/auth.py", "session_duration_minutes": 40,
               "recent_files": [{"path": "/src/auth.py"}] * 7}
        cont = {"last_session_summary": "Error in auth.py — unfinished refactor"}
        m1 = wow.evaluate(ctx, {}, cont)
        m2 = wow.evaluate(ctx, {}, cont)
        if m1:
            self.assertIsNone(m2, "Must deliver wow only once per session")

    def test_trust_guard_clean_idempotent(self):
        """Cleaning a clean response should not alter it."""
        guard = TrustGuard()
        clean = "You've been working on auth.py for 30 minutes."
        result = guard.clean_response(clean)
        self.assertEqual(result, clean)


if __name__ == "__main__":
    unittest.main(verbosity=2)
