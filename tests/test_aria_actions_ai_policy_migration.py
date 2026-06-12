"""Tests for the assistant.aria_actions ai_policy migration.

Pins the migration's contract:

  * Existing regex paths still produce the same classification — AI
    layer is purely a fallback.
  * No regex match + AI picks a real kind → classify_action returns
    that kind with risk='medium', requires_approval=True, source
    tagged 'policy:llm' (or :cache).
  * No regex match + AI picks 'general_nl' → falls through to
    _unclassified() (chat).
  * No regex match + AI raises / hallucinates → falls through to
    _unclassified().
  * No regex match + AI disabled (LLM_FALLBACK_ENABLED=False) →
    falls through to _unclassified().
  * No regex match + no model installed → policy returns 'general_nl'
    via fallback callable, falls through to _unclassified().
"""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SYSTEM = REPO_ROOT / "system"
ASSISTANT = SYSTEM / "assistant"
sys.path.insert(0, str(SYSTEM))
sys.path.insert(0, str(ASSISTANT))

import ai_policy  # noqa: E402
from assistant import aria_actions as aa  # noqa: E402


class FakeModel:
    def __init__(self, answer: str):
        self.answer = answer
        self.calls: list[str] = []

    def complete(self, prompt: str, **_kw) -> str:
        self.calls.append(prompt)
        return self.answer


class RaisingModel:
    def complete(self, prompt: str, **_kw) -> str:
        raise RuntimeError("boom")


@pytest.fixture(autouse=True)
def reset_state(monkeypatch):
    ai_policy.clear_cache()
    ai_policy.set_model_provider(None)
    monkeypatch.setattr(aa, "LLM_FALLBACK_ENABLED", True)
    yield
    ai_policy.clear_cache()
    ai_policy.set_model_provider(None)


def make_engine() -> aa.AriaActionEngine:
    """Construct an engine with all sub-engines mocked out so we don't
    need real DBs / network. Only classify_action is exercised here."""
    eng = aa.AriaActionEngine.__new__(aa.AriaActionEngine)
    eng._reminders = MagicMock()
    eng._timers = MagicMock()
    eng._todos = MagicMock()
    eng._weather = MagicMock()
    eng._browser = MagicMock()
    eng._app_open = MagicMock(return_value=0)
    return eng


# ── Regex paths still work (no AI consulted) ──────────────────────────


def test_explicit_reminder_uses_rule_path_no_model_call():
    model = FakeModel("anything")
    ai_policy.set_model_provider(lambda: model)

    eng = make_engine()
    result = eng.classify_action("remind me to call mom at 5pm", {})

    assert result["kind"] == "reminder"
    # Regex hit; no AI consulted.
    assert "source" not in result or not result.get("source", "").startswith("policy:")
    assert model.calls == []


def test_explicit_weather_uses_rule_path():
    model = FakeModel("anything")
    ai_policy.set_model_provider(lambda: model)

    eng = make_engine()
    result = eng.classify_action("what's the weather like?", {})

    assert result["kind"] == "weather"
    assert model.calls == []


def test_explicit_delete_high_risk_no_ai():
    """Destructive intents stay regex-only — AI must NEVER reinterpret
    a delete keyword as something else."""
    model = FakeModel("todo")  # would catastrophically be wrong
    ai_policy.set_model_provider(lambda: model)

    eng = make_engine()
    result = eng.classify_action("delete the entire project folder", {})

    assert result["kind"] == "delete"
    assert result["risk"] == "high"
    assert result["requires_approval"] is True
    assert model.calls == [], "delete must never invoke the model"


# ── AI fallback paths ─────────────────────────────────────────────────


def test_ai_picks_reminder_for_natural_phrasing():
    """'ping me in an hour' doesn't match the regex but the LLM should
    classify it as a reminder."""
    model = FakeModel("reminder")
    ai_policy.set_model_provider(lambda: model)

    eng = make_engine()
    result = eng.classify_action("ping me in an hour", {})

    assert result["kind"] == "reminder"
    assert result["risk"] == "medium"
    assert result["requires_approval"] is True
    assert result.get("source", "").startswith("policy:")
    assert len(model.calls) == 1


def test_ai_picks_general_nl_falls_through_to_chat():
    """When AI says 'general_nl', behave exactly like the legacy path."""
    model = FakeModel("general_nl")
    ai_policy.set_model_provider(lambda: model)

    eng = make_engine()
    result = eng.classify_action("how are you today?", {})

    assert result["kind"] == "chat"
    assert "source" not in result or not result.get("source", "").startswith("policy:")


def test_ai_hallucination_falls_through_to_chat():
    """Model returns label not in our allowed set → fall through to chat.
    ai_policy itself catches hallucinations and routes through fallback,
    which returns 'general_nl' → _unclassified()."""
    model = FakeModel("not_a_real_kind")
    ai_policy.set_model_provider(lambda: model)

    eng = make_engine()
    result = eng.classify_action("xyzzy banana plumb", {})

    assert result["kind"] == "chat"


def test_ai_raise_falls_through_to_chat():
    ai_policy.set_model_provider(lambda: RaisingModel())

    eng = make_engine()
    result = eng.classify_action("xyzzy banana plumb", {})

    assert result["kind"] == "chat"


def test_no_model_installed_falls_through_to_chat():
    """Provider returns None → _classify_via_policy → ai_policy fallback
    callable → 'general_nl' → _unclassified() chat."""
    ai_policy.set_model_provider(lambda: None)

    eng = make_engine()
    result = eng.classify_action("xyzzy banana plumb", {})

    assert result["kind"] == "chat"


def test_disable_flag_skips_ai_completely(monkeypatch):
    monkeypatch.setattr(aa, "LLM_FALLBACK_ENABLED", False)
    model = FakeModel("reminder")
    ai_policy.set_model_provider(lambda: model)

    eng = make_engine()
    result = eng.classify_action("ping me in an hour", {})

    # No regex match + AI disabled → chat.
    assert result["kind"] == "chat"
    assert model.calls == []


def test_empty_input_unclassified_no_model_call():
    model = FakeModel("reminder")
    ai_policy.set_model_provider(lambda: model)

    eng = make_engine()
    result = eng.classify_action("", {})

    assert result["kind"] == "chat"
    assert model.calls == []


# ── Source tagging audit ──────────────────────────────────────────────


def test_ai_picked_action_carries_source_tag():
    ai_policy.set_model_provider(lambda: FakeModel("timer"))

    eng = make_engine()
    result = eng.classify_action("countdown until lunch", {})

    assert result["kind"] == "timer"
    assert result.get("source", "").startswith("policy:")
    assert "policy_reason" in result
