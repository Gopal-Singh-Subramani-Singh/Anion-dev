"""Tests for the anion_resource_control ai_policy migration.

Pins the migration's contract:

  * Empty candidates → None.
  * Single candidate → returned as-is, source="rule", no model call.
  * Clear winner (delta > POLICY_AMBIGUITY) → rule path, source="rule:dominant",
    no model call.
  * Close call (delta <= POLICY_AMBIGUITY, two+ contested) →
    ai_policy.decide() invoked; the candidate the model picks is
    returned with source="policy:llm" (or "policy:cache").
  * Hallucinating model → falls back to rule pick, source="policy:fallback".
  * No model installed → rule pick, source="policy:fallback".
  * Policy raise → rule pick, source="policy:fallback".
  * POLICY_AMBIGUITY=0 → AI tier never invoked.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SYSTEM = REPO_ROOT / "system"
sys.path.insert(0, str(SYSTEM))

import ai_policy  # noqa: E402
import anion_resource_control as rc  # noqa: E402

# ── Test fakes ────────────────────────────────────────────────────────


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


class _StubLogger:
    def log(self, **_kw):
        pass


class _StubMonitor:
    def detect_pressure(self):
        return None


@pytest.fixture(autouse=True)
def reset_state(monkeypatch):
    ai_policy.clear_cache()
    ai_policy.set_model_provider(None)
    monkeypatch.setattr(rc, "POLICY_AMBIGUITY", 0.10)
    yield
    ai_policy.clear_cache()
    ai_policy.set_model_provider(None)


def policy(policy_type: str, priority: float, severity: str = "critical") -> dict:
    return {
        "policy_type": policy_type,
        "priority": priority,
        "title": f"{policy_type} policy",
        "description": f"description for {policy_type}",
        "actions": [],
        "duration": "30m",
        "reversible": True,
        "severity": severity,
        "top_processes": [],
    }


def make_engine() -> rc.ResourcePolicyEngine:
    return rc.ResourcePolicyEngine(_StubLogger(), _StubMonitor())


# ── Empty / single ────────────────────────────────────────────────────


def test_empty_candidates_returns_none():
    eng = make_engine()
    assert eng._pick_policy([], {}) is None


def test_single_candidate_no_model_call():
    """One candidate → returned as-is, source='rule', model never consulted."""
    model = FakeModel("anything")
    ai_policy.set_model_provider(lambda: model)

    eng = make_engine()
    only = policy("build_priority", 0.95)
    result = eng._pick_policy([only], {})

    assert result["policy_type"] == "build_priority"
    assert result["decision_source"] == "rule"
    assert model.calls == [], "single-candidate path must not invoke model"


# ── Rule:dominant (clear winner) ──────────────────────────────────────


def test_clear_winner_marks_rule_dominant_no_model_call():
    """Delta > AMBIGUITY → rule:dominant, model never consulted."""
    model = FakeModel("focus_compute")
    ai_policy.set_model_provider(lambda: model)

    a = policy("build_priority", 0.95)
    b = policy("focus_compute", 0.50)  # delta 0.45 > AMBIGUITY (0.10)

    eng = make_engine()
    result = eng._pick_policy([a, b], {"active_app": "gcc"})

    assert result["policy_type"] == "build_priority"
    assert result["decision_source"] == "rule:dominant"
    assert model.calls == [], "clear winner must not invoke model"


# ── AI tie-break ──────────────────────────────────────────────────────


def test_close_call_invokes_policy_llm_path():
    """Delta <= AMBIGUITY → AI consulted, picks the model's choice."""
    a = policy("build_priority", 0.95)
    b = policy("focus_compute", 0.93)  # delta 0.02 <= AMBIGUITY

    model = FakeModel("focus_compute")
    ai_policy.set_model_provider(lambda: model)

    eng = make_engine()
    result = eng._pick_policy([a, b], {"active_app": "firefox"})

    assert result["policy_type"] == "focus_compute"
    assert result["decision_source"].startswith("policy:")
    assert "llm" in result["decision_source"] or "cache" in result["decision_source"]
    assert len(model.calls) == 1


def test_hallucinating_model_falls_back():
    """Model returns label not in contested → rule pick wins."""
    a = policy("build_priority", 0.95)
    b = policy("focus_compute", 0.93)

    ai_policy.set_model_provider(lambda: FakeModel("not_a_real_policy"))

    eng = make_engine()
    result = eng._pick_policy([a, b], {})

    assert result["policy_type"] == "build_priority"  # rule pick
    assert result["decision_source"] == "policy:fallback"


def test_raising_model_falls_back():
    """Model raises → rule pick returned, source='policy:fallback'."""
    a = policy("build_priority", 0.95)
    b = policy("focus_compute", 0.93)

    ai_policy.set_model_provider(lambda: RaisingModel())

    eng = make_engine()
    result = eng._pick_policy([a, b], {})

    assert result["policy_type"] == "build_priority"
    assert result["decision_source"] == "policy:fallback"


def test_no_model_installed_falls_back():
    """No provider → rule pick, source='policy:fallback'."""
    a = policy("build_priority", 0.95)
    b = policy("focus_compute", 0.93)

    ai_policy.set_model_provider(lambda: None)

    eng = make_engine()
    result = eng._pick_policy([a, b], {})

    assert result["policy_type"] == "build_priority"
    assert result["decision_source"] == "policy:fallback"


# ── Disable knob ──────────────────────────────────────────────────────


def test_ambiguity_zero_never_consults_model(monkeypatch):
    """POLICY_AMBIGUITY=0 → always rule:dominant, model never called."""
    monkeypatch.setattr(rc, "POLICY_AMBIGUITY", 0.0)
    model = FakeModel("focus_compute")
    ai_policy.set_model_provider(lambda: model)

    a = policy("build_priority", 0.95)
    b = policy("focus_compute", 0.94)  # would normally be contested

    eng = make_engine()
    result = eng._pick_policy([a, b], {})

    assert result["policy_type"] == "build_priority"
    assert result["decision_source"] == "rule:dominant"
    assert model.calls == []


# ── Public suggest_policy integration ─────────────────────────────────


def test_suggest_policy_returns_none_when_no_pressure():
    eng = rc.ResourcePolicyEngine(_StubLogger(), _StubMonitor())
    assert eng.suggest_policy({}) is None


def test_suggest_policy_attaches_decision_source():
    """When pressure is present, the returned policy carries the tag."""
    class PressuredMonitor:
        def detect_pressure(self):
            return {
                "severity": "critical",
                "top_processes": [
                    {"name": "gcc", "pid": 1, "cpu_percent": 80, "protected": False},
                    {"name": "firefox", "pid": 2, "cpu_percent": 30, "protected": False},
                ],
            }

    eng = rc.ResourcePolicyEngine(_StubLogger(), PressuredMonitor())
    result = eng.suggest_policy({})
    assert result is not None
    assert "decision_source" in result
    assert result["policy_type"] in ("build_priority", "focus_compute", "pressure_alert")
