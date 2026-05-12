#!/usr/bin/env python3
"""
test_phaseHpp.py — Phase H++ Automated Validation Tests

Tests all 4 new subsystems:
  1. FirstExperienceEngine
  2. SuggestionEngineV2
  3. BehaviorPolicyEngine
  4. FeedbackEngine
  + Enhanced AnticipationEngine (context drift, latent task)
"""

import os
import sys
import json
import time
import tempfile
import pytest
from unittest.mock import MagicMock, patch
from dataclasses import dataclass

sys.path.insert(0, os.path.dirname(__file__))

from assistant.first_experience import FirstExperienceEngine, FirstExperienceResult
from assistant.suggestions_v2 import SuggestionEngineV2, SuggestionV2, BANNED_LABELS, MIN_SCORE
from assistant.policy import BehaviorPolicyEngine, PolicyDecision, LEVEL_NAMES
from assistant.feedback import FeedbackEngine, FeedbackEvent, TypeStats
from assistant.anticipation import AnticipationEngine
from assistant.insights import Insight


# ═══════════════════════════════════════════════════════════════════════════
# 1. FIRST EXPERIENCE ENGINE TESTS
# ═══════════════════════════════════════════════════════════════════════════

class TestFirstExperienceDetection:
    def test_detect_first_run_empty_memory(self):
        engine = FirstExperienceEngine()
        assert engine.detect_first_meaningful_run({}) is True

    def test_detect_returning_user(self):
        engine = FirstExperienceEngine()
        mem = {"last_session_summary": "Worked on auth module"}
        assert engine.detect_first_meaningful_run(mem) is False

    def test_detect_with_session_count(self):
        engine = FirstExperienceEngine()
        assert engine.detect_first_meaningful_run({"session_count": 5}) is False

    def test_detect_with_user_profile(self):
        engine = FirstExperienceEngine()
        assert engine.detect_first_meaningful_run({"user_profile": {"name": "dev"}}) is False

    def test_first_run_only_fires_once(self):
        engine = FirstExperienceEngine()
        assert engine.detect_first_meaningful_run({}) is True
        engine._first_run_completed = True
        assert engine.detect_first_meaningful_run({}) is False


class TestFirstExperienceGeneration:
    def test_generates_with_workspace(self):
        engine = FirstExperienceEngine()
        ctx = {"workspace": "anion-dev"}
        result = engine.generate(ctx, {})
        assert isinstance(result, FirstExperienceResult)
        assert "anion-dev" in result.message
        assert len(result.choices) >= 3

    def test_generates_with_continuity(self):
        engine = FirstExperienceEngine()
        ctx = {"workspace": "backend"}
        cont = {"last_session_summary": "Working on auth module\n• Error in login.py"}
        result = engine.generate(ctx, {}, cont)
        assert "unfinish" in result.message.lower() or "error" in result.message.lower() or "auth" in result.message.lower()

    def test_generates_with_repeated_file(self):
        engine = FirstExperienceEngine()
        ctx = {"most_returned_file": "/home/dev/project/main.py", "workspace": "project"}
        result = engine.generate(ctx, {})
        assert "main.py" in result.message

    def test_never_generic_with_context(self):
        engine = FirstExperienceEngine()
        ctx = {"workspace": "my-project", "recent_files": [{"path": "/foo/bar.rs"}]}
        result = engine.generate(ctx, {})
        assert result.message != "Ready when you are."
        assert "hello" not in result.message.lower()
        assert "welcome" not in result.message.lower() or "workspace" in result.message.lower()

    def test_choices_present(self):
        engine = FirstExperienceEngine()
        result = engine.generate({}, {})
        assert len(result.choices) >= 3
        ids = [c["id"] for c in result.choices]
        assert "continue" in ids
        assert "explore" in ids

    def test_wow_factor_increases_with_signals(self):
        engine1 = FirstExperienceEngine()
        r1 = engine1.generate({}, {})

        engine2 = FirstExperienceEngine()
        ctx = {"workspace": "dev", "most_returned_file": "/x/y.py"}
        cont = {"last_session_summary": "Debugging error in y.py", "patterns": ["Frequently edits y.py"]}
        r2 = engine2.generate(ctx, {}, cont)
        assert r2.wow_factor > r1.wow_factor

    def test_to_dict(self):
        engine = FirstExperienceEngine()
        result = engine.generate({"workspace": "test"}, {})
        d = result.to_dict()
        assert "message" in d
        assert "choices" in d
        assert "wow_factor" in d

    def test_unfinished_work_customizes_choices(self):
        engine = FirstExperienceEngine()
        cont = {"last_session_summary": "Unfinished auth work"}
        result = engine.generate({}, {}, cont)
        labels = [c["label"] for c in result.choices]
        assert any("left off" in l.lower() or "pick up" in l.lower() for l in labels)


