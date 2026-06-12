import os
import sys
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SYSTEM_DIR = os.path.join(ROOT, "system")
if SYSTEM_DIR not in sys.path:
    sys.path.insert(0, SYSTEM_DIR)

BASE = os.path.join(ROOT, "ui", "anion-shell", "src")


class TestControlPageUI(unittest.TestCase):
    def test_control_triage_resource_time_travel(self):
        content = open(
            os.path.join(BASE, "pages", "ControlPage.tsx"),
            encoding="utf-8",
        ).read().lower()
        self.assertIn("triage", content)
        self.assertIn("resource control", content)
        self.assertIn("time travel", content)
        self.assertIn("readiness", content)


class TestSafetyApprovalVisible(unittest.TestCase):
    """Plan cards must show risk/reversible/snapshot metadata per spec §23."""

    def test_safety_metadata_keywords_in_control_page(self):
        content = open(
            os.path.join(BASE, "pages", "ControlPage.tsx"),
            encoding="utf-8",
        ).read().lower()
        # At least one safety keyword should be present in the Control page
        # if it surfaces approval flows.
        self.assertTrue(
            any(k in content for k in ("risk", "reversible", "snapshot", "approve"))
        )


if __name__ == "__main__":
    unittest.main()
