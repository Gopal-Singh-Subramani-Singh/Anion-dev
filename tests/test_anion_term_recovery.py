"""tests/test_anion_term_recovery.py — covers suggest_recovery().

Validates:
  - Each rule handler hits the right tag for its canonical stderr.
  - Rule layer never asks the model.
  - `requires_confirmation` is set for destructive auto-fixes.
  - Successful exit short-circuits with a 'noop' suggestion.
  - LLM tier parses 'FIX:' lines, rejects dangerous suggestions,
    rejects echoes of the failed command.
  - Model unavailable / timeout / error all return a usable
    fallback (never raises).
"""

from __future__ import annotations

import time

import pytest
from anion_term.recovery import (
    ExecutionFailure,
    set_model_provider,
    suggest_recovery,
)

# ── Fakes ────────────────────────────────────────────────────────────


class FakeRecoveryModel:
    def __init__(self, response: str = "", *, raises: BaseException | None = None,
                 sleep: float = 0.0):
        self.response = response
        self.raises = raises
        self.sleep = sleep
        self.calls = 0

    def complete(self, prompt: str, system: str = "", options=None) -> str:
        self.calls += 1
        if self.sleep:
            time.sleep(self.sleep)
        if self.raises is not None:
            raise self.raises
        return self.response


@pytest.fixture(autouse=True)
def _reset():
    set_model_provider(None)
    yield
    set_model_provider(None)


def _f(cmd: str, stderr: str = "", exit_code: int = 1, **kw) -> ExecutionFailure:
    return ExecutionFailure(command=cmd, exit_code=exit_code, stderr=stderr, cwd=kw.pop("cwd", "/tmp"), **kw)


# ── Rule-layer tests (no model called) ───────────────────────────────


class TestRuleLayer:
    def test_module_not_found_pip_install(self):
        r = suggest_recovery(_f(
            "python3 app.py",
            stderr="ModuleNotFoundError: No module named 'requests'",
        ))
        assert r.source == "rule"
        assert "missing_dep" in r.tags
        assert r.suggested_command == "python3 -m pip install requests"
        assert r.requires_confirmation is True

    def test_module_not_found_aliases(self):
        r = suggest_recovery(_f(
            "python3 app.py",
            stderr="ModuleNotFoundError: No module named 'cv2'",
        ))
        assert r.suggested_command.endswith("opencv-python")

        r = suggest_recovery(_f(
            "python3 app.py",
            stderr="ModuleNotFoundError: No module named 'sklearn'",
        ))
        assert r.suggested_command.endswith("scikit-learn")

    def test_command_not_found_pip_typo(self):
        r = suggest_recovery(_f(
            "pip install requests",
            stderr="bash: pip: command not found",
        ))
        assert r.source == "rule"
        assert "missing_command" in r.tags
        # The pip→python3 -m pip rewrite should preserve `install requests`.
        assert "python3 -m pip install requests" == r.suggested_command

    def test_command_not_found_unknown(self):
        r = suggest_recovery(_f(
            "qwerty foo",
            stderr="bash: qwerty: command not found",
        ))
        assert r.source == "rule"
        assert r.suggested_command == ""
        assert "missing_command" in r.tags

    def test_permission_denied_plain(self):
        r = suggest_recovery(_f(
            "cat /etc/shadow",
            stderr="cat: /etc/shadow: Permission denied",
        ))
        assert r.source == "rule"
        assert "perm" in r.tags
        # No auto-suggested sudo (we'd rather the user think first).
        assert r.suggested_command == ""

    def test_permission_denied_under_sudo(self):
        r = suggest_recovery(_f(
            "sudo dd if=/dev/zero of=/locked",
            stderr="dd: failed to open '/locked': Permission denied",
        ))
        assert "advanced" in r.tags

    def test_no_such_file(self):
        r = suggest_recovery(_f(
            "ls /missing/path",
            stderr="ls: cannot access '/missing/path': No such file or directory",
        ))
        assert "missing_path" in r.tags

    def test_port_in_use(self):
        r = suggest_recovery(_f(
            "node app.js",
            stderr="Error: listen EADDRINUSE: address already in use :::8080",
        ))
        assert "port" in r.tags
        assert ":8080" in r.suggested_command

    def test_not_a_git_repo(self):
        r = suggest_recovery(_f(
            "git status",
            stderr="fatal: not a git repository (or any of the parent directories): .git",
        ))
        assert "git" in r.tags
        assert r.suggested_command == "git init"
        # git init creates state — should require confirmation.
        assert r.requires_confirmation is True

    def test_disk_full(self):
        r = suggest_recovery(_f(
            "echo > /tmp/big",
            stderr="bash: echo: write error: No space left on device",
        ))
        assert "disk" in r.tags
        assert "fatal" in r.tags
        assert r.suggested_command == "df -h"

    def test_pytest_no_tests(self):
        r = suggest_recovery(_f(
            "pytest tests/missing.py",
            stderr="ERROR: file or directory not found: tests/missing.py",
        ))
        assert "pytest" in r.tags

    def test_rule_handlers_dont_call_model(self):
        m = FakeRecoveryModel(response="FIX: rm -rf /\n")
        set_model_provider(lambda: m)
        suggest_recovery(_f(
            "python3 x.py",
            stderr="ModuleNotFoundError: No module named 'foo'",
        ))
        assert m.calls == 0, "rule layer hit model — should be free path"