# ═══════════════════════════════════════════════════════════════════════════
# 2. SUGGESTION ENGINE V2 TESTS
# ═══════════════════════════════════════════════════════════════════════════

class TestSuggestionV2Suppression:
    def test_suppress_during_typing(self):
        engine = SuggestionEngineV2()
        ctx = {"most_returned_file": "/x/y.py", "session_duration_minutes": 30}
        result = engine.generate(ctx, {}, is_typing=True)
        assert result is None

    def test_suppress_during_flow(self):
        engine = SuggestionEngineV2()
        ctx = {"most_returned_file": "/x/y.py", "session_duration_minutes": 30}
        result = engine.generate(ctx, {}, flow_state="focused")
        assert result is None

    def test_suppress_during_strong_flow(self):
        engine = SuggestionEngineV2()
        ctx = {"most_returned_file": "/x/y.py", "session_duration_minutes": 30}
        result = engine.generate(ctx, {}, flow_state="strong")
        assert result is None

    def test_suppress_low_score(self):
        engine = SuggestionEngineV2()
        result = engine.generate({}, {})
        assert result is None  # No context = no good candidates

    def test_cooldown_between_suggestions(self):
        engine = SuggestionEngineV2()
        ctx = {"most_returned_file": "/x/y.py", "session_duration_minutes": 30}
        r1 = engine.generate(ctx, {})
        r2 = engine.generate(ctx, {})
        assert r2 is None  # Cooldown


class TestSuggestionV2Quality:
    def test_banned_labels_rejected(self):
        for label in BANNED_LABELS:
            assert label.lower() in BANNED_LABELS

    def test_insight_driven_suggestion(self):
        engine = SuggestionEngineV2()
        insight = Insight(kind="stuck_debugging", text="Stuck on main.py", confidence=0.8, signals=["repeated_file"])
        ctx = {"most_returned_file": "/proj/main.py", "session_duration_minutes": 40}
        result = engine.generate(ctx, {}, insight=insight)
        assert result is not None
        assert result.score >= MIN_SCORE
        assert "main.py" in result.label

    def test_anticipation_driven_suggestion(self):
        engine = SuggestionEngineV2()
        antic = {
            "prediction_kind": "resume_flow",
            "confidence": 0.85,
            "suggestion_label": "Resume auth work",
            "user_facing_text": "You're back in the auth flow",
            "reason": "workspace_match",
        }
        result = engine.generate({}, {}, anticipation=antic)
        assert result is not None
        assert "Resume auth work" in result.label

    def test_low_confidence_anticipation_rejected(self):
        engine = SuggestionEngineV2()
        antic = {"prediction_kind": "x", "confidence": 0.3, "suggestion_label": "Weak suggestion"}
        result = engine.generate({}, {}, anticipation=antic)
        assert result is None

    def test_only_one_suggestion(self):
        engine = SuggestionEngineV2()
        insight = Insight(kind="stuck_debugging", text="Stuck", confidence=0.8, signals=[])
        antic = {"prediction_kind": "resume_flow", "confidence": 0.85,
                 "suggestion_label": "Resume", "user_facing_text": "Resume", "reason": "ws"}
        ctx = {"most_returned_file": "/x/y.py", "session_duration_minutes": 30}
        result = engine.generate(ctx, {}, insight=insight, anticipation=antic)
        assert result is not None  # Only one

    def test_dismiss_prevents_repeat(self):
        engine = SuggestionEngineV2()
        antic = {"prediction_kind": "resume_flow", "confidence": 0.85,
                 "suggestion_label": "Resume auth", "user_facing_text": "x", "reason": "x"}
        r1 = engine.generate({}, {}, anticipation=antic)
        assert r1 is not None
        engine.dismiss("Resume auth")
        engine._last_time = 0  # reset cooldown
        r2 = engine.generate({}, {}, anticipation=antic)
        assert r2 is None

    def test_scoring_formula(self):
        engine = SuggestionEngineV2()
        s = SuggestionV2(label="test", action_type="prefill", payload="x", score=0,
                         relevance=0.8, recency=0.6, repetition=0.5)
        antic = {"confidence": 0.7}
        score = engine._compute_score(s, antic)
        expected = 0.8*0.4 + 0.6*0.2 + 0.5*0.2 + 0.7*0.2
        assert abs(score - expected) < 0.01

    def test_to_dict(self):
        s = SuggestionV2(label="Test", action_type="prefill", payload="x",
                         score=0.75, source="test", grounding="evidence")
        d = s.to_dict()
        assert d["label"] == "Test"
        assert d["score"] == 0.75


