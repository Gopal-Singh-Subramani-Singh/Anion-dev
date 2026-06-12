"""tests/test_trust_guard.py — smoke coverage for the TrustGuard layer.

Validates the trust-protection contract:
* vague responses are flagged
* forbidden filler phrases are detected
* hallucinated file references (not in context) are flagged
* grounding boost when responses cite real context entities
* uncertainty admission improves trust impact
* suppression heuristic and forbidden-phrase cleaner
"""

from __future__ import annotations

import pytest
from assistant.trust_guard import TrustGuard


@pytest.fixture
def guard() -> TrustGuard:
    return TrustGuard()


def test_vague_response_flagged(guard):
    # Use phrases from VAGUE_INDICATORS so this exercises the real list.
    text = ("You might want to consider checking the logs. "
            "It could be a config issue and you should probably try looking at it.")
    v = guard.analyze(text)
    assert v.is_vague is True
    assert v.trust_impact <= 0


def test_forbidden_filler_flagged(guard):
    text = ("As an AI language model I cannot do this. I'm just a chatbot "
            "though.")
    v = guard.analyze(text)
    assert v.has_forbidden_phrases is True
    assert v.forbidden_found


def test_uncertainty_marker_boosts_trust(guard):
    confident = guard.analyze("The answer is 42.")
    humble = guard.analyze("I'm not sure, but the answer might be 42.")
    assert humble.admits_uncertainty is True
    assert humble.trust_impact >= confident.trust_impact


def test_hallucinated_file_reference_flagged(guard):
    ctx = {"recent_files": [{"path": "/home/user/real.txt"}],
           "active_file": "/home/user/real.txt"}
    response = "I edited `imaginary.py` and `another_fake.md` for you."
    v = guard.analyze(response, context=ctx)
    assert v.has_hallucination_risk is True
    assert v.is_grounded is False
    assert v.trust_impact <= 0


def test_grounded_response_passes(guard):
    ctx = {"recent_files": [{"path": "/home/user/real.txt"}],
           "active_file": "/home/user/real.txt"}
    response = "The file `real.txt` looks fine — no issues found."
    v = guard.analyze(response, context=ctx)
    assert v.has_hallucination_risk is False
    assert v.is_grounded is True


def test_empty_response_penalised(guard):
    v = guard.analyze("ok")
    assert v.is_grounded is False
    assert "too short" in " ".join(v.issues).lower()


def test_clean_response_removes_filler(guard):
    text = "As an AI language model, I cannot help. But here is the answer."
    cleaned = guard.clean_response(text)
    assert "as an ai language model" not in cleaned.lower()


def test_suggest_suppression_for_severe_trust_damage(guard):
    ctx = {"active_file": "/home/user/real.txt"}
    # Multiple real VAGUE_INDICATORS + hallucinated file reference.
    text = ("You might want to consider checking it could be a problem with "
            "`fake.py`. You should probably try looking at it.")
    v = guard.analyze(text, context=ctx)
    # Vague + hallucinated → should suppress.
    assert guard.suggest_suppression(v) is True


def test_uncertainty_marker_prepended():
    g = TrustGuard()
    out = g.add_uncertainty_marker("the file is fine", reason="no evidence")
    assert out.lower().startswith("i'm not sure")
    assert "the file is fine" in out
