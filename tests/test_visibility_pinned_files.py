"""test_visibility_pinned_files.py — Phase VISIBILITY

Verifies pinned-file API + DecisionContext integration.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SYSTEM_DIR = os.path.join(ROOT, "system")
if SYSTEM_DIR not in sys.path:
    sys.path.insert(0, SYSTEM_DIR)


class TestPinnedFilesAPI(unittest.TestCase):
    def setUp(self):
        from assistant import pinned_files as pf

        # Redirect pin store to a temp file so tests don't touch ~/.anion
        self._tmp_dir = tempfile.mkdtemp(prefix="anion_pin_test_")
        pf._PIN_PATH = os.path.join(self._tmp_dir, "pinned_files.json")  # type: ignore[attr-defined]
        pf.clear_pinned_files()
        self._pf = pf

    def tearDown(self):
        try:
            self._pf.clear_pinned_files()
        except Exception:
            pass

    def test_pin_unpin_roundtrip(self):
        pf = self._pf
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as fh:
            fh.write("def stream(): pass\n")
            path = fh.name
        try:
            pf.pin_file(path)
            self.assertIn(os.path.abspath(path), pf.list_pinned_files())
            pf.unpin_file(path)
            self.assertNotIn(os.path.abspath(path), pf.list_pinned_files())
        finally:
            os.unlink(path)

    def test_pin_idempotent(self):
        pf = self._pf
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as fh:
            fh.write("x = 1\n")
            path = fh.name
        try:
            pf.pin_file(path)
            pf.pin_file(path)
            pf.pin_file(path)
            self.assertEqual(
                pf.list_pinned_files().count(os.path.abspath(path)), 1
            )
        finally:
            os.unlink(path)

    def test_build_pinned_file_context_returns_snippets(self):
        pf = self._pf
        with tempfile.NamedTemporaryFile(
            "w", suffix=".txt", delete=False
        ) as fh:
            fh.write("hello world this is the pinned file\n")
            path = fh.name
        try:
            pf.pin_file(path)
            snippet = pf.build_pinned_file_context("hello", pf.list_pinned_files())
            self.assertIn("hello world", snippet)
            self.assertIn(os.path.basename(path), snippet)
        finally:
            os.unlink(path)

    def test_chunk_text_handles_large_file(self):
        from assistant.pinned_files import chunk_text
        text = "A" * 12000
        chunks = chunk_text(text, chunk_size=4000, overlap=500)
        self.assertGreaterEqual(len(chunks), 3)
        for c in chunks:
            self.assertLessEqual(len(c), 4000)

    def test_tfidf_ranks_relevant_chunks_higher(self):
        from assistant.pinned_files import compute_tfidf_scores
        scores = compute_tfidf_scores(
            "voice routing",
            [
                "this is unrelated",
                "voice pipeline handles routing carefully",
                "voice voice voice routing routing routing",
            ],
        )
        self.assertEqual(len(scores), 3)
        self.assertGreater(scores[1], scores[0])
        self.assertGreater(scores[2], scores[1])


class TestPinnedFilesEnterDecisionContext(unittest.TestCase):
    def setUp(self):
        from assistant import pinned_files as pf

        self._tmp_dir = tempfile.mkdtemp(prefix="anion_pin_dc_")
        pf._PIN_PATH = os.path.join(self._tmp_dir, "pinned_files.json")  # type: ignore[attr-defined]
        pf.clear_pinned_files()
        self._pf = pf

    def tearDown(self):
        try:
            self._pf.clear_pinned_files()
        except Exception:
            pass

    def test_pinned_files_enter_decision_context(self):
        pf = self._pf
        from assistant.decision_context import DecisionContextBuilder

        with tempfile.NamedTemporaryFile(
            "w", suffix=".py", delete=False
        ) as fh:
            fh.write("def voice_pipeline(): pass\n")
            path = fh.name

        try:
            pf.pin_file(path)
            providers = {
                "pinned_files_provider": pf.list_pinned_files,
                "pinned_files_builder": pf.build_pinned_file_context,
            }
            ctx = DecisionContextBuilder(providers).build("voice", {}, {})
            self.assertIn("pinned_files", ctx)
            self.assertEqual(
                len(ctx["pinned_files"]["paths"]),
                1,
                "Pinned file path should appear in DecisionContext",
            )
            self.assertIn("voice_pipeline", ctx["pinned_files"]["snippet"])
        finally:
            os.unlink(path)

    def test_pinned_files_appear_in_prompt(self):
        pf = self._pf
        from assistant.decision_context import DecisionContextBuilder
        from assistant.prompt_builder import build_enriched_prompt

        with tempfile.NamedTemporaryFile(
            "w", suffix=".py", delete=False
        ) as fh:
            fh.write("def model_router(): pass\n")
            path = fh.name

        try:
            pf.pin_file(path)
            providers = {
                "pinned_files_provider": pf.list_pinned_files,
                "pinned_files_builder": pf.build_pinned_file_context,
            }
            ctx = DecisionContextBuilder(providers).build("router", {}, {})
            prompt = build_enriched_prompt(
                "explain the router",
                context={},
                memory={},
                mode="conversation",
                decision_context=ctx,
            )
            self.assertIn("Pinned files:", prompt["user_prompt"])
            self.assertIn(os.path.basename(path), prompt["user_prompt"])
        finally:
            os.unlink(path)


if __name__ == "__main__":
    unittest.main()
