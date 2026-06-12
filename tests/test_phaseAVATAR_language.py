import unittest

from system.assistant.language_engine import LanguageEngine


class TestPhaseAVATARLanguage(unittest.TestCase):
    def setUp(self):
        self.engine = LanguageEngine()

    def test_script_detection(self):
        # Hindi Devanagari
        res = self.engine.detect_language("नमस्ते आप कैसे हैं?")
        self.assertEqual(res["detected_code"], "hi")
        self.assertGreater(res["confidence"], 0.9)

        # Spanish keyword
        res2 = self.engine.detect_language("Hola como estas")
        self.assertEqual(res2["detected_code"], "es")

    def test_explicit_switch(self):
        res = self.engine.detect_language("Talk to me in Spanish")
        self.assertEqual(res["detected_code"], "es")
        self.assertEqual(res["method"], "explicit_switch")

    def test_set_language(self):
        self.engine.set_user_language("fr")
        self.assertEqual(self.engine.get_session_language(), "fr")

    def test_prompt_context(self):
        ctx = self.engine.build_multilingual_prompt_context("hi")
        self.assertEqual(ctx["response_language_code"], "hi")
        self.assertIn("Hindi", ctx["instruction"])

if __name__ == '__main__':
    unittest.main()
