import os
import sys
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SYSTEM_DIR = os.path.join(ROOT, "system")
if SYSTEM_DIR not in sys.path:
    sys.path.insert(0, SYSTEM_DIR)

BASE = os.path.join(ROOT, "ui", "anion-shell", "src")


class TestNeuralCanvasUI(unittest.TestCase):
    def test_brain_shows_real_activity(self):
        content = open(
            os.path.join(BASE, "components", "NeuralCanvas.tsx"),
            encoding="utf-8",
        ).read()
        self.assertIn("Last pulse", content)
        self.assertIn("real pulses", content.lower())

    def test_no_manual_pulse_test_in_production_ui(self):
        content = open(
            os.path.join(BASE, "components", "NeuralCanvas.tsx"),
            encoding="utf-8",
        ).read()
        # If it contains "Manual Pulse Test" wording, it must be guarded
        # behind a developer/demo mode check.
        if "Manual Pulse" in content:
            self.assertTrue(
                "developer" in content.lower() or "demo" in content.lower(),
                "Manual Pulse must be gated behind developer/demo mode",
            )


class TestBrainStateGuardedAgainstFakePulses(unittest.TestCase):
    def test_truth_guard_blocks_manual_pulse_test_string(self):
        from anion_truth_guard import TruthGuard
        guard = TruthGuard()
        violations = guard.detect_mock_values(
            {"pulses": [{"label": "Manual pulse test"}]}
        )
        self.assertTrue(
            any(v["pattern"] == "manual pulse test" for v in violations)
        )


if __name__ == "__main__":
    unittest.main()
