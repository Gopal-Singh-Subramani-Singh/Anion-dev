#!/usr/bin/env python3
"""
test_phaseT_terminal.py — Phase T: Super Terminal Test Suite

Tests the Super Terminal engine:
1. Dual-mode router (shell detection vs NL intent)
2. Intent classification accuracy
3. Context builder
4. Predictive suggestion triggers
5. Handler integration
6. Plan preview + approval flow
7. Cross-device continuity hooks
8. Performance (<5ms classify, <50ms context)
"""

import json
import os
import sys
import time
import unittest
from typing import Dict
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from anion_super_terminal import (
    SuperTerminal,
    TerminalContext,
    PredictiveSuggestions,
    SuperTerminalHandlers,
    IntentType,
    looks_like_shell_command,
    classify_intent,
)


class TestShellDetection(unittest.TestCase):
    """Test the dual-mode router: Raw Shell vs Intent mode."""

    def test_basic_commands_detected(self):
        """Known shell commands must be detected."""
        cmds = [
            "ls", "ls -la", "cd /tmp", "cat foo.py", "grep -r TODO .",
            "git status", "git log -n 5", "docker ps", "python3 test.py",
            "pip install requests", "npm run dev", "make clean",
            "sudo apt install vim", "systemctl restart nginx",
        ]
        for cmd in cmds:
            self.assertTrue(
                looks_like_shell_command(cmd),
                f"Should detect as shell: {cmd!r}"
            )

    def test_path_prefixes_detected(self):
        """Path-like inputs must be detected as shell."""
        paths = ["./run.sh", "/usr/bin/python3", "~/script.sh"]
        for p in paths:
            self.assertTrue(
                looks_like_shell_command(p),
                f"Should detect as shell: {p!r}"
            )

    def test_pipe_redirect_detected(self):
        """Pipes and redirects must be detected."""
        cmds = [
            "cat file | grep error",
            "echo hello > out.txt",
            "ls 2>&1",
            "cmd1 && cmd2",
            "cmd1 || cmd2",
            "cmd1 ; cmd2",
        ]
        for cmd in cmds:
            self.assertTrue(
                looks_like_shell_command(cmd),
                f"Should detect as shell: {cmd!r}"
            )

    def test_variable_assignment_detected(self):
        """Variable assignments must be detected."""
        self.assertTrue(looks_like_shell_command("FOO=bar"))
        self.assertTrue(looks_like_shell_command("MY_VAR=hello"))

    def test_nl_not_detected_as_shell(self):
        """Natural language inputs must NOT be detected as shell."""
        nls = [
            "continue my work",
            "fix this error",
            "what files changed",
            "find the auth module",
            "why is the system slow",
            "clean up downloads",
            "hello",
            "what is this project",
            "show related files",
            "snapshot this",
            "undo changes",
        ]
        for nl in nls:
            self.assertFalse(
                looks_like_shell_command(nl),
                f"Should NOT detect as shell: {nl!r}"
            )

    def test_detection_speed(self):
        """Shell detection must be <1ms."""
        inputs = ["ls -la", "continue my work", "git status",
                  "why is the system slow", "python3 test.py"]
        for inp in inputs:
            t0 = time.perf_counter()
            for _ in range(100):
                looks_like_shell_command(inp)
            elapsed = (time.perf_counter() - t0) / 100
            self.assertLess(elapsed, 0.001,
                f"Detection took {elapsed*1000:.2f}ms for {inp!r}")

    def test_empty_input(self):
        """Empty input should not be detected as shell."""
        self.assertFalse(looks_like_shell_command(""))
        self.assertFalse(looks_like_shell_command("   "))


