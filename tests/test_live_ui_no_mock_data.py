#!/usr/bin/env python3
"""
test_live_ui_no_mock_data.py — Phase LIVE-UI: No Mock Data Verification

Scans all frontend source files to ensure no static/demo/mock data
remains in the production codebase.
"""

import os
import unittest

UI_SRC = os.path.join(os.path.dirname(__file__), "..", "ui", "anion-shell", "src")


class TestNoMockDataInFrontend(unittest.TestCase):
    """Scan all frontend files for mock data patterns."""

    FORBIDDEN_PATTERNS = [
        "MOCK_MODELS",
        "getDemoThreads",
        "getDemoGoals",
        "getDemoContinuity",
        "getDemoContext",
        "getDemoCrossDevice",
        "getDemoResources",
        "getDemoWorkspace",
        "generateDemoBrainState",
        "Contract test goal",
        "Contract planner test goal",
        '"Unknown Thread"',  # Should never be a hardcoded default display
    ]

    def _scan_files(self, pattern: str) -> list:
        """Find all .ts/.tsx files containing the pattern."""
        matches = []
        for root, _, files in os.walk(UI_SRC):
            for f in files:
                if f.endswith((".ts", ".tsx")):
                    path = os.path.join(root, f)
                    try:
                        with open(path) as fh:
                            content = fh.read()
                        if pattern in content:
                            matches.append(path)
                    except Exception:
                        pass
        return matches

    def test_no_mock_models(self):
        matches = self._scan_files("MOCK_MODELS")
        self.assertEqual(matches, [], f"MOCK_MODELS found in: {matches}")

    def test_no_demo_functions(self):
        for pattern in self.FORBIDDEN_PATTERNS:
            if pattern.startswith("getDemo") or pattern == "generateDemoBrainState":
                matches = self._scan_files(pattern)
                self.assertEqual(matches, [], f"'{pattern}' found in: {matches}")

    def test_no_unknown_thread_hardcoded(self):
        """The string 'Unknown Thread' should not appear as a default name."""
        matches = self._scan_files('"Unknown Thread"')
        self.assertEqual(matches, [],
                         f"Hardcoded 'Unknown Thread' found in: {matches}")

    def test_no_test_goal_in_ui(self):
        """Test goal patterns should not appear in frontend code."""
        for pattern in ["Contract test goal", "Contract planner test goal"]:
            matches = self._scan_files(pattern)
            self.assertEqual(matches, [], f"'{pattern}' found in: {matches}")

    def test_api_ts_has_no_demo_fallbacks(self):
        """api.ts should not import or export any demo/mock functions.

        ``API_BASE`` is now a legitimate exported constant for
        VITE_API_BASE override; the historical bug was unbound
        references to a missing API_BASE symbol, not the symbol's
        existence. We only assert that no demo-data scaffolding leaks
        back into the production frontend.
        """
        api_path = os.path.join(UI_SRC, "lib", "api.ts")
        if os.path.exists(api_path):
            with open(api_path) as f:
                content = f.read()
            # Should not have any function starting with getDemo
            self.assertNotIn("function getDemo", content)
            # If API_BASE is exported it MUST be defined (not just
            # referenced) — we accept either a const declaration or
            # a fully-qualified env override.
            if "API_BASE" in content:
                self.assertTrue(
                    "export const API_BASE" in content
                    or "const API_BASE" in content,
                    "API_BASE referenced but never defined in api.ts",
                )


class TestEmptyStatesExist(unittest.TestCase):
    """Verify that proper empty state messages exist in the UI."""

    REQUIRED_EMPTY_STATES = [
        ("No semantic threads yet", "ExplorePage.tsx"),
        ("No continuity yet", "ContinuePage.tsx"),
        ("No active goals", "ControlPage.tsx"),
    ]

    def test_empty_states_present(self):
        """Each page should have a proper empty state message."""
        for message, filename in self.REQUIRED_EMPTY_STATES:
            found = False
            for root, _, files in os.walk(UI_SRC):
                if filename in files:
                    path = os.path.join(root, filename)
                    with open(path) as f:
                        if message in f.read():
                            found = True
                            break
            self.assertTrue(found, f"Missing empty state '{message}' in {filename}")


if __name__ == "__main__":
    unittest.main()
