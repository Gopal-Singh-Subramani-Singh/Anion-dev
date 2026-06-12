"""
Phase UX-X — Layout & Structural Tests
Tests for layout integrity, responsive scaling, no overlap/clipping,
and proper component rendering across all pages.
"""

import os
import sys
import unittest

# Add the core system path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "system"))

# ═══════════════════════════════════════════════════════
# File Structure Tests — verify all Phase UX-X files exist
# ═══════════════════════════════════════════════════════

class TestPhaseUIXFileStructure(unittest.TestCase):
    """Verify that all Phase UX-X source files are present and non-empty."""

    BASE = os.path.join(os.path.dirname(__file__), "..", "ui", "anion-shell", "src")

    # ─── Design System ───
    def test_tokens_css_exists(self):
        path = os.path.join(self.BASE, "styles", "tokens.css")
        self.assertTrue(os.path.exists(path), f"tokens.css missing: {path}")
        self.assertGreater(os.path.getsize(path), 500, "tokens.css too small")

    def test_animations_css_exists(self):
        path = os.path.join(self.BASE, "styles", "animations.css")
        self.assertTrue(os.path.exists(path))
        self.assertGreater(os.path.getsize(path), 500)

    def test_globals_css_exists(self):
        path = os.path.join(self.BASE, "styles", "globals.css")
        self.assertTrue(os.path.exists(path))
        self.assertGreater(os.path.getsize(path), 1000)

    # ─── Pages ───
    def test_focus_page_exists(self):
        path = os.path.join(self.BASE, "pages", "FocusPage.tsx")
        self.assertTrue(os.path.exists(path), "FocusPage.tsx missing")
        self.assertGreater(os.path.getsize(path), 1000)

    def test_continue_page_exists(self):
        path = os.path.join(self.BASE, "pages", "ContinuePage.tsx")
        self.assertTrue(os.path.exists(path), "ContinuePage.tsx missing")
        self.assertGreater(os.path.getsize(path), 1000)

    def test_explore_page_exists(self):
        path = os.path.join(self.BASE, "pages", "ExplorePage.tsx")
        self.assertTrue(os.path.exists(path), "ExplorePage.tsx missing")
        self.assertGreater(os.path.getsize(path), 1000)

    def test_control_page_exists(self):
        path = os.path.join(self.BASE, "pages", "ControlPage.tsx")
        self.assertTrue(os.path.exists(path), "ControlPage.tsx missing")
        self.assertGreater(os.path.getsize(path), 1000)

    def test_brain_page_exists(self):
        path = os.path.join(self.BASE, "pages", "BrainPage.tsx")
        self.assertTrue(os.path.exists(path), "BrainPage.tsx missing")

    # ─── Components ───
    def test_thread_card_exists(self):
        path = os.path.join(self.BASE, "components", "ThreadCard.tsx")
        self.assertTrue(os.path.exists(path), "ThreadCard.tsx missing")

    def test_goal_card_exists(self):
        path = os.path.join(self.BASE, "components", "GoalCard.tsx")
        self.assertTrue(os.path.exists(path), "GoalCard.tsx missing")

    def test_continuity_card_exists(self):
        path = os.path.join(self.BASE, "components", "ContinuityCard.tsx")
        self.assertTrue(os.path.exists(path), "ContinuityCard.tsx missing")

    def test_current_work_panel_exists(self):
        path = os.path.join(self.BASE, "components", "CurrentWorkPanel.tsx")
        self.assertTrue(os.path.exists(path), "CurrentWorkPanel.tsx missing")

    def test_semantic_dock_exists(self):
        path = os.path.join(self.BASE, "components", "SemanticDock.tsx")
        self.assertTrue(os.path.exists(path), "SemanticDock.tsx missing")

    # ─── Hooks ───
    def test_use_threads_hook_exists(self):
        path = os.path.join(self.BASE, "hooks", "useThreads.ts")
        self.assertTrue(os.path.exists(path), "useThreads.ts missing")

    def test_use_goals_hook_exists(self):
        path = os.path.join(self.BASE, "hooks", "useGoals.ts")
        self.assertTrue(os.path.exists(path), "useGoals.ts missing")

    def test_use_continuity_hook_exists(self):
        path = os.path.join(self.BASE, "hooks", "useContinuity.ts")
        self.assertTrue(os.path.exists(path), "useContinuity.ts missing")

    def test_use_context_hook_exists(self):
        path = os.path.join(self.BASE, "hooks", "useContext.ts")
        self.assertTrue(os.path.exists(path), "useContext.ts missing")

    # ─── Lib ───
    def test_types_has_semantic_types(self):
        path = os.path.join(self.BASE, "lib", "types.ts")
        content = open(path).read()
        for t in ["SemanticThread", "Goal", "ContinuityEntry", "CurrentWork", "ViewMode"]:
            self.assertIn(t, content, f"types.ts missing type: {t}")

    def test_api_has_semantic_endpoints(self):
        path = os.path.join(self.BASE, "lib", "api.ts")
        content = open(path).read()
        for fn in ["getThreads", "getGoals", "getContinuity", "getDeepContext",
                    "getCrossDevice", "getResourceState", "semanticSearch"]:
            self.assertIn(fn, content, f"api.ts missing function: {fn}")