class TestIntentClassification(unittest.TestCase):
    """Test intent classification accuracy."""

    def test_continue_intent(self):
        """Continue/resume intents."""
        cases = [
            ("continue", IntentType.CONTINUE),
            ("resume", IntentType.CONTINUE),
            ("continue my work", IntentType.CONTINUE),
            ("resume work", IntentType.CONTINUE),
        ]
        for text, expected in cases:
            intent, _ = classify_intent(text)
            self.assertEqual(intent, expected, f"Failed for: {text!r}")

    def test_continue_with_target(self):
        """Continue with specific target."""
        intent, params = classify_intent("continue the auth refactor")
        self.assertEqual(intent, IntentType.CONTINUE)
        self.assertEqual(params.get("target"), "the auth refactor")

    def test_fix_error_intent(self):
        """Error fix intents."""
        cases = [
            "fix this error",
            "fix error",
            "fix errors",
            "what's wrong",
            "what is the error",
        ]
        for text in cases:
            intent, _ = classify_intent(text)
            self.assertEqual(intent, IntentType.FIX_ERROR,
                f"Failed for: {text!r}")

    def test_snapshot_intent(self):
        """Snapshot intents."""
        cases = ["snapshot this", "snapshot now", "snapshot current"]
        for text in cases:
            intent, _ = classify_intent(text)
            self.assertEqual(intent, IntentType.SNAPSHOT,
                f"Failed for: {text!r}")

    def test_restore_intent(self):
        """Restore/undo intents."""
        cases = [
            ("undo changes", IntentType.UNDO),
            ("undo last", IntentType.UNDO),
            ("restore yesterday", IntentType.RESTORE),
            ("restore last session", IntentType.RESTORE),
        ]
        for text, expected in cases:
            intent, _ = classify_intent(text)
            self.assertEqual(intent, expected, f"Failed for: {text!r}")

    def test_resource_intent(self):
        """Resource monitoring intents."""
        cases = [
            "why is the system slow",
            "system slow",
            "focus compute",
            "what's using cpu",
            "what is using memory",
        ]
        for text in cases:
            intent, _ = classify_intent(text)
            self.assertEqual(intent, IntentType.RESOURCE,
                f"Failed for: {text!r}")

    def test_clean_intent(self):
        """Cleanup/triage intents."""
        cases = [
            "clean up downloads",
            "clean downloads",
            "clean files",
            "clean duplicates",
            "find duplicates",
        ]
        for text in cases:
            intent, _ = classify_intent(text)
            self.assertEqual(intent, IntentType.CLEAN,
                f"Failed for: {text!r}")

    def test_find_intent(self):
        """Find/search intents."""
        intent, params = classify_intent("find the auth module")
        self.assertEqual(intent, IntentType.FIND)
        self.assertEqual(params.get("query"), "the auth module")

    def test_open_task_intent(self):
        """Open task navigation."""
        intent, params = classify_intent("open the login feature")
        self.assertEqual(intent, IntentType.OPEN_TASK)
        self.assertIn("target", params)

    def test_shell_passthrough(self):
        """Shell commands must classify as SHELL."""
        cmds = ["ls -la", "git status", "python3 test.py"]
        for cmd in cmds:
            intent, _ = classify_intent(cmd)
            self.assertEqual(intent, IntentType.SHELL,
                f"Should be SHELL: {cmd!r}")

    def test_general_nl_fallback(self):
        """Unrecognized NL falls back to general."""
        cases = [
            "hello there",
            "what is kubernetes",
            "explain this code",
        ]
        for text in cases:
            intent, _ = classify_intent(text)
            self.assertEqual(intent, IntentType.GENERAL_NL,
                f"Should be GENERAL_NL: {text!r}")

    def test_classification_speed(self):
        """Classification must be <5ms."""
        inputs = [
            "continue my work", "ls -la", "fix error",
            "explain what this does", "snapshot now",
        ]
        for inp in inputs:
            t0 = time.perf_counter()
            for _ in range(100):
                classify_intent(inp)
            elapsed = (time.perf_counter() - t0) / 100
            self.assertLess(elapsed, 0.005,
                f"Classification took {elapsed*1000:.2f}ms for {inp!r}")


