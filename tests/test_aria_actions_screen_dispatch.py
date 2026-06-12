"""Tests for screen_query and dispatch_skills action kinds (production-stack migration)."""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SYSTEM_DIR = ROOT / "system"
if str(SYSTEM_DIR) not in sys.path:
    sys.path.insert(0, str(SYSTEM_DIR))


# ── classification ──────────────────────────────────────────────────────


def test_screen_query_classifies_basic_phrasings():
    from assistant.aria_actions import AriaActionEngine

    e = AriaActionEngine()
    for phrase in [
        "what's on my screen",
        "what is on my screen?",
        "what is on the screen",
        "describe my screen",
        "describe the screen",
        "what am I looking at",
        "what am I seeing",
        "can you see my screen",
        "can you tell me what's on my screen",
    ]:
        a = e.classify_action(phrase, {})
        assert a.get("kind") == "screen_query", (
            f"expected screen_query for {phrase!r}, got {a.get('kind')!r}"
        )


def test_screen_query_extracts_followup_question():
    from assistant.aria_actions import AriaActionEngine

    e = AriaActionEngine()
    a = e.classify_action("look at my screen and tell me what app is open", {})
    assert a["kind"] == "screen_query"
    assert "tell me what app is open" in (a.get("parsed") or {}).get("question", "")


def test_screen_query_does_not_swallow_summarize_or_read_aloud():
    """The two existing screen actions should still win for their phrasings."""
    from assistant.aria_actions import AriaActionEngine

    e = AriaActionEngine()
    assert e.classify_action("summarize this page", {})["kind"] == "summarize"
    assert e.classify_action("read this aloud", {})["kind"] == "read_aloud"


def test_dispatch_classifies_explicit_parallelism():
    from assistant.aria_actions import AriaActionEngine

    e = AriaActionEngine()
    a = e.classify_action(
        "in parallel: research solar panels and draft an email about quarterly results",
        {},
    )
    assert a["kind"] == "dispatch_skills"
    tasks = (a.get("parsed") or {}).get("tasks") or []
    assert len(tasks) == 2
    assert any("solar" in t.lower() for t in tasks)
    assert any("email" in t.lower() for t in tasks)


def test_dispatch_handles_run_keyword_and_three_tasks():
    from assistant.aria_actions import AriaActionEngine

    e = AriaActionEngine()
    a = e.classify_action(
        "run these in parallel: research X and draft Y and publish Z",
        {},
    )
    assert a["kind"] == "dispatch_skills"
    tasks = (a.get("parsed") or {}).get("tasks") or []
    assert len(tasks) >= 2  # split is best-effort; at least two tasks must come through


def test_dispatch_with_only_one_task_falls_through():
    """A single task shouldn't trigger dispatch — should fall to other rules."""
    from assistant.aria_actions import AriaActionEngine

    e = AriaActionEngine()
    a = e.classify_action("in parallel research solar", {})
    # No "and"/comma → only one part → should NOT be dispatch_skills.
    assert a.get("kind") != "dispatch_skills"


# ── execution ──────────────────────────────────────────────────────────


def test_screen_query_exec_calls_anion_vision(monkeypatch):
    """_exec_screen_query should route the question through anion_vision."""
    from assistant.aria_actions import AriaActionEngine

    captured = {}

    fake_module = type(sys)("anion_ui_qt.anion_vision_fake")

    def fake_ask(prompt: str) -> str:
        captured["prompt"] = prompt
        return "I see VS Code with a Python file open."

    fake_module.ask_vision_api = fake_ask  # type: ignore[attr-defined]

    # Patch sys.modules so the lazy `from anion_ui_qt import anion_vision`
    # inside _exec_screen_query finds the fake module. We have to register
    # both the parent package alias and the submodule.
    import types
    pkg_stub = types.ModuleType("anion_ui_qt")
    pkg_stub.anion_vision = fake_module  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "anion_ui_qt", pkg_stub)
    monkeypatch.setitem(sys.modules, "anion_ui_qt.anion_vision", fake_module)

    e = AriaActionEngine()
    res = e.execute_low_risk({
        "kind": "screen_query",
        "action_type": "screen",
        "risk": "low",
        "requires_approval": False,
        "input": "describe my screen",
        "context": {},
        "parsed": {"question": "What's on my screen?"},
    })

    assert res["ok"] is True
    assert "VS Code" in res["message"]
    assert captured.get("prompt") == "What's on my screen?"