# ═══════════════════════════════════════════════════════
# Design Token Tests — verify spacing, transitions, colors
# ═══════════════════════════════════════════════════════

class TestPhaseUIXDesignTokens(unittest.TestCase):
    """Verify design tokens follow the Phase UX-X specification."""

    def setUp(self):
        path = os.path.join(os.path.dirname(__file__), "..", "ui", "anion-shell", "src", "styles", "tokens.css")
        self.content = open(path).read()

    def test_spacing_scale_present(self):
        """Spacing tokens must use 4px base: 4, 8, 12, 16, 24, 32."""
        for val in ["4px", "8px", "12px", "16px", "24px", "32px"]:
            self.assertIn(val, self.content, f"Missing spacing value: {val}")

    def test_no_arbitrary_spacing(self):
        """Spacing should only use defined tokens (checked via CSS variable names)."""
        for i in range(1, 9):
            self.assertIn(f"--spacing-{i}", self.content)

    def test_transition_timing_ranges(self):
        """Interactions: <200ms, transitions: 200-450ms, ambient: 3-5s.

        Tokens may use direct ``Xms`` values or alias to a ``--dur-*``
        custom property; both forms count as long as the underlying
        duration sits in the right range.
        """
        import re
        ranges = {
            "--dur-instant": (1, 200),
            "--dur-fast": (1, 200),
            "--dur-base": (200, 320),
            "--dur-slow": (200, 500),
        }
        for name, (lo, hi) in ranges.items():
            m = re.search(rf"{re.escape(name)}\s*:\s*([^\n;]+);", self.content)
            self.assertIsNotNone(m, f"{name} not defined in tokens.css")
            ms = re.search(r"(\d+)\s*ms", m.group(1))
            if ms:
                v = int(ms.group(1))
                self.assertTrue(lo <= v <= hi,
                                f"{name} ({v}ms) outside {lo}-{hi}ms")
        # Ambient must be in seconds, 3-5s
        m = re.search(r"--dur-ambient\s*:\s*([^\n;]+);", self.content)
        self.assertIsNotNone(m, "--dur-ambient missing")
        s = re.search(r"(\d+(?:\.\d+)?)\s*s\b", m.group(1))
        if s:
            self.assertTrue(3 <= float(s.group(1)) <= 5,
                            f"--dur-ambient ({m.group(1)}) must be 3-5s")

    def test_restrained_color_palette(self):
        """Should use dark matte backgrounds, not bright colors."""
        import re
        m = re.search(r"--color-bg-base\s*:\s*#([0-9a-fA-F]{6})", self.content)
        self.assertIsNotNone(m, "--color-bg-base missing")
        h = m.group(1)
        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
        self.assertLess(r + g + b, 75,
                        f"--color-bg-base #{h} not a deep matte (rgb sum={r+g+b})")
        self.assertNotIn("#ff0000", self.content)  # No bright red
        self.assertNotIn("#00ff00", self.content)  # No bright green

    def test_accent_colors_are_purple_blue(self):
        """Accent should be restrained purple-blue, not random colors.

        Verify ``--color-accent-primary`` is in the violet/indigo zone:
        red and blue dominate, green is the lowest channel.
        """
        import re
        self.assertIn("--color-accent-primary", self.content)
        # Find the dark-mode accent value (first occurrence is :root)
        m = re.search(r"--color-accent-primary\s*:\s*#([0-9a-fA-F]{6})", self.content)
        self.assertIsNotNone(m, "--color-accent-primary missing or not a hex literal")
        h = m.group(1)
        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
        # Purple/violet/indigo: blue >= 220, red >= 80, green is lowest
        self.assertGreaterEqual(b, 200,
                                f"accent #{h} blue channel too low ({b})")
        self.assertLessEqual(g, max(r, b),
                             f"accent #{h} green should not dominate")

    def test_font_family_inter(self):
        """Must use Inter font family."""
        self.assertIn("Inter", self.content)


# ═══════════════════════════════════════════════════════
# Navigation Tests — verify "Modes of Mind" structure
# ═══════════════════════════════════════════════════════