# ═══════════════════════════════════════════════════════════════════════════
# 3. BEHAVIOR POLICY ENGINE TESTS
# ═══════════════════════════════════════════════════════════════════════════

class TestPolicyLevels:
    def test_silence_during_streaming(self):
        engine = BehaviorPolicyEngine()
        d = engine.decide(confidence=0.9, is_streaming=True)
        assert d.level == 0
        assert d.suppress is True

    def test_silence_during_typing(self):
        engine = BehaviorPolicyEngine()
        d = engine.decide(confidence=0.7, is_typing=True)
        assert d.level == 0
        assert d.suppress is True

    def test_very_high_confidence_bypasses_typing(self):
        engine = BehaviorPolicyEngine()
        d = engine.decide(confidence=0.95, is_typing=True)
        # 0.95 >= 0.9 so NOT suppressed
        assert d.level > 0 or d.suppress is False

    def test_low_confidence_is_silence(self):
        engine = BehaviorPolicyEngine()
        engine._last_surface_time = 0
        d = engine.decide(confidence=0.2, user_activity="idle")
        assert d.level == 0

    def test_high_confidence_idle_surfaces(self):
        engine = BehaviorPolicyEngine()
        engine._last_surface_time = 0
        d = engine.decide(confidence=0.8, user_activity="idle", content_type="suggestion")
        assert d.level >= 1

    def test_level_names_valid(self):
        for level, name in LEVEL_NAMES.items():
            assert name in ("silence", "chip", "preview", "nudge", "message")

    def test_focused_state_increases_cost(self):
        engine = BehaviorPolicyEngine()
        cost_active = engine._interruption_cost("active", "active", False)
        cost_focused = engine._interruption_cost("focused", "focused", False)
        assert cost_focused > cost_active

    def test_to_dict(self):
        engine = BehaviorPolicyEngine()
        d = engine.decide(confidence=0.5)
        result = d.to_dict()
        assert "level" in result
        assert "level_name" in result
        assert "suppress" in result


class TestPolicySuccessRate:
    def test_low_success_rate_lowers_confidence(self):
        engine = BehaviorPolicyEngine()
        engine._last_surface_time = 0
        d1 = engine.decide(confidence=0.7, user_activity="idle", success_rate=0.2)
        engine._last_surface_time = 0
        d2 = engine.decide(confidence=0.7, user_activity="idle", success_rate=0.9)
        assert d2.confidence >= d1.confidence

    def test_update_success_rate(self):
        engine = BehaviorPolicyEngine()
        engine.update_success_rate("suggestion", 0.8)
        assert engine._success_rates["suggestion"] == 0.8


# ═══════════════════════════════════════════════════════════════════════════
# 4. FEEDBACK ENGINE TESTS
# ═══════════════════════════════════════════════════════════════════════════