class TestTerminalContext(unittest.TestCase):
    """Test context builder."""

    def test_context_init(self):
        """Context engine initializes without error."""
        ctx = TerminalContext()
        self.assertIsNotNone(ctx)

    def test_workspace_returns_cwd(self):
        """Workspace should return current directory."""
        ctx = TerminalContext()
        self.assertEqual(ctx.get_workspace(), os.getcwd())

    def test_recent_files_returns_list(self):
        """Recent files should return a list."""
        ctx = TerminalContext()
        files = ctx.get_recent_files(3)
        self.assertIsInstance(files, list)
        self.assertLessEqual(len(files), 3)

    def test_full_context_has_required_keys(self):
        """Full context must have workspace and ts."""
        ctx = TerminalContext()
        full = ctx.build_full_context()
        self.assertIn("workspace", full)
        self.assertIn("ts", full)
        self.assertIn("recent_files", full)

    def test_context_caching(self):
        """Context should be cached within TTL."""
        ctx = TerminalContext()
        ctx._cache_ttl = 5.0
        c1 = ctx.build_full_context()
        c2 = ctx.build_full_context()
        self.assertEqual(c1["ts"], c2["ts"])

    def test_prompt_context_returns_string(self):
        """Prompt context should return a string."""
        ctx = TerminalContext()
        prompt = ctx.build_prompt_context()
        self.assertIsInstance(prompt, str)

    @patch('anion_super_terminal.TerminalContext.get_active_thread')
    def test_prompt_context_with_thread(self, mock_thread):
        """Prompt context includes thread when available."""
        mock_thread.return_value = {"slug": "auth-refactor"}
        ctx = TerminalContext()
        ctx._cache = {}
        ctx._cache_ts = 0
        prompt = ctx.build_prompt_context()
        self.assertIn("auth-refactor", prompt)


class TestPredictiveSuggestions(unittest.TestCase):
    """Test predictive suggestion triggers."""

    def test_init(self):
        """Suggestion engine initializes."""
        ctx = TerminalContext()
        sugg = PredictiveSuggestions(ctx)
        self.assertIsNotNone(sugg)

    def test_error_triggers_fix_suggestion(self):
        """After an error, 'Fix this error' should appear."""
        ctx = TerminalContext()
        sugg = PredictiveSuggestions(ctx)
        sugg._cooldown = 0
        result = sugg.generate(last_cmd="pytest", last_rc=1,
                               last_stderr="AssertionError")
        labels = [s["label"] for s in result]
        self.assertIn("Fix this error", labels)

    def test_test_rerun_suggestion(self):
        """After successful test, rerun should appear."""
        ctx = TerminalContext()
        sugg = PredictiveSuggestions(ctx)
        sugg._cooldown = 0
        result = sugg.generate(last_cmd="pytest test_foo.py", last_rc=0)
        triggers = [s.get("trigger") for s in result]
        self.assertIn("test_rerun", triggers)

    def test_suppression(self):
        """Suppressed suggestions return empty."""
        ctx = TerminalContext()
        sugg = PredictiveSuggestions(ctx)
        sugg.suppress()
        result = sugg.generate(last_cmd="fail", last_rc=1,
                               last_stderr="error")
        self.assertEqual(result, [])

    def test_max_suggestions_cap(self):
        """Never more than MAX_SUGGESTIONS."""
        ctx = TerminalContext()
        sugg = PredictiveSuggestions(ctx)
        sugg._cooldown = 0
        result = sugg.generate(last_cmd="pytest", last_rc=1,
                               last_stderr="error")
        self.assertLessEqual(len(result), PredictiveSuggestions.MAX_SUGGESTIONS)

    def test_confidence_ordering(self):
        """Suggestions should be ordered by confidence (descending)."""
        ctx = TerminalContext()
        sugg = PredictiveSuggestions(ctx)
        sugg._cooldown = 0
        result = sugg.generate(last_cmd="pytest", last_rc=1,
                               last_stderr="error")
        if len(result) >= 2:
            self.assertGreaterEqual(
                result[0].get("confidence", 0),
                result[1].get("confidence", 0)
            )


