import os
import sys
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SYSTEM_DIR = os.path.join(ROOT, "system")
if SYSTEM_DIR not in sys.path:
    sys.path.insert(0, SYSTEM_DIR)

BASE = os.path.join(ROOT, "ui", "anion-shell", "src")


class TestModelHubPageUI(unittest.TestCase):
    def test_model_roles_visible(self):
        content = open(
            os.path.join(BASE, "pages", "ModelHubPage.tsx"),
            encoding="utf-8",
        ).read()
        self.assertIn("Live Assistant", content)
        self.assertIn("Local Reasoning", content)
        self.assertIn("Coding", content)


class TestModelHubHasNoFakeCounts(unittest.TestCase):
    def test_no_fake_count_string_in_ui(self):
        content = open(
            os.path.join(BASE, "pages", "ModelHubPage.tsx"),
            encoding="utf-8",
        ).read()
        self.assertNotIn(
            "261 models run optimally",
            content,
            "Model Hub must not advertise fake model counts",
        )

    def test_truth_guard_flags_fake_count(self):
        from anion_truth_guard import TruthGuard
        guard = TruthGuard()
        v = guard.detect_mock_values(
            {"banner": "261 models run optimally"}
        )
        self.assertTrue(any("fake-count" in vi["pattern"] for vi in v))


if __name__ == "__main__":
    unittest.main()
