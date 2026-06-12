"""tests/test_ai_policy.py — covers the AI-layered decision primitive.

The primitive must:
  - return a Decision in every code path (never raise to callers)
  - honour the timeout (slow models cannot wedge the system)
  - refuse model output that isn't in the options list (no hallucinations)
  - cache LLM hits (and only LLM hits) for `ttl` seconds
  - take the rule path with source="rule" when skip_llm=True
  - not cache rule-path or fallback-path decisions
  - be safe when given empty options
"""

from __future__ import annotations

import threading
import time

import pytest
from ai_policy import (
    Decision,
    cache_stats,
    clear_cache,
    decide,
    set_model_provider,
)

# ── Fakes ────────────────────────────────────────────────────────────


class FakeModel:
    """A test double for the .complete() interface."""

    def __init__(self, response: str = "", *, raises: BaseException | None = None,
                 sleep: float = 0.0):
        self.response = response
        self.raises = raises
        self.sleep = sleep
        self.calls: list[str] = []

    def complete(self, prompt: str, system: str = "", options=None) -> str:
        self.calls.append(prompt)
        if self.sleep:
            time.sleep(self.sleep)
        if self.raises is not None:
            raise self.raises
        return self.response


def _install_model(model):
    set_model_provider(lambda: model)


@pytest.fixture(autouse=True)
def _reset():
    clear_cache()
    set_model_provider(None)
    yield
    clear_cache()
    set_model_provider(None)


# ── Happy paths ──────────────────────────────────────────────────────


class TestLLMHit:
    def test_exact_match_returns_llm_source(self):
        _install_model(FakeModel("fix_error"))
        d = decide(
            situation="my build is failing",
            options=["fix_error", "general_nl"],
            fallback=lambda: ("general_nl", "no rule"),
        )
        assert d.chosen == "fix_error"
        assert d.source == "llm"
        assert d.confidence == 1.0
        assert d.latency_ms >= 0

    def test_first_line_match(self):
        # Some models prefix output with thoughts; we should still pick the
        # right option as long as it appears on its own line.
        _install_model(FakeModel("fix_error\nbecause stderr says ImportError"))
        d = decide(
            situation="x",
            options=["fix_error", "general_nl"],
            fallback=lambda: ("general_nl", "rule"),
        )
        assert d.chosen == "fix_error"
        assert d.source == "llm"

    def test_case_insensitive_match_lowers_confidence(self):
        _install_model(FakeModel("FIX_ERROR"))
        d = decide(
            situation="x",
            options=["fix_error", "general_nl"],
            fallback=lambda: ("general_nl", "rule"),
        )
        assert d.chosen == "fix_error"
        assert d.source == "llm"
        assert d.confidence == pytest.approx(0.85)


# ── Hallucination guard ──────────────────────────────────────────────


class TestHallucinationGuard:
    def test_unknown_option_falls_back(self):
        _install_model(FakeModel("rm_dash_rf"))  # not in options!
        d = decide(
            situation="user said: clean up the build dir",
            options=["clean", "general_nl"],
            fallback=lambda: ("general_nl", "rule chose general_nl"),
        )
        assert d.chosen == "general_nl"
        assert d.source == "fallback"
        assert "not in options" in d.reason or "rule" in d.reason

    def test_empty_response_falls_back(self):
        _install_model(FakeModel(""))
        d = decide(
            situation="x",
            options=["a", "b"],
            fallback=lambda: ("a", "rule a"),
        )
        assert d.chosen == "a"
        assert d.source == "fallback"

    def test_garbage_response_falls_back(self):
        _install_model(FakeModel("blah blah blah\nmore noise\nyet more"))
        d = decide(
            situation="x",
            options=["clean", "general_nl"],
            fallback=lambda: ("general_nl", "rule"),
        )
        assert d.chosen == "general_nl"
        assert d.source == "fallback"


# ── Timeout / errors ─────────────────────────────────────────────────


class TestResilience:
    def test_timeout_falls_back_within_budget(self):
        _install_model(FakeModel("clean", sleep=2.0))
        t0 = time.monotonic()
        d = decide(
            situation="x",
            options=["clean", "general_nl"],
            fallback=lambda: ("general_nl", "rule"),
            timeout=0.2,
        )
        elapsed = time.monotonic() - t0
        # Allow some scheduler slack but it MUST NOT take 2s.
        assert elapsed < 0.6, f"timeout not enforced: elapsed={elapsed:.2f}s"
        assert d.chosen == "general_nl"
        assert d.source == "fallback"
        assert "timeout" in d.reason.lower()

    def test_model_exception_falls_back(self):
        _install_model(FakeModel("", raises=RuntimeError("ollama down")))
        d = decide(
            situation="x",
            options=["a", "b"],
            fallback=lambda: ("a", "rule a"),
        )
        assert d.chosen == "a"
        assert d.source == "fallback"

    def test_no_model_provider_falls_back(self):
        # Default provider import will fail (or return None) in this env;
        # set explicitly to None-returning to be deterministic.
        set_model_provider(lambda: None)
        d = decide(
            situation="x",
            options=["a", "b"],
            fallback=lambda: ("a", "rule a"),
        )
        assert d.chosen == "a"
        assert d.source == "fallback"


