"""Tests for the anion_triage ai_policy migration.

Pins the migration's contract for ``TriageEngine.prioritize_suggestions``:

  * Empty list → None.
  * Single suggestion → returned as-is, source="rule".
  * Clear winner → rule:dominant, no model call.
  * Close call → ai_policy.decide() invoked, source="policy:llm".
  * Hallucinating model → rule pick, source="policy:fallback".
  * Raising model → rule pick, source="policy:fallback".
  * No model → rule pick, source="policy:fallback".
  * AMBIGUITY=0 → never consults model.
  * Mixed-priority list of varied types preserved through selection.
"""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SYSTEM = REPO_ROOT / "system"
sys.path.insert(0, str(SYSTEM))

# anion_triage imports gi/pydbus on import. We don't actually use the
# DBus surface here, but the module-level imports must work.
gi = pytest.importorskip("gi")
pydbus = pytest.importorskip("pydbus")

import ai_policy  # noqa: E402
import anion_triage as tr  # noqa: E402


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
    monkeypatch.setattr(tr, "TRIAGE_AMBIGUITY", 0.10)
    yield
    ai_policy.clear_cache()
    ai_policy.set_model_provider(None)


def sugg(stype: str, priority: float, msg: str = "") -> dict:
    return {
        "type": stype,
        "priority": priority,
        "message": msg or f"{stype} suggestion",
        "data": {},
    }


def make_engine() -> tr.TriageEngine:
    """Build a TriageEngine without DBus side effects."""
    logger = MagicMock()
    eng = tr.TriageEngine.__new__(tr.TriageEngine)
    eng.logger = logger
    eng.config = {}
    return eng


# ── Empty / single ────────────────────────────────────────────────────


def test_empty_returns_none():
    eng = make_engine()
    assert eng.prioritize_suggestions([], {}) is None


def test_single_suggestion_returns_as_rule():
    eng = make_engine()
    only = sugg("duplicate_cleanup", 0.85)
    result = eng.prioritize_suggestions([only], {})
    assert result["type"] == "duplicate_cleanup"
    assert result["decision_source"] == "rule"


# ── Clear winner ──────────────────────────────────────────────────────


def test_clear_winner_rule_dominant():
    """Top dominates by > AMBIGUITY → rule path, model not consulted."""
    model = FakeModel("organize_files")
    ai_policy.set_model_provider(lambda: model)

    eng = make_engine()
    a = sugg("duplicate_cleanup", 0.95)
    b = sugg("organize_files", 0.55)  # delta 0.40 > AMBIGUITY

    result = eng.prioritize_suggestions([a, b], {})
    assert result["type"] == "duplicate_cleanup"
    assert result["decision_source"] == "rule:dominant"
    assert model.calls == []


# ── AI tie-break ──────────────────────────────────────────────────────


def test_close_call_invokes_policy_llm():
    a = sugg("duplicate_cleanup", 0.85, "Free 800 MB by removing exact duplicates")
    b = sugg("old_file_cleanup", 0.83, "200 temp files (~120 MB)")

    model = FakeModel("old_file_cleanup")
    ai_policy.set_model_provider(lambda: model)

    eng = make_engine()
    result = eng.prioritize_suggestions([a, b], {"workspace": "anion"})

    assert result["type"] == "old_file_cleanup"
    assert result["decision_source"].startswith("policy:")
    assert "llm" in result["decision_source"] or "cache" in result["decision_source"]
    assert len(model.calls) == 1


def test_hallucinating_model_falls_back():
    a = sugg("duplicate_cleanup", 0.85)
    b = sugg("old_file_cleanup", 0.83)

    ai_policy.set_model_provider(lambda: FakeModel("not_a_real_type"))

    eng = make_engine()
    result = eng.prioritize_suggestions([a, b], {})

    assert result["type"] == "duplicate_cleanup"  # rule pick
    assert result["decision_source"] == "policy:fallback"


def test_raising_model_falls_back():
    a = sugg("duplicate_cleanup", 0.85)
    b = sugg("old_file_cleanup", 0.83)

    ai_policy.set_model_provider(lambda: RaisingModel())

    eng = make_engine()
    result = eng.prioritize_suggestions([a, b], {})

    assert result["type"] == "duplicate_cleanup"
    assert result["decision_source"] == "policy:fallback"


def test_no_model_falls_back():
    a = sugg("duplicate_cleanup", 0.85)
    b = sugg("old_file_cleanup", 0.83)

    ai_policy.set_model_provider(lambda: None)

    eng = make_engine()
    result = eng.prioritize_suggestions([a, b], {})

    assert result["type"] == "duplicate_cleanup"
    assert result["decision_source"] == "policy:fallback"


# ── Disable knob ──────────────────────────────────────────────────────


def test_ambiguity_zero_never_consults_model(monkeypatch):
    monkeypatch.setattr(tr, "TRIAGE_AMBIGUITY", 0.0)
    model = FakeModel("old_file_cleanup")
    ai_policy.set_model_provider(lambda: model)

    a = sugg("duplicate_cleanup", 0.85)
    b = sugg("old_file_cleanup", 0.84)  # would be contested at AMBIGUITY=0.10

    eng = make_engine()
    result = eng.prioritize_suggestions([a, b], {})

    assert result["type"] == "duplicate_cleanup"
    assert result["decision_source"] == "rule:dominant"
    assert model.calls == []


# ── Multiple types preserved ──────────────────────────────────────────


def test_three_contested_picks_one():
    """Three suggestions all within AMBIGUITY → AI picks one."""
    a = sugg("duplicate_cleanup", 0.86)
    b = sugg("old_file_cleanup", 0.85)
    c = sugg("organize_files", 0.84)

    ai_policy.set_model_provider(lambda: FakeModel("organize_files"))

    eng = make_engine()
    result = eng.prioritize_suggestions([a, b, c], {})

    assert result["type"] == "organize_files"
    assert "policy:" in result["decision_source"]


def test_same_type_multiple_instances_disambiguated():
    """Two old_file_cleanup entries (e.g. old vs temp) both contested.
    Implementation must not collide them as one option.
    """
    a = sugg("old_file_cleanup", 0.86, "old files (200 MB)")
    b = sugg("old_file_cleanup", 0.85, "temp files (50 MB)")

    ai_policy.set_model_provider(lambda: FakeModel("old_file_cleanup"))

    eng = make_engine()
    result = eng.prioritize_suggestions([a, b], {})

    # Either of the two valid candidates is acceptable; the must-not is
    # an exception or a None.
    assert result is not None
    assert result["type"] == "old_file_cleanup"
    assert result["decision_source"].startswith("policy:") or result["decision_source"] == "rule:dominant"