class TestSuperTerminalOrchestrator(unittest.TestCase):
    """Test the main SuperTerminal orchestrator."""

    def test_init(self):
        """Orchestrator initializes without error."""
        st = SuperTerminal()
        self.assertIsNotNone(st)
        self.assertIsNotNone(st.context)
        self.assertIsNotNone(st.suggestions)
        self.assertIsNotNone(st.handlers)

    def test_classify_shell(self):
        """Shell commands classify correctly."""
        st = SuperTerminal()
        intent, _ = st.classify("ls -la")
        self.assertEqual(intent, IntentType.SHELL)

    def test_classify_intent(self):
        """NL intents classify correctly."""
        st = SuperTerminal()
        intent, _ = st.classify("continue my work")
        self.assertEqual(intent, IntentType.CONTINUE)

    def test_handle_returns_dict(self):
        """Handlers return dicts with required keys."""
        st = SuperTerminal()
        for intent in [IntentType.CONTINUE, IntentType.FIX_ERROR,
                       IntentType.SNAPSHOT, IntentType.RESOURCE]:
            result = st.handle(intent, {})
            self.assertIsInstance(result, dict)
            self.assertIn("intent", result)

    def test_handle_unknown_intent(self):
        """Unknown intents return fallback."""
        st = SuperTerminal()
        result = st.handle("unknown_intent", {})
        self.assertTrue(result.get("fallback"))

    def test_record_execution(self):
        """Recording execution updates state."""
        st = SuperTerminal()
        st.record_execution("pytest", 1, "AssertionError")
        self.assertEqual(st._last_cmd, "pytest")
        self.assertEqual(st._last_rc, 1)

    def test_format_plan_output(self):
        """Plan output formatting works."""
        st = SuperTerminal()
        result = {
            "message": "Found issues",
            "plan": ["Step 1", "Step 2"],
            "needs_approval": True,
            "files": ["/tmp/test.py"],
        }
        output = st.format_plan_output(result)
        self.assertIn("Found issues", output)
        self.assertIn("Step 1", output)
        self.assertIn("Proceed", output)
        self.assertIn("/tmp/test.py", output)


class TestHandlers(unittest.TestCase):
    """Test individual intent handlers."""

    def test_continue_handler(self):
        """Continue handler returns result."""
        ctx = TerminalContext()
        h = SuperTerminalHandlers(ctx)
        result = h.handle_continue({})
        self.assertEqual(result["intent"], "continue")
        self.assertIn("message", result)

    def test_fix_error_handler(self):
        """Fix error handler returns result."""
        ctx = TerminalContext()
        h = SuperTerminalHandlers(ctx)
        result = h.handle_fix_error({})
        self.assertEqual(result["intent"], "fix_error")
        self.assertIn("message", result)

    def test_snapshot_handler(self):
        """Snapshot handler returns result."""
        ctx = TerminalContext()
        h = SuperTerminalHandlers(ctx)
        result = h.handle_snapshot({})
        self.assertEqual(result["intent"], "snapshot")
        self.assertIn("message", result)

    def test_restore_handler(self):
        """Restore handler returns result."""
        ctx = TerminalContext()
        h = SuperTerminalHandlers(ctx)
        result = h.handle_restore({})
        self.assertEqual(result["intent"], "restore")
        self.assertIn("message", result)

    def test_resource_handler(self):
        """Resource handler returns result."""
        ctx = TerminalContext()
        h = SuperTerminalHandlers(ctx)
        result = h.handle_resource({})
        self.assertEqual(result["intent"], "resource")
        self.assertIn("message", result)

    def test_clean_handler(self):
        """Clean handler returns result."""
        ctx = TerminalContext()
        h = SuperTerminalHandlers(ctx)
        result = h.handle_clean({})
        self.assertEqual(result["intent"], "clean")
        self.assertIn("message", result)

    def test_open_task_empty(self):
        """Open task with no target asks for input."""
        ctx = TerminalContext()
        h = SuperTerminalHandlers(ctx)
        result = h.handle_open_task({})
        self.assertIn("What would you like to open", result.get("message", ""))


