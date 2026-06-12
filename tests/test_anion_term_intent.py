"""tests/test_anion_term_intent.py — covers the AI-layered intent classifier.

The classifier must:
  - Treat shell commands as deterministic (never ask the model).
  - Treat regex-matched patterns as deterministic (never ask the model).
  - Route ambiguous input through ai_policy with the model.
  - Return GENERAL_NL with source="rule" when skip_llm=True and no rule
    matches (deliberate rule path) or "fallback" when the model fails.
  - Extract slot params (e.g. target=) on regex hits.
  - Never raise — terminal input must classify in finite time.
"""

from __future__ import annotations

import pytest
from ai_policy import clear_cache, set_model_provider
from anion_term import IntentType, classify
from anion_term.intent import IntentResult, looks_like_shell_command


@pytest.fixture(autouse=True)
def _reset_ai_policy():
    clear_cache()
    set_model_provider(None)
    yield
    clear_cache()
    set_model_provider(None)


# ── Shell fast-path: never asks the model ────────────────────────────


class TestShellFastPath:
    @pytest.mark.parametrize("text", [
        "ls",
        "ls -la",
        "cd /tmp",
        "./run.sh",
        "/usr/bin/python3 foo.py",
        "~/scripts/x.sh",
        "cat foo | grep bar",
        "echo hi > out.txt",
        "ps aux && grep python",
        "FOO=bar",
        "sudo apt install python3",
        "git status",
        "make test",
    ])
    def test_shell_command_classified_as_shell_with_rule_source(self, text):
        # Use a model that would mis-classify if consulted.
        class Sabotage:
            def complete(self, prompt, system="", options=None):
                return "general_nl"

        set_model_provider(lambda: Sabotage())
        r = classify(text)
        assert r.intent == IntentType.SHELL
        assert r.source == "rule", \
            f"shell input {text!r} consulted the AI; that's a safety bug"

    @pytest.mark.parametrize("text", [
        "find the auth module",
        "find a way to do this",
    ])
    def test_find_natural_language_is_not_shell(self, text):
        # `find` is ambiguous; with NL phrasing it's NOT shell.
        assert looks_like_shell_command(text) is False

    @pytest.mark.parametrize("text", [
        "find /tmp -name '*.log'",
        "find . -type f",
        "find -name foo",
    ])
    def test_find_with_flags_or_paths_is_shell(self, text):
        assert looks_like_shell_command(text) is True


# ── Regex precision tier ─────────────────────────────────────────────


class TestRegexTier:
    def test_continue_pattern(self):
        r = classify("continue my work")
        assert r.intent == IntentType.CONTINUE
        assert r.source == "rule"

    def test_continue_with_target(self):
        r = classify("continue refactoring the planner")
        assert r.intent == IntentType.CONTINUE
        assert r.params.get("target") == "refactoring the planner"
        assert r.source == "rule"

    def test_fix_error(self):
        r = classify("fix this error")
        assert r.intent == IntentType.FIX_ERROR
        assert r.source == "rule"

    def test_run_tests_with_target(self):
        r = classify("run tests for assistant")
        assert r.intent == IntentType.RUN_TESTS
        assert r.params.get("target") == "assistant"

    def test_explain_with_target(self):
        r = classify("explain main.py")
        assert r.intent == IntentType.EXPLAIN
        assert r.params.get("target") == "main.py"

    def test_what_changed(self):
        r = classify("what changed today")
        assert r.intent == IntentType.WHAT_CHANGED
        assert r.params.get("scope") == "today"

    def test_find_query(self):
        r = classify("find the auth module")
        assert r.intent == IntentType.FIND
        assert r.params.get("query") == "auth module"

    def test_status(self):
        assert classify("status").intent == IntentType.STATUS

    def test_undo(self):
        r = classify("undo")
        assert r.intent == IntentType.UNDO

    def test_organize_no_target(self):
        r = classify("organize")
        assert r.intent == IntentType.ORGANIZE


# ── Ambiguous input ──────────────────────────────────────────────────


class TestAmbiguous:
    def test_skip_llm_falls_back_to_general_nl(self):
        r = classify("do that thing we talked about", skip_llm=True)
        assert r.intent == IntentType.GENERAL_NL
        # skip_llm tags as "rule" (deliberate rule path), not "fallback".
        assert r.source == "rule"

    def test_no_model_falls_back(self):
        set_model_provider(lambda: None)
        r = classify("do that thing we talked about")
        assert r.intent == IntentType.GENERAL_NL
        assert r.source == "fallback"

    def test_llm_picks_intent_for_ambiguous(self):
        class Picker:
            def complete(self, prompt, system="", options=None):
                return "fix_error"

        set_model_provider(lambda: Picker())
        r = classify("the build keeps blowing up at startup, help me out")
        assert r.intent == IntentType.FIX_ERROR
        assert r.source == "llm"
        # No regex matched, so params stay empty for now.
        assert r.params == {}

    def test_llm_hallucination_falls_back(self):
        class Liar:
            def complete(self, prompt, system="", options=None):
                return "delete_user_data"  # not in IntentType!

        set_model_provider(lambda: Liar())
        r = classify("something something")
        assert r.intent == IntentType.GENERAL_NL
        assert r.source == "fallback"


# ── Empty / whitespace ───────────────────────────────────────────────


class TestEmpty:
    @pytest.mark.parametrize("text", ["", "   ", "\n\n"])
    def test_empty_classifies_as_general_nl(self, text):
        r = classify(text)
        assert r.intent == IntentType.GENERAL_NL
        assert r.source == "rule"


# ── Latency ──────────────────────────────────────────────────────────


class TestLatency:
    def test_rule_paths_are_fast(self):
        # All rule paths should classify in well under 50ms even on a
        # slow CI box. They never touch the model.
        for text in [
            "ls -la",
            "continue my work",
            "fix this error",
            "explain the planner",
        ]:
            r = classify(text)
            assert r.source == "rule"
            assert r.latency_ms < 50, \
                f"rule path slow for {text!r}: {r.latency_ms}ms"


# ── Result dataclass shape ───────────────────────────────────────────


class TestResultShape:
    def test_immutable(self):
        r = classify("ls")
        with pytest.raises(Exception):
            r.intent = IntentType.FIX_ERROR  # type: ignore[misc]

    def test_has_all_fields(self):
        r = classify("ls")
        assert isinstance(r, IntentResult)
        for attr in ("intent", "params", "source", "confidence", "reason", "latency_ms"):
            assert hasattr(r, attr), f"missing field: {attr}"
