import os
import sys
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SYSTEM_DIR = os.path.join(ROOT, "system")
if SYSTEM_DIR not in sys.path:
    sys.path.insert(0, SYSTEM_DIR)

BASE = os.path.join(ROOT, "ui", "anion-shell", "src")


class TestFeedbackUI(unittest.TestCase):
    def test_feedback_learning_visible(self):
        content = open(
            os.path.join(BASE, "components", "SuggestedActions.tsx"),
            encoding="utf-8",
        ).read()
        self.assertIn("Useful", content)
        self.assertIn("Not useful", content)
        self.assertIn("Wrong", content)
        self.assertIn("Too frequent", content)


class TestFeedbackEnginePresent(unittest.TestCase):
    def test_feedback_module_importable(self):
        try:
            from assistant import feedback  # noqa: F401
        except Exception as e:
            self.fail(f"feedback module must be importable: {e}")


if __name__ == "__main__":
    unittest.main()