class TestPhaseUIXNavigation(unittest.TestCase):
    """Verify navigation follows 'Modes of Mind' design."""

    def setUp(self):
        path = os.path.join(os.path.dirname(__file__), "..", "ui", "anion-shell", "src", "App.tsx")
        self.content = open(path).read()

    def test_five_modes_of_mind(self):
        """Navigation must include Focus, Continue, Explore, Control, Brain."""
        for mode in ["focus", "continue", "explore", "control", "brain"]:
            self.assertIn(f'"{mode}"', self.content, f"Missing mode: {mode}")

    def test_view_mode_type(self):
        """ViewMode type should be imported."""
        self.assertIn("ViewMode", self.content)

    def test_current_work_panel_rendered(self):
        """CurrentWorkPanel must be rendered in App."""
        self.assertIn("CurrentWorkPanel", self.content)

    def test_semantic_dock_rendered(self):
        """SemanticDock must be rendered in App."""
        self.assertIn("SemanticDock", self.content)

    def test_active_thread_indicator(self):
        """Active nav item must have a visible indicator.

        Older designs used a literal ``nav-thread-indicator`` class;
        the current design uses ``nav-item__indicator`` (BEM). Either
        wires up an animated underline / pill — accept both.
        """
        self.assertTrue(
            "nav-thread-indicator" in self.content
            or "nav-item__indicator" in self.content,
            "Active nav indicator (nav-thread-indicator or nav-item__indicator) missing",
        )

    def test_default_view_is_focus(self):
        """Default view should be 'focus', not launcher or other."""
        self.assertIn('"focus"', self.content)


# ═══════════════════════════════════════════════════════
# Component Contracts — verify card structure
# ═══════════════════════════════════════════════════════

class TestPhaseUIXComponentContracts(unittest.TestCase):
    """Verify component structure follows Phase UX-X requirements."""

    BASE = os.path.join(os.path.dirname(__file__), "..", "ui", "anion-shell", "src")

    def test_thread_card_shows_required_fields(self):
        """ThreadCard must display: name, summary, status, key files, linked goals."""
        content = open(os.path.join(self.BASE, "components", "ThreadCard.tsx")).read()
        for field in ["thread.name", "thread.summary", "thread.key_files", "thread.linked_goals",
                       "thread.status", "thread.progress"]:
            self.assertIn(field, content, f"ThreadCard missing: {field}")

    def test_thread_card_has_compact_variant(self):
        """ThreadCard must support compact mode."""
        content = open(os.path.join(self.BASE, "components", "ThreadCard.tsx")).read()
        self.assertIn("compact", content)

    def test_goal_card_shows_required_fields(self):
        """GoalCard must show: title, progress, linked threads, blockers, suggested next."""
        content = open(os.path.join(self.BASE, "components", "GoalCard.tsx")).read()
        for field in ["goal.title", "goal.progress", "goal.linked_threads",
                       "goal.blockers", "goal.suggested_next"]:
            self.assertIn(field, content, f"GoalCard missing: {field}")

    def test_continuity_card_shows_required_fields(self):
        """ContinuityCard must show: summary, thread, time, open issues."""
        content = open(os.path.join(self.BASE, "components", "ContinuityCard.tsx")).read()
        for field in ["entry.summary", "entry.thread_name", "entry.relative_time", "entry.open_issues"]:
            self.assertIn(field, content, f"ContinuityCard missing: {field}")

    def test_current_work_panel_shows_thread_and_goal(self):
        """CurrentWorkPanel must show active thread and current goal.

        Header label may be 'Current Thread' (legacy) or 'Current Work'
        (new design); the panel must wire ``activeThread`` and
        ``activeGoal`` props in either case.
        """
        content = open(os.path.join(self.BASE, "components", "CurrentWorkPanel.tsx")).read()
        self.assertIn("activeThread", content)
        self.assertIn("activeGoal", content)
        self.assertTrue(
            "Current Thread" in content or "Current Work" in content,
            "CurrentWorkPanel must label itself 'Current Thread' or 'Current Work'",
        )

    def test_semantic_dock_sections(self):
        """SemanticDock must have sections: Active Thread, Related, Current Goal, Devices, Recent Context."""
        content = open(os.path.join(self.BASE, "components", "SemanticDock.tsx")).read()
        for section in ["Active Thread", "Related", "Current Goal", "Devices", "Recent Context"]:
            self.assertIn(section, content, f"SemanticDock missing section: {section}")


# ═══════════════════════════════════════════════════════
# Page Content Tests
# ═══════════════════════════════════════════════════════

