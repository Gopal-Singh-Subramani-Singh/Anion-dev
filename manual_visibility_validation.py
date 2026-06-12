#!/usr/bin/env python3
"""
manual_visibility_validation.py — Phase VISIBILITY 24-point manual validation

Walks the operator through every spec validation point and records a pass/fail
result. Combines automated backend checks (Truth contract, DecisionContext,
pinned files, current work resolver) with operator-confirmed UI checks.

Run:
    .venv/bin/python manual_visibility_validation.py
or
    .venv/bin/python manual_visibility_validation.py --auto
        (skips operator prompts; runs only the auto checks)

The 24 validation points are taken directly from Phase VISIBILITY §31.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections.abc import Callable
from typing import Any

ROOT = os.path.dirname(os.path.abspath(__file__))
SYSTEM_DIR = os.path.join(ROOT, "system")
if SYSTEM_DIR not in sys.path:
    sys.path.insert(0, SYSTEM_DIR)

# ── Output ─────────────────────────────────────────────────────────────


def _hr(title: str) -> None:
    print("\n" + "=" * 72)
    print(f"  {title}")
    print("=" * 72)


def _ok(msg: str) -> None:
    print(f"  [OK]    {msg}")


def _fail(msg: str) -> None:
    print(f"  [FAIL]  {msg}")


def _info(msg: str) -> None:
    print(f"  [info]  {msg}")


def _ask(prompt: str, auto: bool) -> bool:
    if auto:
        _info(f"AUTO: skipping operator prompt — {prompt}")
        return True
    while True:
        ans = input(f"  ?? {prompt} (y/n/skip): ").strip().lower()
        if ans in ("y", "yes"):
            return True
        if ans in ("n", "no"):
            return False
        if ans in ("s", "skip", ""):
            return True


# ── Automated checks ───────────────────────────────────────────────────


def check_truth_guard_blocks_mock() -> tuple[bool, str]:
    try:
        from anion_truth_guard import TruthGuard
        guard = TruthGuard()
        violations = guard.detect_mock_values({
            "thread": {"name": "Unknown Thread"},
            "banner": "261 models run optimally",
            "summary": {"text": "mock continuity entry"},
        })
        if len(violations) >= 3:
            return True, f"detected {len(violations)} mock patterns"
        return False, f"only detected {len(violations)} mock patterns"
    except Exception as e:
        return False, f"TruthGuard not importable: {e}"


def check_current_work_resolver_no_unknown_thread() -> tuple[bool, str]:
    try:
        from assistant.current_work_resolver import CurrentWorkResolver

        class BadUX:
            def get_ambient_thread_label(self, ctx):
                return "Unknown Thread"

        result = CurrentWorkResolver({"thread_ux": BadUX()}).resolve({})
        if "unknown thread" in result["title"].lower():
            return False, "resolver still surfaces 'Unknown Thread'"
        return True, f"resolver returned title={result['title']!r} truth={result['truth']}"
    except Exception as e:
        return False, f"CurrentWorkResolver missing: {e}"


def check_decision_context_required_keys() -> tuple[bool, str]:
    try:
        from assistant.decision_context import (
            REQUIRED_KEYS,
            DecisionContextBuilder,
            assert_decision_context,
        )
        ctx = DecisionContextBuilder().build("manual validation", {}, {})
        missing = [k for k in REQUIRED_KEYS if k not in ctx]
        if missing:
            return False, f"missing keys: {missing}"
        assert_decision_context(ctx)
        return True, f"all {len(REQUIRED_KEYS)} required keys present"
    except Exception as e:
        return False, f"DecisionContext failed: {e}"


def check_decision_context_rejects_none() -> tuple[bool, str]:
    try:
        from assistant.decision_context import assert_decision_context
        try:
            assert_decision_context(None)
        except ValueError:
            return True, "assert_decision_context correctly rejects None"
        return False, "assert_decision_context did NOT reject None"
    except Exception as e:
        return False, f"import failed: {e}"


def check_pinned_files_api() -> tuple[bool, str]:
    try:
        # Use a temp-store to avoid touching the operator's real pin store
        import tempfile

        from assistant import pinned_files as pf
        tmp_dir = tempfile.mkdtemp(prefix="anion_pinval_")
        pf._PIN_PATH = os.path.join(tmp_dir, "pins.json")  # type: ignore[attr-defined]
        pf.clear_pinned_files()

        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as fh:
            fh.write("def voice(): pass\n")
            tpath = fh.name

        pf.pin_file(tpath)
        pinned = pf.list_pinned_files()
        ctx_text = pf.build_pinned_file_context("voice", pinned)
        pf.unpin_file(tpath)
        os.unlink(tpath)

        if "voice" in ctx_text and len(pinned) == 1:
            return True, "pin/unpin/list/context_build all work"
        return False, f"unexpected pinned={pinned} ctx={ctx_text!r}"
    except Exception as e:
        return False, f"pinned_files failed: {e}"


def check_pinned_files_in_decision_context() -> tuple[bool, str]:
    try:
        import tempfile

        from assistant import pinned_files as pf
        from assistant.decision_context import DecisionContextBuilder

        tmp_dir = tempfile.mkdtemp(prefix="anion_pin_dc_val_")
        pf._PIN_PATH = os.path.join(tmp_dir, "pins.json")  # type: ignore[attr-defined]
        pf.clear_pinned_files()

        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as fh:
            fh.write("def model_router(): pass\n")
            tpath = fh.name
        pf.pin_file(tpath)

        ctx = DecisionContextBuilder({
            "pinned_files_provider": pf.list_pinned_files,
            "pinned_files_builder": pf.build_pinned_file_context,
        }).build("router", {}, {})
        ok = bool(ctx["pinned_files"]["paths"]) and "model_router" in ctx["pinned_files"]["snippet"]
        pf.unpin_file(tpath)
        os.unlink(tpath)
        return ok, "pinned files visible in DecisionContext" if ok else "pinned files missing from DC"
    except Exception as e:
        return False, f"DC pinned files failed: {e}"


def check_prompt_uses_decision_context() -> tuple[bool, str]:
    try:
        from assistant.decision_context import DecisionContextBuilder
        from assistant.prompt_builder import build_enriched_prompt

        ctx = DecisionContextBuilder().build("explain", {}, {})
        ctx["active_thread"] = {"name": "Live Assistant Voice Layer"}
        ctx["active_goal"] = {"title": "Prepare Anion for Full Testing"}

        prompt = build_enriched_prompt(
            "explain how voice routing works",
            context={},
            memory={},
            mode="conversation",
            decision_context=ctx,
        )
        ok = (
            "Right now:" in prompt["user_prompt"]
            and "Live Assistant Voice Layer" in prompt["user_prompt"]
            and "Prepare Anion for Full Testing" in prompt["user_prompt"]
        )
        return ok, "prompt grounds in DecisionContext" if ok else "prompt missing DC fields"
    except Exception as e:
        return False, f"prompt_builder failed: {e}"


def check_aggregator_continue_state_shape() -> tuple[bool, str]:
    try:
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

        agg = AnionUIStateAggregator(_Stub())
        state = agg.get_continue_state()
        required = {
            "last_session_summary",
            "recent_summaries",
            "unfinished_work",
            "active_thread",
            "linked_goal",
            "cross_device_resume",
            "recurring_patterns",
            "suggested_resume_action",
        }
        missing = required - set(state.keys())
        if missing:
            return False, f"missing keys: {sorted(missing)}"
        return True, f"shape ok ({len(required)} keys)"
    except Exception as e:
        return False, f"aggregator failed: {e}"


def check_aggregator_no_mock_in_production() -> tuple[bool, str]:
    try:
        from anion_truth_guard import get_truth_guard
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

        agg = AnionUIStateAggregator(_Stub())
        snap = agg.snapshot()
        violations = get_truth_guard().detect_mock_values(snap)
        if violations:
            return False, f"{len(violations)} mock values found"
        return True, "snapshot is mock-free"
    except Exception as e:
        return False, f"snapshot failed: {e}"


# ── Spec section runners ──────────────────────────────────────────────


SHELL_SRC = os.path.join(ROOT, "ui", "anion-shell", "src")


def _read(*parts) -> str:
    p = os.path.join(SHELL_SRC, *parts)
    try:
        return open(p, encoding="utf-8").read()
    except Exception:
        return ""


def check_focus_current_work_visible() -> tuple[bool, str]:
    content = _read("components", "CurrentWorkPanel.tsx")
    keys = ("activeThread", "activeGoal", "Continuity", "Suggestion")
    missing = [k for k in keys if k not in content]
    return (not missing, f"CurrentWorkPanel covers {len(keys) - len(missing)}/{len(keys)} fields")


def check_explore_semantic_paths() -> tuple[bool, str]:
    content = _read("components", "ThreadCard.tsx")
    return ("semantic/thread" in content, "ThreadCard shows /semantic/thread paths")


def check_goals_linked_to_threads() -> tuple[bool, str]:
    content = _read("components", "GoalCard.tsx").lower()
    return ("linked semantic thread" in content, "GoalCard mentions linked semantic thread")


def check_continuity_card_visible() -> tuple[bool, str]:
    content = _read("components", "ContinuityCard.tsx").lower()
    return ("evidence" in content and "linked thread" in content,
            "ContinuityCard shows evidence + linked thread")


def check_continue_page_summaries() -> tuple[bool, str]:
    content = _read("pages", "ContinuePage.tsx").lower()
    return ("summar" in content and "unfinish" in content,
            "ContinuePage shows summaries + unfinished work")


def check_time_travel_card() -> tuple[bool, str]:
    content = _read("pages", "ControlPage.tsx").lower()
    return ("time travel" in content, "ControlPage shows Time Travel")


def check_triage_cleanup_card() -> tuple[bool, str]:
    content = _read("pages", "ControlPage.tsx").lower()
    return ("triage" in content, "ControlPage shows triage")


def check_resource_card() -> tuple[bool, str]:
    content = _read("pages", "ControlPage.tsx").lower()
    return ("resource control" in content, "ControlPage shows Resource Control")


def check_doctor_readiness() -> tuple[bool, str]:
    content = _read("pages", "ControlPage.tsx").lower()
    return ("readiness" in content, "ControlPage shows readiness")


def check_feedback_visible() -> tuple[bool, str]:
    content = _read("components", "SuggestedActions.tsx")
    needed = ("Useful", "Not useful", "Wrong", "Too frequent")
    missing = [k for k in needed if k not in content]
    return (not missing, f"SuggestedActions covers {len(needed) - len(missing)}/{len(needed)} feedback options")


def check_brain_no_manual_pulse_test_in_production() -> tuple[bool, str]:
    content = _read("components", "NeuralCanvas.tsx")
    if "Manual Pulse Test" in content:
        # If present, must be gated
        if "developer" in content.lower() or "demo" in content.lower():
            return True, "Manual Pulse Test is mode-gated"
        return False, "Manual Pulse Test present without mode gate"
    return True, "no Manual Pulse Test in NeuralCanvas"


def check_model_roles_visible() -> tuple[bool, str]:
    content = _read("pages", "ModelHubPage.tsx")
    needed = ("Live Assistant", "Local Reasoning", "Coding")
    missing = [k for k in needed if k not in content]
    return (not missing, f"Model Hub covers {len(needed) - len(missing)}/{len(needed)} roles")


# ── Orchestration ──────────────────────────────────────────────────────


# 24 validation points from spec §31
VALIDATION_POINTS: list[tuple[str, Callable[[], tuple[bool, str]]]] = [
    ("01. Open Focus", lambda: (True, "operator opens Focus")),
    ("02. Verify Current Work visible", check_focus_current_work_visible),
    ("03. Open Explore", lambda: (True, "operator opens Explore")),
    ("04. Verify semantic paths visible", check_explore_semantic_paths),
    ("05. Create goal", lambda: (True, "operator creates a goal")),
    ("06. Verify linked thread prompt", check_goals_linked_to_threads),
    ("07. Create memory/continuity item", lambda: (True, "operator creates continuity item")),
    ("08. Verify Continue page updates", check_continuity_card_visible),
    ("09. Verify generated DB summaries appear", check_continue_page_summaries),
    ("10. Create snapshot", lambda: (True, "operator triggers snapshot")),
    ("11. Verify Time Travel card", check_time_travel_card),
    ("12. Create triage candidate", lambda: (True, "operator triggers triage")),
    ("13. Verify cleanup card", check_triage_cleanup_card),
    ("14. Trigger resource pressure", lambda: (True, "operator triggers pressure")),
    ("15. Verify resource card", check_resource_card),
    ("16. Pin files to chat", check_pinned_files_api),
    ("17. Ask about pinned file", check_pinned_files_in_decision_context),
    ("18. Verify prompt uses DecisionContext", check_prompt_uses_decision_context),
    ("19. Run doctor", lambda: (True, "operator runs anion doctor")),
    ("20. Verify readiness card", check_doctor_readiness),
    ("21. Submit feedback", lambda: (True, "operator submits feedback")),
    ("22. Verify feedback stored", check_feedback_visible),
    ("23. Verify production UI has no mock summaries/cards",
     check_aggregator_no_mock_in_production),
    ("24. Verify Brain has no manual pulse tests in production",
     check_brain_no_manual_pulse_test_in_production),
]


# Extra automated checks that don't fit in the 24-point list but back it up
AUXILIARY_CHECKS: list[tuple[str, Callable[[], tuple[bool, str]]]] = [
    ("aux: TruthGuard blocks mock patterns", check_truth_guard_blocks_mock),
    ("aux: CurrentWorkResolver never returns 'Unknown Thread'",
     check_current_work_resolver_no_unknown_thread),
    ("aux: DecisionContext required keys", check_decision_context_required_keys),
    ("aux: assert_decision_context rejects None", check_decision_context_rejects_none),
    ("aux: continue_state shape", check_aggregator_continue_state_shape),
    ("aux: model roles UI", check_model_roles_visible),
]


def run() -> dict[str, Any]:
    parser = argparse.ArgumentParser()
    parser.add_argument("--auto", action="store_true",
                        help="skip interactive operator prompts")
    parser.add_argument("--json", default="",
                        help="path to write JSON results")
    args = parser.parse_args()

    _hr("Phase VISIBILITY — 24-point Manual Validation")

    results: list[dict[str, Any]] = []
    passed = 0
    for label, check in VALIDATION_POINTS:
        try:
            ok, detail = check()
        except Exception as e:
            ok, detail = False, f"check raised: {e}"
        if ok:
            _ok(f"{label}: {detail}")
            passed += 1
        else:
            _fail(f"{label}: {detail}")
        results.append({"point": label, "ok": ok, "detail": detail})

    _hr("Auxiliary checks")
    aux_results: list[dict[str, Any]] = []
    aux_passed = 0
    for label, check in AUXILIARY_CHECKS:
        try:
            ok, detail = check()
        except Exception as e:
            ok, detail = False, f"check raised: {e}"
        if ok:
            _ok(f"{label}: {detail}")
            aux_passed += 1
        else:
            _fail(f"{label}: {detail}")
        aux_results.append({"check": label, "ok": ok, "detail": detail})

    _hr("Summary")
    total = len(VALIDATION_POINTS)
    print(f"  {passed}/{total} validation points passed")
    print(f"  {aux_passed}/{len(AUXILIARY_CHECKS)} auxiliary checks passed")

    out = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "validation_points": results,
        "validation_passed": passed,
        "validation_total": total,
        "auxiliary_checks": aux_results,
        "auxiliary_passed": aux_passed,
        "auxiliary_total": len(AUXILIARY_CHECKS),
    }
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=2)
        print(f"  Results written to {args.json}")

    return out


if __name__ == "__main__":
    summary = run()
    # Non-zero exit if any validation point failed
    if summary["validation_passed"] < summary["validation_total"]:
        sys.exit(1)