class TestPhaseTMixin(unittest.TestCase):
    """Test the terminal integration mixin."""

    def test_apply_creates_super_terminal(self):
        """Applying mixin creates SuperTerminal on shell."""
        from anion_terminal_phaseT import PhaseTMixin

        class FakeShell:
            def banner(self): pass

        shell = FakeShell()
        PhaseTMixin.apply(shell)
        self.assertTrue(hasattr(shell, '_super_terminal'))
        self.assertTrue(shell._phaseT_enabled)

    def test_build_prompt(self):
        """Prompt builder returns string."""
        from anion_terminal_phaseT import PhaseTMixin

        class FakeShell:
            _phaseT_enabled = True
            _super_terminal = SuperTerminal()

        shell = FakeShell()
        prompt = PhaseTMixin.build_prompt(shell)
        self.assertIn("anion", prompt)

    def test_suggestion_shortcut(self):
        """Number input maps to suggestion action."""
        from anion_terminal_phaseT import PhaseTMixin

        st = SuperTerminal()
        st.record_execution("pytest", 1, "error")
        st.suggestions._cooldown = 0

        class FakeShell:
            _phaseT_enabled = True
            _super_terminal = st

        shell = FakeShell()
        result = PhaseTMixin.try_handle_suggestion(shell, "1")
        # May or may not have suggestions depending on state
        # Just verify it doesn't crash

    def test_intent_route_shell_passthrough(self):
        """Shell commands pass through intent routing."""
        from anion_terminal_phaseT import PhaseTMixin

        class FakeShell:
            _phaseT_enabled = True
            _super_terminal = SuperTerminal()

        shell = FakeShell()
        result = PhaseTMixin.try_intent_route(shell, "ls -la")
        self.assertIsNotNone(result)
        self.assertEqual(result["intent"], "shell")
        self.assertTrue(result["auto_execute"])
        self.assertEqual(result["execute"], "ls -la")

    def test_intent_route_general_nl_passthrough(self):
        """General NL passes through to existing AI."""
        from anion_terminal_phaseT import PhaseTMixin

        class FakeShell:
            _phaseT_enabled = True
            _super_terminal = SuperTerminal()

        shell = FakeShell()
        result = PhaseTMixin.try_intent_route(shell, "hello world")
        self.assertIsNone(result)

    def test_context_injection(self):
        """Context injection enriches prompt."""
        from anion_terminal_phaseT import PhaseTMixin

        class FakeShell:
            _phaseT_enabled = True
            _super_terminal = SuperTerminal()

        shell = FakeShell()
        base = "User: hello\nYour Response:"
        enriched = PhaseTMixin.inject_context_to_prompt(shell, base)
        self.assertIn("Your Response:", enriched)

    def test_post_execute(self):
        """Post-execute updates super terminal state."""
        from anion_terminal_phaseT import PhaseTMixin

        st = SuperTerminal()

        class FakeShell:
            _phaseT_enabled = True
            _super_terminal = st

        shell = FakeShell()
        PhaseTMixin.post_execute(shell, "pytest", {"returncode": 1, "stderr": "fail"})
        self.assertEqual(st._last_cmd, "pytest")
        self.assertEqual(st._last_rc, 1)