# ── Cache behaviour ──────────────────────────────────────────────────


class TestCache:
    def test_llm_hit_is_cached(self):
        m = FakeModel("clean")
        _install_model(m)
        d1 = decide(
            situation="x",
            options=["clean", "general_nl"],
            fallback=lambda: ("general_nl", "rule"),
        )
        d2 = decide(
            situation="x",
            options=["clean", "general_nl"],
            fallback=lambda: ("general_nl", "rule"),
        )
        assert d1.source == "llm"
        assert d2.source == "cache"
        assert d2.chosen == "clean"
        assert len(m.calls) == 1, "model should only be called once"

    def test_cache_respects_ttl(self):
        m = FakeModel("clean")
        _install_model(m)
        decide(
            situation="x",
            options=["clean", "general_nl"],
            fallback=lambda: ("general_nl", "rule"),
            ttl=0.05,
        )
        time.sleep(0.1)
        d2 = decide(
            situation="x",
            options=["clean", "general_nl"],
            fallback=lambda: ("general_nl", "rule"),
            ttl=0.05,
        )
        # After expiry the model is called again.
        assert len(m.calls) == 2
        assert d2.source == "llm"

    def test_different_options_different_cache_entries(self):
        m = FakeModel("a")
        _install_model(m)
        decide(situation="x", options=["a", "b"], fallback=lambda: ("a", "r"))
        # Same situation, different option set ⇒ different cache key.
        decide(situation="x", options=["a", "c"], fallback=lambda: ("a", "r"))
        assert len(m.calls) == 2

    def test_fallback_is_not_cached(self):
        # Hallucination ⇒ fallback ⇒ should not be cached as if the model
        # had answered. Verify by checking the model is called again.
        m = FakeModel("not_an_option")
        _install_model(m)
        decide(situation="x", options=["a", "b"], fallback=lambda: ("a", "r"))
        decide(situation="x", options=["a", "b"], fallback=lambda: ("a", "r"))
        assert len(m.calls) == 2

    def test_rule_path_not_cached(self):
        m = FakeModel("a")
        _install_model(m)
        # First call with skip_llm — rule path.
        d1 = decide(
            situation="x",
            options=["a", "b"],
            fallback=lambda: ("a", "rule a"),
            skip_llm=True,
        )
        # Second call without skip_llm — should hit the model, not cache.
        d2 = decide(
            situation="x",
            options=["a", "b"],
            fallback=lambda: ("a", "rule a"),
        )
        assert d1.source == "rule"
        assert d2.source == "llm"
        assert len(m.calls) == 1


# ── skip_llm semantics ───────────────────────────────────────────────


class TestSkipLLM:
    def test_skip_llm_uses_rule_source(self):
        _install_model(FakeModel("clean"))
        d = decide(
            situation="x",
            options=["clean", "general_nl"],
            fallback=lambda: ("general_nl", "rule said general_nl"),
            skip_llm=True,
        )
        assert d.chosen == "general_nl"
        assert d.source == "rule"
        assert d.reason == "rule said general_nl"


# ── Edge cases ───────────────────────────────────────────────────────


class TestEdges:
    def test_empty_options_falls_back(self):
        d = decide(
            situation="x",
            options=[],
            fallback=lambda: ("anything", "no options"),
        )
        assert d.chosen == "anything"
        assert d.source == "fallback"

    def test_options_with_empty_strings_filtered(self):
        _install_model(FakeModel("a"))
        d = decide(
            situation="x",
            options=["", "a", None],  # type: ignore[list-item]
            fallback=lambda: ("a", "rule"),
        )
        # Empty / None options filtered; only "a" remains; model picks it.
        assert d.chosen == "a"
        assert d.source == "llm"

    def test_cache_stats_increment(self):
        clear_cache()
        before = cache_stats()["size"]
        _install_model(FakeModel("a"))
        decide(situation="x", options=["a", "b"], fallback=lambda: ("a", "r"))
        after = cache_stats()["size"]
        assert after == before + 1


# ── Threading / re-entrancy ──────────────────────────────────────────


class TestThreadSafety:
    def test_concurrent_decisions_dont_corrupt_cache(self):
        _install_model(FakeModel("a"))
        results: list[Decision] = []
        errors: list[Exception] = []

        def worker(i: int) -> None:
            try:
                d = decide(
                    situation=f"call {i}",
                    options=["a", "b"],
                    fallback=lambda: ("a", "r"),
                )
                results.append(d)
            except Exception as e:  # pragma: no cover
                errors.append(e)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5.0)
            assert not t.is_alive(), "decide() blocked a worker"

        assert errors == []
        assert len(results) == 20
        assert all(r.chosen == "a" for r in results)