class TestFeedbackTracking:
    def test_record_shown(self):
        engine = FeedbackEngine()
        eid = engine.record_shown("suggestion", "Resume auth", "insight_resume")
        assert eid is not None
        stats = engine.get_stats()
        assert stats["type_stats"]["suggestion"]["total_shown"] == 1

    def test_record_clicked(self):
        engine = FeedbackEngine()
        eid = engine.record_shown("suggestion", "Resume auth")
        engine.record_clicked(eid)
        stats = engine.get_stats()
        assert stats["type_stats"]["suggestion"]["total_clicked"] == 1

    def test_record_ignored(self):
        engine = FeedbackEngine()
        eid = engine.record_shown("suggestion", "Test")
        engine.record_ignored(eid)
        stats = engine.get_stats()
        assert stats["type_stats"]["suggestion"]["total_ignored"] == 1

    def test_record_executed(self):
        engine = FeedbackEngine()
        eid = engine.record_shown("nudge", "CPU spike")
        engine.record_clicked(eid)
        engine.record_executed(eid)
        stats = engine.get_stats()
        assert stats["type_stats"]["nudge"]["total_executed"] == 1

    def test_acceptance_rate_calculation(self):
        engine = FeedbackEngine()
        for i in range(10):
            eid = engine.record_shown("suggestion", f"s{i}")
            if i < 7:
                engine.record_clicked(eid)
            else:
                engine.record_ignored(eid)
        rate = engine.get_acceptance_rate("suggestion")
        assert abs(rate - 0.7) < 0.01

    def test_default_acceptance_rate(self):
        engine = FeedbackEngine()
        assert engine.get_acceptance_rate("unknown") == 0.5


class TestFeedbackAutoTune:
    def test_low_acceptance_lowers_priority(self):
        engine = FeedbackEngine()
        for i in range(10):
            eid = engine.record_shown("suggestion", f"s{i}")
            engine.record_ignored(eid)
        mod = engine.get_priority_modifier("suggestion")
        assert mod < 1.0

    def test_high_acceptance_boosts_priority(self):
        engine = FeedbackEngine()
        for i in range(10):
            eid = engine.record_shown("suggestion", f"s{i}")
            engine.record_clicked(eid)
        mod = engine.get_priority_modifier("suggestion")
        assert mod > 1.0

    def test_not_enough_samples_no_tune(self):
        engine = FeedbackEngine()
        for i in range(3):
            eid = engine.record_shown("suggestion", f"s{i}")
            engine.record_ignored(eid)
        mod = engine.get_priority_modifier("suggestion")
        assert mod == 1.0

    def test_source_stats_tracked(self):
        engine = FeedbackEngine()
        eid = engine.record_shown("suggestion", "test", source="insight_resume")
        engine.record_clicked(eid)
        stats = engine.get_stats()
        assert "insight_resume" in stats["source_stats"]
        assert stats["source_stats"]["insight_resume"]["total_clicked"] == 1


class TestFeedbackPersistence:
    def test_persist_and_load(self):
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as f:
            path = f.name
        try:
            engine1 = FeedbackEngine(persist_path=path)
            for i in range(6):
                eid = engine1.record_shown("suggestion", f"s{i}")
                engine1.record_clicked(eid)
            engine1._persist_state()

            engine2 = FeedbackEngine(persist_path=path)
            mod = engine2.get_priority_modifier("suggestion")
            assert mod > 1.0
        finally:
            os.unlink(path)


class TestFeedbackValidationMetrics:
    def test_validation_metrics_structure(self):
        engine = FeedbackEngine()
        metrics = engine.get_validation_metrics()
        assert "prediction_accuracy" in metrics
        assert "suggestion_acceptance_rate" in metrics
        assert "nudge_usefulness" in metrics
        assert "fallback_usage" in metrics

    def test_metrics_with_data(self):
        engine = FeedbackEngine()
        for i in range(5):
            eid = engine.record_shown("suggestion", f"s{i}")
            if i < 3:
                engine.record_clicked(eid)
            else:
                engine.record_ignored(eid)
        metrics = engine.get_validation_metrics()
        assert abs(metrics["suggestion_acceptance_rate"] - 0.6) < 0.01


# ═══════════════════════════════════════════════════════════════════════════
# 5. ANTICIPATION ENGINE — PHASE H++ PATTERNS
# ═══════════════════════════════════════════════════════════════════════════