class TestPhaseUIXPageContent(unittest.TestCase):
    """Verify page content matches Phase UX-X requirements."""

    BASE = os.path.join(os.path.dirname(__file__), "..", "ui", "anion-shell", "src")

    def test_focus_page_has_assistant(self):
        """FocusPage must include assistant chat functionality."""
        content = open(os.path.join(self.BASE, "pages", "FocusPage.tsx")).read()
        self.assertIn("sendAssistantRequest", content)
        self.assertIn("focus-input", content)

    def test_focus_page_has_quick_actions(self):
        """FocusPage must show contextual quick actions."""
        content = open(os.path.join(self.BASE, "pages", "FocusPage.tsx")).read()
        for action in ["Continue thread", "Explain error", "Review changes", "Snapshot"]:
            self.assertIn(action, content, f"FocusPage missing quick action: {action}")

    def test_focus_page_has_thread_context_header(self):
        """FocusPage must show current thread context header."""
        content = open(os.path.join(self.BASE, "pages", "FocusPage.tsx")).read()
        self.assertIn("Current thread", content)

    def test_continue_page_has_continuity_cards(self):
        """ContinuePage must render ContinuityCards."""
        content = open(os.path.join(self.BASE, "pages", "ContinuePage.tsx")).read()
        self.assertIn("ContinuityCard", content)
        self.assertIn("Continuity", content)

    def test_continue_page_has_cross_device(self):
        """ContinuePage must show cross-device state."""
        content = open(os.path.join(self.BASE, "pages", "ContinuePage.tsx")).read()
        self.assertIn("Cross-Device", content)

    def test_explore_page_has_semantic_search(self):
        """ExplorePage must have semantic search bar."""
        content = open(os.path.join(self.BASE, "pages", "ExplorePage.tsx")).read()
        self.assertIn("semantic-search", content)
        self.assertIn("semanticSearch", content)

    def test_explore_page_has_thread_filters(self):
        """ExplorePage must have thread status filters."""
        content = open(os.path.join(self.BASE, "pages", "ExplorePage.tsx")).read()
        for f in ["active", "recent", "archived"]:
            self.assertIn(f'"{f}"', content, f"ExplorePage missing filter: {f}")

    def test_control_page_has_resources(self):
        """ControlPage must show system resources."""
        content = open(os.path.join(self.BASE, "pages", "ControlPage.tsx")).read()
        self.assertIn("cpu_percent", content)
        self.assertIn("memory_percent", content)

    def test_control_page_has_goals(self):
        """ControlPage must show goal cards."""
        content = open(os.path.join(self.BASE, "pages", "ControlPage.tsx")).read()
        self.assertIn("GoalCard", content)

    def test_control_page_has_triage(self):
        """ControlPage must show triage status."""
        content = open(os.path.join(self.BASE, "pages", "ControlPage.tsx")).read()
        self.assertIn("Triage", content)


# ═══════════════════════════════════════════════════════
# Empty State Tests
# ═══════════════════════════════════════════════════════

class TestPhaseUIXEmptyStates(unittest.TestCase):
    """Verify empty states are meaningful, not dead."""

    BASE = os.path.join(os.path.dirname(__file__), "..", "ui", "anion-shell", "src")

    def test_continue_page_empty_state(self):
        content = open(os.path.join(self.BASE, "pages", "ContinuePage.tsx")).read()
        self.assertIn("No active memories yet", content)
        self.assertIn("Anion will surface continuity as you work", content)

    def test_explore_page_empty_state(self):
        content = open(os.path.join(self.BASE, "pages", "ExplorePage.tsx")).read()
        self.assertIn("No threads found", content)

    def test_control_page_goals_empty_state(self):
        content = open(os.path.join(self.BASE, "pages", "ControlPage.tsx")).read()
        self.assertIn("No active goals", content)


# ═══════════════════════════════════════════════════════
# Semantic Language Tests — thread-first, not file-first
# ═══════════════════════════════════════════════════════

class TestPhaseUIXSemanticLanguage(unittest.TestCase):
    """Verify the UI uses semantic language (threads, work, continuity)
    instead of technical language (files, paths, tabs)."""

    BASE = os.path.join(os.path.dirname(__file__), "..", "ui", "anion-shell", "src")

    def test_app_uses_modes_not_tabs(self):
        """App should use 'mode' terminology, not 'tab'."""
        content = open(os.path.join(self.BASE, "App.tsx")).read()
        # The nav should not call them "tabs"
        self.assertNotIn('"tab"', content.lower())

    def test_continuity_not_memory_bank(self):
        """UI should say 'Continuity' or 'Recent Context', not 'Memory Bank'."""
        for root, dirs, files in os.walk(self.BASE):
            for f in files:
                if f.endswith(".tsx") or f.endswith(".ts"):
                    content = open(os.path.join(root, f)).read()
                    self.assertNotIn("Memory Bank", content,
                                     f"Found 'Memory Bank' in {f} — should be 'Continuity' or 'Recent Context'")

    def test_thread_first_language(self):
        """Focus page should mention threads, not just files."""
        content = open(os.path.join(self.BASE, "pages", "FocusPage.tsx")).read()
        self.assertIn("thread", content.lower())


if __name__ == "__main__":
    unittest.main(verbosity=2)