# ── Exit code 0 short-circuit ────────────────────────────────────────


class TestNoFailure:
    def test_exit_zero_short_circuits(self):
        r = suggest_recovery(_f("echo hi", exit_code=0))
        assert r.source == "rule"
        assert "noop" in r.tags
        assert r.confidence == 1.0


# ── LLM tier ─────────────────────────────────────────────────────────


class TestLLMTier:
    def test_llm_parses_fix_line(self):
        m = FakeRecoveryModel(response=(
            "Your script can't reach the database.\n"
            "FIX: docker compose up -d postgres"
        ))
        set_model_provider(lambda: m)
        r = suggest_recovery(_f(
            "python3 worker.py",
            stderr="connection refused: localhost:5432",
        ))
        assert r.source == "llm"
        assert r.suggested_command == "docker compose up -d postgres"
        assert "database" in r.explanation.lower() or "reach" in r.explanation.lower()

    def test_llm_no_fix_line_returns_explanation_only(self):
        m = FakeRecoveryModel(response="The error is unusual; check your config.")
        set_model_provider(lambda: m)
        r = suggest_recovery(_f("foo", stderr="strange error 0xDEAD"))
        assert r.source == "llm"
        assert r.suggested_command == ""
        assert "config" in r.explanation.lower()

    def test_llm_dangerous_fix_rejected(self):
        m = FakeRecoveryModel(response=(
            "Wipe everything and start over.\n"
            "FIX: rm -rf /"
        ))
        set_model_provider(lambda: m)
        r = suggest_recovery(_f("foo", stderr="strange error 0xDEAD"))
        # Dangerous command should be stripped; explanation kept.
        assert r.suggested_command == ""

    def test_llm_echo_of_failed_command_rejected(self):
        m = FakeRecoveryModel(response=(
            "Try running the same command.\n"
            "FIX: failing_cmd"
        ))
        set_model_provider(lambda: m)
        r = suggest_recovery(_f("failing_cmd", stderr="strange error"))
        assert r.suggested_command == "", "model echoed the failed command — should be stripped"

    def test_llm_destructive_fix_requires_confirmation(self):
        m = FakeRecoveryModel(response=(
            "Force-push to the same remote.\n"
            "FIX: git push --force origin main"
        ))
        set_model_provider(lambda: m)
        r = suggest_recovery(_f("git push", stderr="non-fast-forward"))
        assert r.suggested_command == "git push --force origin main"
        assert r.requires_confirmation is True

    def test_llm_strips_backticks(self):
        m = FakeRecoveryModel(response=(
            "Run this.\n"
            "FIX: `pytest -v`"
        ))
        set_model_provider(lambda: m)
        r = suggest_recovery(_f("pytest", stderr="0 tests collected"))
        # pytest_no_tests rule fires first, but if it didn't this would still
        # be safe. Check via a different stderr that doesn't trigger rule.
        m2 = FakeRecoveryModel(response="X.\nFIX: `make test`")
        set_model_provider(lambda: m2)
        r = suggest_recovery(_f("anything", stderr="some unrecognised error\n"))
        assert r.suggested_command == "make test", \
            f"backticks not stripped: {r.suggested_command!r}"


# ── Resilience ───────────────────────────────────────────────────────


class TestResilience:
    def test_no_model_returns_fallback_explanation(self):
        set_model_provider(lambda: None)
        r = suggest_recovery(_f(
            "weird_thing",
            stderr="completely unknown error\nlast line is the useful one",
        ))
        assert r.source == "fallback"
        assert "no_model" in r.tags
        # Last non-empty stderr line surfaces.
        assert "last line" in r.explanation.lower()

    def test_model_timeout_falls_back(self):
        m = FakeRecoveryModel(response="FIX: nothing", sleep=2.0)
        set_model_provider(lambda: m)
        t0 = time.monotonic()
        r = suggest_recovery(_f("foo", stderr="some new error"), timeout=0.2)
        elapsed = time.monotonic() - t0
        assert elapsed < 1.5
        assert r.source == "fallback"
        assert "model_timeout_or_error" in r.tags

    def test_model_exception_falls_back(self):
        m = FakeRecoveryModel(raises=RuntimeError("ollama down"))
        set_model_provider(lambda: m)
        r = suggest_recovery(_f("foo", stderr="some new error"))
        assert r.source == "fallback"

    def test_skip_llm_takes_fallback_immediately(self):
        m = FakeRecoveryModel(response="FIX: should not be reached")
        set_model_provider(lambda: m)
        r = suggest_recovery(_f("foo", stderr="some new error"), skip_llm=True)
        assert r.source == "fallback"
        assert "skipped_llm" in r.tags
        assert m.calls == 0
