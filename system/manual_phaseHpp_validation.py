#!/usr/bin/env python3
"""
manual_phaseHpp_validation.py — Phase H++ Manual Validation Script

Run this to exercise all Phase H++ subsystems end-to-end and produce
a human-readable validation report.

Usage:
    python manual_phaseHpp_validation.py
"""

import os
import sys
import json
import time

sys.path.insert(0, os.path.dirname(__file__))

from assistant.first_experience import FirstExperienceEngine
from assistant.suggestions_v2 import SuggestionEngineV2
from assistant.policy import BehaviorPolicyEngine
from assistant.feedback import FeedbackEngine
from assistant.anticipation import AnticipationEngine
from assistant.insights import InsightEngine

PASS = "✅"
FAIL = "❌"
results = []


def check(name, condition, detail=""):
    status = PASS if condition else FAIL
    results.append((name, status, detail))
    print(f"  {status} {name}" + (f" — {detail}" if detail else ""))
    return condition


def section(title):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}")


def main():
    print("\n🚀 Phase H++ Manual Validation Report")
    print(f"   Time: {time.strftime('%Y-%m-%d %H:%M:%S')}")

    # ── 1. First Experience Engine ──────────────────────────────────
    section("1. First Experience Engine")

    fe = FirstExperienceEngine()

    # Test 1a: First run detection
    check("First run detection (empty memory)", fe.detect_first_meaningful_run({}))

    fe2 = FirstExperienceEngine()
    check("Returning user detection",
          not fe2.detect_first_meaningful_run({"last_session_summary": "x"}))

    # Test 1b: Context-aware generation
    fe3 = FirstExperienceEngine()
    ctx = {
        "workspace": "anion-dev",
        "most_returned_file": "/home/dev/anion/system/assistant/main.py",
        "recent_files": [{"path": "/home/dev/anion/system/assistant/main.py"}],
        "session_duration_minutes": 2,
    }
    cont = {
        "last_session_summary": "Debugging auth handler\n• Unfinished error in login.py",
        "patterns": ["Frequently edits `main.py`"],
    }
    result = fe3.generate(ctx, {}, cont)
    check("Generates non-generic message",
          result.message != "Ready when you are." and result.message != "Scanning your environment.",
          f'message="{result.message}"')
    check("Message is grounded (mentions real context)",
          any(w in result.message.lower() for w in ["anion", "main.py", "auth", "unfinish", "login"]),
          f'message="{result.message}"')
    check("Has choices", len(result.choices) >= 3, f"choices={len(result.choices)}")
    check("Wow factor > 0.3", result.wow_factor >= 0.3, f"wow={result.wow_factor:.2f}")
    check("Context signals captured", len(result.context_signals) >= 2,
          f"signals={result.context_signals}")

    # Test 1c: Serialization
    d = result.to_dict()
    check("to_dict() works", "message" in d and "choices" in d and "wow_factor" in d)

    # ── 2. Suggestion Engine v2 ────────────────────────────────────
    section("2. Suggestion Engine v2")

    sv2 = SuggestionEngineV2()

    # Test 2a: Suppression
    check("Suppressed during typing",
          sv2.generate(ctx, {}, is_typing=True) is None)
    check("Suppressed during flow",
          sv2.generate(ctx, {}, flow_state="focused") is None)
    check("Suppressed with no signals",
          sv2.generate({}, {}) is None)

    # Test 2b: Quality generation
    from assistant.insights import Insight
    insight = Insight(kind="stuck_debugging", text="Stuck on main.py",
                      confidence=0.8, signals=["repeated_file", "session_errors"])
    sugg = sv2.generate(ctx, {}, insight=insight)
    check("Generates suggestion from insight", sugg is not None)
    if sugg:
        check("Score >= 0.6", sugg.score >= 0.6, f"score={sugg.score:.2f}")
        check("Has grounding", sugg.grounding != "", f'grounding="{sugg.grounding}"')
        check("Not a banned label", sugg.label.lower() not in {"summarize file", "check system"})
        print(f"    → label: {sugg.label}")
        print(f"    → score: {sugg.score:.2f}")
        print(f"    → source: {sugg.source}")

    # Test 2c: Anticipation-driven
    sv2b = SuggestionEngineV2()
    antic = {
        "prediction_kind": "resume_flow", "confidence": 0.85,
        "suggestion_label": "Resume auth work",
        "user_facing_text": "You're back in the auth flow",
        "reason": "workspace_match + repeated_file",
    }
    sugg2 = sv2b.generate({}, {}, anticipation=antic)
    check("Generates from anticipation", sugg2 is not None)

    # Test 2d: Scoring formula
    from assistant.suggestions_v2 import SuggestionV2
    s = SuggestionV2(label="t", action_type="prefill", payload="x",
                     score=0, relevance=0.8, recency=0.6, repetition=0.5)
    score = sv2b._compute_score(s, {"confidence": 0.7})
    expected = 0.8*0.4 + 0.6*0.2 + 0.5*0.2 + 0.7*0.2
    check("Scoring formula correct", abs(score - expected) < 0.01,
          f"got={score:.3f} expected={expected:.3f}")

    # ── 3. Behavior Policy Engine ──────────────────────────────────
    section("3. Behavior Policy Engine")

    policy = BehaviorPolicyEngine()

    d_stream = policy.decide(confidence=0.9, is_streaming=True)
    check("Silence during streaming", d_stream.level == 0 and d_stream.suppress)

    d_typing = policy.decide(confidence=0.7, is_typing=True)
    check("Silence during typing", d_typing.level == 0 and d_typing.suppress)

    policy._last_surface_time = 0
    d_idle = policy.decide(confidence=0.8, user_activity="idle", content_type="suggestion")
    check("Surfaces for idle + high confidence", d_idle.level >= 1,
          f"level={d_idle.level} ({d_idle.level_name})")

    policy._last_surface_time = 0
    d_low = policy.decide(confidence=0.2, user_activity="idle")
    check("Silence for low confidence", d_low.level == 0)

    # Success rate adjustment
    policy2 = BehaviorPolicyEngine()
    policy2._last_surface_time = 0
    d_high = policy2.decide(confidence=0.7, user_activity="idle", success_rate=0.9)
    policy2._last_surface_time = 0
    d_low_rate = policy2.decide(confidence=0.7, user_activity="idle", success_rate=0.1)
    check("Success rate affects confidence", d_high.confidence >= d_low_rate.confidence,
          f"high={d_high.confidence:.2f} low={d_low_rate.confidence:.2f}")

    # ── 4. Feedback Engine ─────────────────────────────────────────
    section("4. Feedback + Self-Tuning Loop")

    fb = FeedbackEngine()

    # Record events
    eid1 = fb.record_shown("suggestion", "Resume auth", "insight_resume")
    fb.record_clicked(eid1)
    fb.record_executed(eid1)
    check("Record shown → clicked → executed",
          fb.get_stats()["type_stats"]["suggestion"]["total_executed"] == 1)

    eid2 = fb.record_shown("suggestion", "Focus mode")
    fb.record_ignored(eid2)
    check("Record ignored", fb.get_stats()["type_stats"]["suggestion"]["total_ignored"] == 1)

    # Acceptance rate
    rate = fb.get_acceptance_rate("suggestion")
    check("Acceptance rate calculated", 0 < rate < 1, f"rate={rate:.2f}")

    # Auto-tuning
    fb_tune = FeedbackEngine()
    for i in range(8):
        eid = fb_tune.record_shown("nudge", f"n{i}")
        fb_tune.record_ignored(eid)
    mod = fb_tune.get_priority_modifier("nudge")
    check("Auto-tune lowers priority for ignored nudges", mod < 1.0, f"modifier={mod:.2f}")

    fb_boost = FeedbackEngine()
    for i in range(8):
        eid = fb_boost.record_shown("anticipation", f"a{i}")
        fb_boost.record_clicked(eid)
    mod2 = fb_boost.get_priority_modifier("anticipation")
    check("Auto-tune boosts for accepted anticipations", mod2 > 1.0, f"modifier={mod2:.2f}")

    # Validation metrics
    metrics = fb.get_validation_metrics()
    check("Validation metrics present",
          all(k in metrics for k in ["prediction_accuracy", "suggestion_acceptance_rate",
                                      "nudge_usefulness", "fallback_usage"]),
          f"keys={list(metrics.keys())}")

    # ── 5. Enhanced Anticipation ───────────────────────────────────
    section("5. Enhanced Anticipation Engine (H++ patterns)")

    ae = AnticipationEngine()

    # Context drift
    drift_ctx = {
        "recent_files": [{"path": f"/proj/file{i}.py"} for i in range(6)],
    }
    drift_pred = ae.predict(drift_ctx, {}, [], {"window_switch_count": 12})
    check("Context drift detected", drift_pred is not None and drift_pred["prediction_kind"] == "context_drift",
          f'kind={drift_pred["prediction_kind"] if drift_pred else "None"}')

    # Latent task
    ae2 = AnticipationEngine()
    latent_ctx = {
        "recent_files": [{"path": "/proj/auth.py"}] * 8,
        "session_duration_minutes": 50,
    }
    latent_pred = ae2._predict_latent_task({"desktop_state": {}, **latent_ctx}, {})
    check("Latent task detected", latent_pred is not None and latent_pred["prediction_kind"] == "latent_task",
          f'kind={latent_pred["prediction_kind"] if latent_pred else "None"}')

    # Completed task not detected
    latent_pred2 = ae2._predict_latent_task({"desktop_state": {}, **latent_ctx},
                                             {"completed_tasks": ["/proj/auth.py"]})
    check("Completed task NOT detected", latent_pred2 is None)

    # ── 6. Integration Pipeline ────────────────────────────────────
    section("6. Full Integration Pipeline")

    # Simulate: first experience → anticipation → suggestion → policy → feedback
    fe_int = FirstExperienceEngine()
    result = fe_int.generate(
        {"workspace": "anion", "most_returned_file": "/proj/main.py"},
        {},
        {"last_session_summary": "Unfinished debugging in main.py"},
    )
    check("First experience generates insight", result.wow_factor > 0)

    ae_int = AnticipationEngine()
    prediction = ae_int.predict(
        {"active_file": "main.py"},
        {"recent_session": {"workspace": "anion", "unfinished_work": True, "files": ["main.py"]}},
        [],
        {"workspace": "anion"},
    )
    check("Anticipation produces prediction", prediction is not None)

    sv2_int = SuggestionEngineV2()
    sugg_int = sv2_int.generate({}, {}, anticipation=prediction)
    check("Suggestion v2 from anticipation", sugg_int is not None)

    pol_int = BehaviorPolicyEngine()
    pol_int._last_surface_time = 0
    decision = pol_int.decide(
        confidence=sugg_int.score if sugg_int else 0.5,
        content_type="suggestion",
        user_activity="idle",
    )
    check("Policy allows surfacing", decision.level >= 1)

    fb_int = FeedbackEngine()
    eid = fb_int.record_shown("suggestion", sugg_int.label if sugg_int else "test")
    fb_int.record_clicked(eid)
    fb_int.record_executed(eid)
    check("Feedback records full lifecycle",
          fb_int.get_stats()["type_stats"]["suggestion"]["total_executed"] == 1)

    # ── Summary ────────────────────────────────────────────────────
    section("SUMMARY")
    passed = sum(1 for _, s, _ in results if s == PASS)
    failed = sum(1 for _, s, _ in results if s == FAIL)
    total = len(results)
    print(f"\n  Total: {total}  |  Passed: {passed} {PASS}  |  Failed: {failed} {FAIL}")

    if failed > 0:
        print(f"\n  Failed checks:")
        for name, status, detail in results:
            if status == FAIL:
                print(f"    {FAIL} {name}: {detail}")

    print(f"\n  Phase H++ validation {'PASSED' if failed == 0 else 'FAILED'}")
    print()
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