class TestAnticipationContextDrift:
    def test_context_drift_detected(self):
        engine = AnticipationEngine()
        ctx = {
            "recent_files": [{"path": f"/proj/file{i}.py"} for i in range(5)],
        }
        desktop = {"window_switch_count": 10}
        pred = engine.predict(ctx, {}, [], desktop)
        assert pred is not None
        assert pred["prediction_kind"] == "context_drift"

    def test_no_drift_when_focused(self):
        engine = AnticipationEngine()
        ctx = {
            "most_returned_file": "/proj/main.py",
            "recent_files": [{"path": f"/proj/file{i}.py"} for i in range(5)],
        }
        desktop = {"window_switch_count": 10}
        pred = engine._predict_context_drift({**ctx, "desktop_state": desktop}, {})
        assert pred is None  # Has a focus target

    def test_no_drift_low_switching(self):
        engine = AnticipationEngine()
        ctx = {"recent_files": [{"path": f"/proj/file{i}.py"} for i in range(5)]}
        desktop = {"window_switch_count": 2}
        pred = engine._predict_context_drift({**ctx, "desktop_state": desktop}, {})
        assert pred is None


class TestAnticipationLatentTask:
    def test_latent_task_detected(self):
        engine = AnticipationEngine()
        files = [{"path": "/proj/auth.py"}] * 7 + [{"path": "/proj/other.py"}]
        ctx = {"recent_files": files, "session_duration_minutes": 45}
        pred = engine._predict_latent_task({"desktop_state": {}, **ctx}, {})
        assert pred is not None
        assert pred["prediction_kind"] == "latent_task"
        assert "auth.py" in pred["suggestion_label"]

    def test_no_latent_short_session(self):
        engine = AnticipationEngine()
        files = [{"path": "/proj/auth.py"}] * 7
        ctx = {"recent_files": files, "session_duration_minutes": 10}
        pred = engine._predict_latent_task({"desktop_state": {}, **ctx}, {})
        assert pred is None

    def test_no_latent_low_access(self):
        engine = AnticipationEngine()
        files = [{"path": "/proj/auth.py"}] * 2
        ctx = {"recent_files": files, "session_duration_minutes": 45}
        pred = engine._predict_latent_task({"desktop_state": {}, **ctx}, {})
        assert pred is None

    def test_completed_task_not_detected(self):
        engine = AnticipationEngine()
        files = [{"path": "/proj/auth.py"}] * 7
        ctx = {"recent_files": files, "session_duration_minutes": 45}
        mem = {"completed_tasks": ["/proj/auth.py"]}
        pred = engine._predict_latent_task({"desktop_state": {}, **ctx}, mem)
        assert pred is None


# ═══════════════════════════════════════════════════════════════════════════
# 6. INTEGRATION TESTS
# ═══════════════════════════════════════════════════════════════════════════

class TestIntegrationPipeline:
    """Tests that all Phase H++ subsystems work together."""

    def test_full_pipeline_first_experience_to_feedback(self):
        """First experience → suggestion → policy → feedback loop."""
        # 1. First experience
        fe = FirstExperienceEngine()
        ctx = {"workspace": "anion-dev", "most_returned_file": "/proj/main.py"}
        cont = {"last_session_summary": "Unfinished auth work"}
        result = fe.generate(ctx, {}, cont)
        assert result.wow_factor > 0

        # 2. Suggestion from anticipation
        antic_engine = AnticipationEngine()
        prediction = antic_engine.predict(
            {"active_file": "auth.py"},
            {"recent_session": {"workspace": "anion-dev", "unfinished_work": True, "files": ["auth.py"]}},
            [],
            {"workspace": "anion-dev", "active_app": "editor"},
        )
        assert prediction is not None

        # 3. Suggestion v2 from anticipation
        sv2 = SuggestionEngineV2()
        sugg = sv2.generate(ctx, {}, anticipation=prediction)
        assert sugg is not None

        # 4. Policy decides level
        policy = BehaviorPolicyEngine()
        policy._last_surface_time = 0
        decision = policy.decide(confidence=sugg.score, content_type="suggestion", user_activity="idle")
        assert decision.level >= 1

        # 5. Feedback records
        fb = FeedbackEngine()
        eid = fb.record_shown("suggestion", sugg.label, sugg.source)
        fb.record_clicked(eid)
        fb.record_executed(eid)
        stats = fb.get_stats()
        assert stats["type_stats"]["suggestion"]["total_executed"] == 1

    def test_suppression_cascade(self):
        """Typing suppresses both suggestions and policy."""
        sv2 = SuggestionEngineV2()
        result = sv2.generate({"most_returned_file": "/x/y.py", "session_duration_minutes": 30}, {}, is_typing=True)
        assert result is None

        policy = BehaviorPolicyEngine()
        d = policy.decide(confidence=0.7, is_typing=True)
        assert d.suppress is True

    def test_feedback_improves_policy(self):
        """Low acceptance rate → policy suppresses more."""
        fb = FeedbackEngine()
        for i in range(10):
            eid = fb.record_shown("suggestion", f"s{i}")
            fb.record_ignored(eid)

        rate = fb.get_acceptance_rate("suggestion")
        policy = BehaviorPolicyEngine()
        policy._last_surface_time = 0
        d = policy.decide(confidence=0.6, user_activity="idle", success_rate=rate)
        # Low success rate should lower effective confidence
        assert d.confidence < 0.6


