"""test_visibility_decision_context.py — Phase VISIBILITY

Verifies that DecisionContext is the unified context object every
assistant-facing prompt is built from, and that no prompt may bypass it.
"""

from __future__ import annotations

import os
import sys
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SYSTEM_DIR = os.path.join(ROOT, "system")
if SYSTEM_DIR not in sys.path:
    sys.path.insert(0, SYSTEM_DIR)


class TestDecisionContextBuilder(unittest.TestCase):
    def test_required_keys_present(self):
        from assistant.decision_context import (
            REQUIRED_KEYS,
            DecisionContextBuilder,
        )
        ctx = DecisionContextBuilder().build("hello", {}, {})
        for key in REQUIRED_KEYS:
            self.assertIn(key, ctx, f"DecisionContext missing required key {key!r}")

    def test_truth_metadata_present(self):
        from assistant.decision_context import DecisionContextBuilder
        ctx = DecisionContextBuilder().build("hi", {}, {})
        self.assertIn("source_engine", ctx)
        self.assertIn("truth", ctx)
        self.assertIn("last_updated", ctx)
        self.assertIn("confidence", ctx)
        self.assertIn(ctx["truth"], {"real", "empty", "degraded", "unavailable"})
        self.assertEqual(ctx["source_engine"], "decision_context")

    def test_user_input_propagates(self):
        from assistant.decision_context import DecisionContextBuilder
        ctx = DecisionContextBuilder().build("explain pinned files", {}, {})
        self.assertEqual(ctx["user_input"], "explain pinned files")

    def test_compact_for_prompt_includes_thread(self):
        from assistant.decision_context import DecisionContextBuilder
        b = DecisionContextBuilder()
        ctx = b.build(
            "hello",
            {"active_goal": {"title": "Phase VISIBILITY", "next_step": "ship tests"}},
            {},
        )
        ctx["active_thread"] = {"name": "live-assistant", "summary": "voice work"}
        text = b.compact_for_prompt(ctx)
        self.assertIn("Right now:", text)
        self.assertIn("live-assistant", text)
        self.assertIn("Phase VISIBILITY", text)

    def test_compact_for_prompt_includes_pinned_files(self):
        from assistant.decision_context import DecisionContextBuilder
        b = DecisionContextBuilder()
        ctx = b.build("hi", {}, {})
        ctx["pinned_files"] = {
            "paths": ["/tmp/voice_pipeline.py", "/tmp/model_router.py"],
            "snippet": "def stream(): ...",
        }
        text = b.compact_for_prompt(ctx)
        self.assertIn("Pinned files:", text)
        self.assertIn("voice_pipeline.py", text)

    def test_assert_decision_context_rejects_none(self):
        from assistant.decision_context import assert_decision_context
        with self.assertRaises(ValueError):
            assert_decision_context(None)

    def test_assert_decision_context_rejects_missing_keys(self):
        from assistant.decision_context import assert_decision_context
        with self.assertRaises(ValueError):
            assert_decision_context({"user_input": "x"})

    def test_assert_decision_context_passes_complete_ctx(self):
        from assistant.decision_context import (
            DecisionContextBuilder,
            assert_decision_context,
        )
        ctx = DecisionContextBuilder().build("hi", {}, {})
        # Should not raise
        result = assert_decision_context(ctx)
        self.assertIs(result, ctx)


class TestPromptBuilderIntegration(unittest.TestCase):
    def test_prompt_includes_decision_context_block(self):
        from assistant.decision_context import DecisionContextBuilder
        from assistant.prompt_builder import build_enriched_prompt

        b = DecisionContextBuilder()
        ctx = b.build("explain", {}, {})
        ctx["active_thread"] = {"name": "Live Assistant Voice Layer"}
        ctx["active_goal"] = {"title": "Prepare Anion for Full Testing"}

        prompt = build_enriched_prompt(
            "explain how voice routing works",
            context={},
            memory={},
            mode="conversation",
            decision_context=ctx,
        )

        self.assertIn("Right now:", prompt["user_prompt"])
        self.assertIn("Live Assistant Voice Layer", prompt["user_prompt"])
        self.assertIn("Prepare Anion for Full Testing", prompt["user_prompt"])

    def test_prompt_works_without_decision_context(self):
        # Backwards compat: prompt builder still works without DC, but
        # higher-level callers should always pass one.
        from assistant.prompt_builder import build_enriched_prompt
        prompt = build_enriched_prompt(
            "hello",
            context={"workspace": "anion"},
            memory={},
            mode="conversation",
        )
        self.assertIn("system_prompt", prompt)
        self.assertIn("user_prompt", prompt)


if __name__ == "__main__":
    unittest.main()