def test_screen_query_handles_vision_error(monkeypatch):
    import types

    from assistant.aria_actions import AriaActionEngine

    fake_module = type(sys)("anion_ui_qt.anion_vision_fake")

    def fake_ask(prompt: str) -> str:
        return "[Vision API Error] HTTP 500: server down"

    fake_module.ask_vision_api = fake_ask  # type: ignore[attr-defined]
    pkg_stub = types.ModuleType("anion_ui_qt")
    pkg_stub.anion_vision = fake_module  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "anion_ui_qt", pkg_stub)
    monkeypatch.setitem(sys.modules, "anion_ui_qt.anion_vision", fake_module)

    e = AriaActionEngine()
    res = e.execute_low_risk({
        "kind": "screen_query",
        "action_type": "screen",
        "risk": "low",
        "requires_approval": False,
        "input": "describe my screen",
        "context": {},
        "parsed": {"question": "describe"},
    })
    assert res["ok"] is False
    assert "Vision API Error" in res["message"] or "HTTP" in res["message"]


def test_dispatch_with_no_matching_skills():
    """When no installed skill names overlap with the briefs, dispatch reports unmatched."""
    from assistant import aria_actions

    e = aria_actions.AriaActionEngine()
    # Force the skill list to be empty.
    with patch.object(aria_actions, "_list_skill_names", return_value=[]):
        res = e.execute_low_risk({
            "kind": "dispatch_skills",
            "action_type": "skill",
            "risk": "low",
            "requires_approval": False,
            "input": "in parallel: do A and do B",
            "context": {},
            "parsed": {"tasks": ["do A", "do B"]},
        })
    assert res["ok"] is False
    assert "unmatched" in res["message"].lower() or "matched" in res["message"].lower()


def test_dispatch_with_too_few_tasks_returns_ok_false():
    from assistant.aria_actions import AriaActionEngine

    e = AriaActionEngine()
    res = e.execute_low_risk({
        "kind": "dispatch_skills",
        "action_type": "skill",
        "risk": "low",
        "requires_approval": False,
        "input": "in parallel: just one thing",
        "context": {},
        "parsed": {"tasks": ["just one thing"]},
    })
    assert res["ok"] is False
    assert "two or more" in res["message"].lower()


def test_dispatch_runs_matched_skill(monkeypatch):
    """When a brief contains a known skill name, dispatch invokes _exec_run_skill."""
    from assistant import aria_actions

    e = aria_actions.AriaActionEngine()

    # Make _list_skill_names return a known skill, and _load_skill return content.
    monkeypatch.setattr(aria_actions, "_list_skill_names", lambda: ["research"])
    monkeypatch.setattr(
        aria_actions,
        "_load_skill",
        lambda name: "# Research skill\nGather sources, summarize, cite." if name == "research" else None,
    )

    res = e.execute_low_risk({
        "kind": "dispatch_skills",
        "action_type": "skill",
        "risk": "low",
        "requires_approval": False,
        "input": "in parallel: do research on quantum and compose a poem",
        "context": {},
        "parsed": {"tasks": ["do research on quantum", "compose a poem"]},
    })
    # Even though only one task matched, the call shouldn't crash.
    assert res.get("metadata", {}).get("ok_count", 0) >= 1
    results = res.get("metadata", {}).get("results", [])
    assert any(r.get("matched") == "research" for r in results)


# ── meta registration ─────────────────────────────────────────────────


def test_new_kinds_registered_in_ai_fallback():
    from assistant.aria_actions import (
        _LLM_FALLBACK_HINTS,
        _LLM_FALLBACK_KINDS,
        _LLM_FALLBACK_META,
    )

    assert "screen_query" in _LLM_FALLBACK_KINDS
    assert "dispatch_skills" in _LLM_FALLBACK_KINDS
    assert "screen_query" in _LLM_FALLBACK_META
    assert "dispatch_skills" in _LLM_FALLBACK_META
    assert _LLM_FALLBACK_META["screen_query"]["risk"] == "low"
    assert _LLM_FALLBACK_META["dispatch_skills"]["action_type"] == "skill"
    assert "screen" in _LLM_FALLBACK_HINTS["screen_query"].lower()
    assert "parallel" in _LLM_FALLBACK_HINTS["dispatch_skills"].lower()