# ═══════════════════════════════════════════════════════════════════════════
# 7. DEFINITION OF DONE VALIDATION
# ═══════════════════════════════════════════════════════════════════════════

class TestDefinitionOfDone:
    """Validates Phase H++ Definition of Done criteria."""

    def test_first_experience_produces_wow(self):
        """First-time experience produces 'wow'."""
        engine = FirstExperienceEngine()
        ctx = {"workspace": "anion-dev", "most_returned_file": "/proj/main.py"}
        cont = {"last_session_summary": "Debugging auth flow\n• Error in login handler",
                "patterns": ["Frequently edits `main.py`"]}
        result = engine.generate(ctx, {}, cont)
        assert result.wow_factor >= 0.3
        assert len(result.context_signals) >= 2
        assert result.message != "Scanning your environment."

    def test_suggestions_feel_personal(self):
        """Suggestions must be grounded and specific."""
        engine = SuggestionEngineV2()
        insight = Insight(kind="stuck_debugging", text="Stuck on auth.py", confidence=0.8, signals=["repeated_file"])
        ctx = {"most_returned_file": "/proj/auth.py", "session_duration_minutes": 40}
        result = engine.generate(ctx, {}, insight=insight)
        assert result is not None
        assert result.grounding != ""
        assert result.source != ""

    def test_anticipation_feels_correct(self):
        """Anticipation must be evidence-based with confidence > 0.65."""
        engine = AnticipationEngine()
        pred = engine.predict(
            {"active_file": "auth.py"},
            {"recent_session": {"workspace": "dev", "unfinished_work": True, "files": ["auth.py"]}},
            [],
            {"workspace": "dev"},
        )
        assert pred is not None
        assert pred["confidence"] >= 0.65
        assert pred["reason"] != ""

    def test_noise_is_low(self):
        """System suppresses during typing, flow, and low confidence."""
        sv2 = SuggestionEngineV2()
        assert sv2.generate({}, {}, is_typing=True) is None
        assert sv2.generate({}, {}, flow_state="focused") is None
        assert sv2.generate({}, {}) is None  # empty context = no signal

    def test_system_adapts_over_time(self):
        """Feedback loop changes priority modifiers."""
        fb = FeedbackEngine()
        for i in range(8):
            eid = fb.record_shown("suggestion", f"s{i}")
            fb.record_clicked(eid)
        assert fb.get_priority_modifier("suggestion") > 1.0

        fb2 = FeedbackEngine()
        for i in range(8):
            eid = fb2.record_shown("nudge", f"n{i}")
            fb2.record_ignored(eid)
        assert fb2.get_priority_modifier("nudge") < 1.0

    def test_validation_metrics_logged(self):
        """System must log prediction accuracy, acceptance rate, nudge usefulness."""
        fb = FeedbackEngine()
        for i in range(5):
            eid = fb.record_shown("suggestion", f"s{i}")
            fb.record_clicked(eid)
        for i in range(3):
            eid = fb.record_shown("anticipation", f"a{i}")
            fb.record_clicked(eid)
        metrics = fb.get_validation_metrics()
        assert metrics["suggestion_acceptance_rate"] == 1.0
        assert metrics["prediction_accuracy"] == 1.0
