#!/usr/bin/env python3
"""
test_phaseK_context.py — Phase K Deep Context Tests

Tests the deep context engine, compression, privacy, and prompt integration.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "system"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "system", "assistant"))


class TestDeepContextEngine(unittest.TestCase):
    """Test the deep context engine."""

    def test_engine_init(self):
        from anion_deep_context import DeepContextEngine
        engine = DeepContextEngine()
        self.assertIsNotNone(engine)
        self.assertTrue(engine.settings.get("deep_context_enabled", True))

    def test_snapshot_when_disabled(self):
        from anion_deep_context import DeepContextEngine
        engine = DeepContextEngine()
        engine.settings["deep_context_enabled"] = False
        snap = engine.snapshot()
        self.assertFalse(snap.get("enabled", True))

    def test_excluded_app_detection(self):
        from anion_deep_context import DeepContextEngine
        engine = DeepContextEngine()
        self.assertTrue(engine._is_excluded_app("KeePassXC"))
        self.assertTrue(engine._is_excluded_app("1password"))
        self.assertTrue(engine._is_excluded_app("Bitwarden"))
        self.assertFalse(engine._is_excluded_app("Code"))
        self.assertFalse(engine._is_excluded_app("Firefox"))

    def test_context_card_empty(self):
        from anion_deep_context import DeepContextEngine
        engine = DeepContextEngine()
        card = engine.build_context_card()
        self.assertIn("deep_context_available", card)

    def test_prompt_context_empty(self):
        from anion_deep_context import DeepContextEngine
        engine = DeepContextEngine()
        prompt = engine.get_prompt_context()
        # Without AT-SPI, should be empty
        self.assertIsInstance(prompt, str)


class TestContextCompression(unittest.TestCase):
    """Test context compression."""

    def test_compress_empty(self):
        from anion_deep_context import compress_deep_context
        result = compress_deep_context({})
        self.assertEqual(result["confidence"], 0.0)

    def test_compress_with_atspi(self):
        from anion_deep_context import compress_deep_context
        raw = {
            "atspi": {
                "app": "Code",
                "visible_text_excerpt": "def hello():\n    print('world')\n    return True",
                "selected_text": "print('world')",
                "confidence": 0.8,
            },
            "ocr": {},
        }
        result = compress_deep_context(raw)
        self.assertGreater(result["confidence"], 0)
        self.assertIn("Code", result["app_context"])
        self.assertIn("print", result["selected_text_summary"])

    def test_compress_with_error(self):
        from anion_deep_context import compress_deep_context
        raw = {
            "atspi": {
                "app": "Terminal",
                "visible_text_excerpt": "Traceback (most recent call last):\n  File 'test.py', line 5\nAssertionError: expected True",
                "confidence": 0.85,
            },
            "ocr": {},
        }
        result = compress_deep_context(raw)
        self.assertIn("error", result["current_visible_task"].lower())

    def test_compress_truncates_long_text(self):
        from anion_deep_context import compress_deep_context
        raw = {
            "atspi": {
                "app": "Editor",
                "selected_text": "x" * 200,
                "confidence": 0.7,
            },
            "ocr": {},
        }
        result = compress_deep_context(raw)
        self.assertTrue(len(result["selected_text_summary"]) <= 105)


class TestDeepContextIntentClassification(unittest.TestCase):
    """Test deep context intent classification."""

    def test_classify_screen_summary(self):
        from assistant.request_router import classify_request, RequestClass
        cls, sub, _ = classify_request("what do you see on my screen")
        self.assertEqual(cls, RequestClass.DEEP_CONTEXT_QUERY)
        self.assertEqual(sub, "screen_summary")

    def test_classify_selected_text(self):
        from assistant.request_router import classify_request, RequestClass
        cls, sub, _ = classify_request("what text is highlighted")
        self.assertEqual(cls, RequestClass.DEEP_CONTEXT_QUERY)
        self.assertEqual(sub, "selected_text")

    def test_classify_visible_error(self):
        from assistant.request_router import classify_request, RequestClass
        cls, sub, _ = classify_request("what is this error")
        self.assertEqual(cls, RequestClass.DEEP_CONTEXT_QUERY)
        self.assertEqual(sub, "visible_error")


class TestDeepContextSettings(unittest.TestCase):
    """Test settings loading and saving."""

    def test_default_settings(self):
        from anion_deep_context import load_deep_context_settings
        settings = load_deep_context_settings()
        self.assertTrue(settings["deep_context_enabled"])
        self.assertTrue(settings["accessibility_text_enabled"])
        self.assertFalse(settings["ocr_enabled"])
        self.assertIn("keepassxc", settings["excluded_apps"])


class TestPromptBuilderDeepContext(unittest.TestCase):
    """Test prompt builder deep context integration."""

    def test_format_deep_context_block_empty(self):
        from assistant.prompt_builder import _format_deep_context_block
        result = _format_deep_context_block({})
        self.assertEqual(result, "")

    def test_format_deep_context_block_with_data(self):
        from assistant.prompt_builder import _format_deep_context_block
        context = {
            "deep_context": {
                "deep_context_available": True,
                "visible_task": "Terminal showing: ImportError: No module named 'foo'",
                "selected_text": "import foo",
                "app": "Terminal",
            }
        }
        result = _format_deep_context_block(context)
        self.assertIn("[Deep context]", result)
        self.assertIn("Visible:", result)
        self.assertIn("Selected:", result)

    def test_format_deep_context_block_not_available(self):
        from assistant.prompt_builder import _format_deep_context_block
        context = {
            "deep_context": {
                "deep_context_available": False,
            }
        }
        result = _format_deep_context_block(context)
        self.assertEqual(result, "")


if __name__ == "__main__":
    unittest.main()