class TestHTTPBridgeExtension(unittest.TestCase):
    """Test the HTTP bridge route registration."""

    def test_register_routes(self):
        """Route registration returns handler dict."""
        from anion_terminal_phaseT import register_super_terminal_routes

        routes = register_super_terminal_routes(None)
        self.assertIn("classify", routes)
        self.assertIn("intent", routes)
        self.assertIn("suggestions", routes)
        self.assertIn("context", routes)
        self.assertIn("thread", routes)

    def test_classify_route(self):
        """Classify route returns correct structure."""
        from anion_terminal_phaseT import register_super_terminal_routes

        routes = register_super_terminal_routes(None)
        result = routes["classify"]({"text": "ls -la"})
        self.assertTrue(result["ok"])
        self.assertEqual(result["data"]["intent"], IntentType.SHELL)

    def test_intent_route_passthrough(self):
        """Shell intents pass through."""
        from anion_terminal_phaseT import register_super_terminal_routes

        routes = register_super_terminal_routes(None)
        result = routes["intent"]({"text": "git status"})
        self.assertTrue(result["ok"])
        self.assertTrue(result["data"]["passthrough"])

    def test_intent_route_handled(self):
        """Structured intents are handled."""
        from anion_terminal_phaseT import register_super_terminal_routes

        routes = register_super_terminal_routes(None)
        result = routes["intent"]({"text": "continue my work"})
        self.assertTrue(result["ok"])
        self.assertIn("intent", result["data"])

    def test_suggestions_route(self):
        """Suggestions route returns list."""
        from anion_terminal_phaseT import register_super_terminal_routes

        routes = register_super_terminal_routes(None)
        result = routes["suggestions"]({})
        self.assertTrue(result["ok"])
        self.assertIn("suggestions", result["data"])
        self.assertIsInstance(result["data"]["suggestions"], list)


class TestPerformanceConstraints(unittest.TestCase):
    """Verify Phase T performance requirements."""

    def test_shell_detection_under_1ms(self):
        """Shell detection must complete in <1ms per call."""
        inputs = ["ls -la", "git status", "python3 test.py",
                  "./run.sh", "FOO=bar cmd"]
        for inp in inputs:
            t0 = time.perf_counter()
            for _ in range(1000):
                looks_like_shell_command(inp)
            avg = (time.perf_counter() - t0) / 1000
            self.assertLess(avg, 0.001, f"{inp}: {avg*1000:.3f}ms")

    def test_classify_under_5ms(self):
        """Intent classification must complete in <5ms."""
        inputs = [
            "continue", "fix error", "snapshot now",
            "ls -la", "hello world", "clean up downloads",
        ]
        for inp in inputs:
            t0 = time.perf_counter()
            for _ in range(500):
                classify_intent(inp)
            avg = (time.perf_counter() - t0) / 500
            self.assertLess(avg, 0.005, f"{inp}: {avg*1000:.3f}ms")

    def test_context_build_under_50ms(self):
        """Context building must complete in <50ms (cached)."""
        ctx = TerminalContext()
        # Warm cache
        ctx.build_full_context()
        t0 = time.perf_counter()
        for _ in range(100):
            ctx.build_full_context()
        avg = (time.perf_counter() - t0) / 100
        self.assertLess(avg, 0.05, f"Context: {avg*1000:.3f}ms")


class TestEdgeCases(unittest.TestCase):
    """Test edge cases and robustness."""

    def test_empty_input(self):
        """Empty input returns general NL."""
        intent, _ = classify_intent("")
        self.assertEqual(intent, IntentType.GENERAL_NL)

    def test_whitespace_input(self):
        """Whitespace returns general NL."""
        intent, _ = classify_intent("   ")
        self.assertEqual(intent, IntentType.GENERAL_NL)

    def test_very_long_input(self):
        """Very long input doesn't crash."""
        long_text = "find " + "a" * 10000
        intent, _ = classify_intent(long_text)
        self.assertIsNotNone(intent)

    def test_special_characters(self):
        """Special characters don't crash classification."""
        cases = [
            "what's the error?",
            "it's broken!",
            "fix the @#$% bug",
            "résumé file",
        ]
        for text in cases:
            intent, _ = classify_intent(text)
            self.assertIsNotNone(intent)

    def test_case_insensitivity(self):
        """Intent classification is case-insensitive."""
        cases = [
            ("CONTINUE", IntentType.CONTINUE),
            ("Continue My Work", IntentType.CONTINUE),
            ("FIX ERROR", IntentType.FIX_ERROR),
            ("SNAPSHOT THIS", IntentType.SNAPSHOT),
        ]
        for text, expected in cases:
            intent, _ = classify_intent(text)
            self.assertEqual(intent, expected, f"Failed: {text!r}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
