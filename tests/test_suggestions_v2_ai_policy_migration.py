"""Tests for the assistant.suggestions_v2 ai_policy migration.

Pins the migration's contract:

  * Clear winner (delta > RANKING_AMBIGUITY) → rule path, no model call.
  * Close call (delta <= RANKING_AMBIGUITY, two+ contested) →
    ai_policy.decide() is invoked; the candidate whose label the model
    picks is returned with `source` annotated `<orig>:llm`.
  * Hallucinating model (returns label not in contested set) → falls
    back to rule pick.
  * No model installed → rule pick, ai_policy itself returns
    source="fallback"; suggestions_v2 still gets the rule candidate.
  * Policy raise → suggestions_v2 still returns the rule candidate.
  * RANKING_AMBIGUITY=0 → AI tier never invoked.
  * Single-candidate fast-path: no policy call, returned as-is.
  * Empty candidates: None, no raise.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SYSTEM = REPO_ROOT / "system"
ASSISTANT = SYSTEM / "assistant"
sys.path.insert(0, str(SYSTEM))
sys.path.insert(0, str(ASSISTANT))

import ai_policy  # noqa: E402
from assistant import suggestions_v2 as sg  # noqa: E402

# ── Test fakes ────────────────────────────────────────────────────────


class FakeModel:
    """Stand-in for ModelLike: a callable .complete() that returns a
    canned string. Records calls so tests can assert whether or not
    the policy was consulted."""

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
    """Each test starts with a fresh policy cache and default ambiguity."""
    ai_policy.clear_cache()
    ai_policy.set_model_provider(None)
    monkeypatch.setattr(sg, "RANKING_AMBIGUITY", 0.05)
    yield
    ai_policy.clear_cache()
    ai_policy.set_model_provider(None)


def cand(label: str, score: float, source: str = "test") -> sg.SuggestionV2:
    return sg.SuggestionV2(
        label=label,
        action_type="prefill",
        payload=f"payload-for-{label}",
        score=score,
        source=source,
        grounding=f"grounding-for-{label}",
        relevance=score,
        recency=score,
        repetition=score,
    )


# ── Rule path ─────────────────────────────────────────────────────────


def test_empty_candidates_returns_none():
    eng = sg.SuggestionEngineV2()
    assert eng._pick_best([], {}, {}, None) is None


def test_single_candidate_fast_path_no_model_call():
    """Single candidate must return as-is, never ask the model."""
    model = FakeModel("anything")
    ai_policy.set_model_provider(lambda: model)

    only = cand("only", 0.7)
    eng = sg.SuggestionEngineV2()
    result = eng._pick_best([only], {}, {}, None)

    assert result is only
    assert model.calls == [], "single-candidate path must not invoke model"


def test_clear_winner_rule_path_no_model_call():
    """When top dominates by more than AMBIGUITY, rule wins, no AI call."""
    model = FakeModel("loser")
    ai_policy.set_model_provider(lambda: model)

    winner = cand("winner", 0.95)
    loser = cand("loser", 0.50)
    eng = sg.SuggestionEngineV2()
    result = eng._pick_best([winner, loser], {}, {}, None)

    assert result.label == "winner"
    assert model.calls == [], "clear winner must not invoke model"


# ── AI tie-break ──────────────────────────────────────────────────────


def test_close_call_invokes_policy_and_returns_choice():
    """When candidates are within AMBIGUITY, model picks; return matches."""
    # Candidates within 0.05 of each other → contested.
    a = cand("alpha", 0.81, source="insight")
    b = cand("beta", 0.80, source="memory")
    c = cand("gamma", 0.50)  # NOT contested (delta > AMBIGUITY)

    model = FakeModel("beta")
    ai_policy.set_model_provider(lambda: model)

    eng = sg.SuggestionEngineV2()
    result = eng._pick_best([a, b, c], {"workspace": "anion"}, {}, None)

    assert result.label == "beta"
    # Source must be tagged: "<orig>:llm" or similar.
    assert result.source.startswith("memory:"), f"unexpected source={result.source}"
    assert "llm" in result.source or "cache" in result.source
    assert len(model.calls) == 1, "policy should have been consulted exactly once"


def test_hallucinating_model_falls_back_to_rule_pick():
    """Model returns a label not in the contested set → rule pick wins."""
    a = cand("alpha", 0.81)
    b = cand("beta", 0.80)

    model = FakeModel("not_in_set")  # hallucination
    ai_policy.set_model_provider(lambda: model)

    eng = sg.SuggestionEngineV2()
    result = eng._pick_best([a, b], {}, {}, None)

    assert result.label == "alpha"


def test_raising_model_falls_back_to_rule_pick():
    """Model raises → never propagated, rule pick returned."""
    a = cand("alpha", 0.81)
    b = cand("beta", 0.80)

    ai_policy.set_model_provider(lambda: RaisingModel())

    eng = sg.SuggestionEngineV2()
    result = eng._pick_best([a, b], {}, {}, None)

    assert result.label == "alpha"


def test_no_model_installed_uses_rule_pick():
    """No model provider → ai_policy returns source='fallback', rule wins."""
    a = cand("alpha", 0.81)
    b = cand("beta", 0.80)

    # Provider returns None → ai_policy falls back.
    ai_policy.set_model_provider(lambda: None)

    eng = sg.SuggestionEngineV2()
    result = eng._pick_best([a, b], {}, {}, None)

    assert result.label == "alpha"


# ── Disable knob ──────────────────────────────────────────────────────


def test_ambiguity_zero_disables_ai_tier(monkeypatch):
    """RANKING_AMBIGUITY=0 → never call ai_policy, always rule."""
    monkeypatch.setattr(sg, "RANKING_AMBIGUITY", 0.0)
    model = FakeModel("beta")
    ai_policy.set_model_provider(lambda: model)

    a = cand("alpha", 0.81)
    b = cand("beta", 0.80)

    eng = sg.SuggestionEngineV2()
    result = eng._pick_best([a, b], {}, {}, None)

    assert result.label == "alpha"
    assert model.calls == [], "AMBIGUITY=0 must not consult model"


# ── Source tagging audit ──────────────────────────────────────────────


def test_source_tagging_preserves_original_source():
    """Tagged source format: '<original>:<policy_source>'."""
    a = cand("alpha", 0.81, source="anticipation_resume")
    b = cand("beta", 0.80, source="memory")

    ai_policy.set_model_provider(lambda: FakeModel("alpha"))

    eng = sg.SuggestionEngineV2()
    result = eng._pick_best([a, b], {}, {}, None)

    assert result.label == "alpha"
    assert result.source.startswith("anticipation_resume:")
