"""
Phase UX-X — Semantic UX Tests
Tests that verify semantic thread-first UX,
thread/goal integration, assistant thread awareness,
current work visibility, and continuity rendering.
"""

import unittest
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "system"))

BASE = os.path.join(os.path.dirname(__file__), "..", "ui", "anion-shell", "src")


class TestSemanticThreadFirstUX(unittest.TestCase):
    """Threads must be first-class UX objects throughout the interface."""

    def test_thread_card_is_reusable(self):
        """ThreadCard should be imported and used in multiple pages."""
        thread_card_users = 0
        for root, _, files in os.walk(BASE):
            for f in files:
                if f.endswith(".tsx"):
                    content = open(os.path.join(root, f)).read()
                    if "ThreadCard" in content and f != "ThreadCard.tsx":
                        thread_card_users += 1
        self.assertGreaterEqual(thread_card_users, 3,
                                "ThreadCard should be used in at least 3 places (Dock, Explore, Continue)")

    def test_threads_appear_everywhere(self):
        """Threads must appear in: assistant, launcher, memory, goals, workspace, dock."""
        # Thread references in components/pages
        thread_refs = 0
        for root, _, files in os.walk(BASE):
            for f in files:
                if f.endswith(".tsx"):
                    content = open(os.path.join(root, f)).read()
                    if "thread" in content.lower():
                        thread_refs += 1
        self.assertGreaterEqual(thread_refs, 6,
                                "Thread references should appear in at least 6 files")

    def test_thread_card_has_progress_ring(self):
        """ThreadCard should show visual progress indicator."""
        content = open(os.path.join(BASE, "components", "ThreadCard.tsx")).read()
        self.assertIn("svg", content.lower(), "ThreadCard should have SVG progress ring")
        self.assertIn("strokeDasharray", content, "Progress ring needs strokeDasharray")

    def test_file_references_are_secondary(self):
        """Files should appear as secondary info in thread cards, not primary."""
        content = open(os.path.join(BASE, "components", "ThreadCard.tsx")).read()
        # key_files should be in meta section, not the primary title
        self.assertIn("key_files", content)
        self.assertIn("card-meta", content, "Files should be in meta section")


class TestGoalIntegration(unittest.TestCase):
    """Goals must feel like active behavioral drivers linked to threads."""

    def test_goal_card_links_to_threads(self):
        """GoalCard must show linked semantic threads."""
        content = open(os.path.join(BASE, "components", "GoalCard.tsx")).read()
        self.assertIn("linked_threads", content)
        self.assertIn("tag", content, "Linked threads should appear as tags")

    def test_goal_card_has_progress_bar(self):
        """GoalCard must show a visual progress bar."""
        content = open(os.path.join(BASE, "components", "GoalCard.tsx")).read()
        self.assertIn("progress", content)
        self.assertIn("width:", content)

    def test_goal_card_shows_blockers(self):
        """GoalCard must surface blockers visually."""
        content = open(os.path.join(BASE, "components", "GoalCard.tsx")).read()
        self.assertIn("Blockers", content)
        self.assertIn("blockers", content)

    def test_goal_card_suggests_next_action(self):
        """GoalCard must show suggested next action."""
        content = open(os.path.join(BASE, "components", "GoalCard.tsx")).read()
        self.assertIn("suggested_next", content)

    def test_goals_visible_in_dock(self):
        """Goals must be visible in the SemanticDock."""
        content = open(os.path.join(BASE, "components", "SemanticDock.tsx")).read()
        self.assertIn("Current Goal", content)
        self.assertIn("activeGoal", content)

    def test_goals_in_control_page(self):
        """Goals must be on ControlPage with full GoalCards."""
        content = open(os.path.join(BASE, "pages", "ControlPage.tsx")).read()
        self.assertIn("GoalCard", content)
        self.assertIn("Active Goals", content)


class TestAssistantThreadAwareness(unittest.TestCase):
    """Assistant must feel deeply aware of current work, not generic."""

    def test_assistant_shows_thread_header(self):
        """FocusPage assistant must show current thread header."""
        content = open(os.path.join(BASE, "pages", "FocusPage.tsx")).read()
        self.assertIn("Current thread", content)
        self.assertIn("activeThread", content)

    def test_assistant_has_context_aware_suggestions(self):
        """FocusPage must have context-aware quick actions."""
        content = open(os.path.join(BASE, "pages", "FocusPage.tsx")).read()
        self.assertIn("Continue thread", content)
        self.assertIn("Explain error", content)
        self.assertIn("Review changes", content)
        self.assertIn("Snapshot", content)

    def test_assistant_input_is_contextual(self):
        """Input placeholder should reference active thread."""
        content = open(os.path.join(BASE, "pages", "FocusPage.tsx")).read()
        self.assertIn("Ask about", content, "Placeholder should reference active thread")

    def test_assistant_messages_have_type_labels(self):
        """Assistant responses should be typed (insight, action, status, etc.)."""
        content = open(os.path.join(BASE, "pages", "FocusPage.tsx")).read()
        self.assertIn("m.type", content)
        self.assertIn('"status"', content)


class TestCurrentWorkVisibility(unittest.TestCase):
    """Current Work must be the semantic anchor — always visible."""

    def test_current_work_panel_in_app(self):
        """CurrentWorkPanel must be rendered in App.tsx."""
        content = open(os.path.join(BASE, "App.tsx")).read()
        self.assertIn("CurrentWorkPanel", content)

    def test_current_work_panel_shows_thread(self):
        """Panel must show active thread name."""
        content = open(os.path.join(BASE, "components", "CurrentWorkPanel.tsx")).read()
        self.assertIn("Current Thread", content)
        self.assertIn("activeThread", content)

    def test_current_work_panel_shows_goal(self):
        """Panel must show current goal."""
        content = open(os.path.join(BASE, "components", "CurrentWorkPanel.tsx")).read()
        self.assertIn("activeGoal", content)

    def test_current_work_panel_shows_continuity(self):
        """Panel must show recent thought strip."""
        content = open(os.path.join(BASE, "components", "CurrentWorkPanel.tsx")).read()
        self.assertIn("recentThought", content)

    def test_current_work_panel_has_breathing_dot(self):
        """Active thread indicator should have breathing animation."""
        content = open(os.path.join(BASE, "components", "CurrentWorkPanel.tsx")).read()
        self.assertIn("breathe-dot", content)


class TestContinuityRendering(unittest.TestCase):
    """Memory/Continuity must feel like snapshots of thinking, not a database."""

    def test_continuity_card_has_type_icons(self):
        """ContinuityCard should use different icons for session/insight/pattern/unresolved."""
        content = open(os.path.join(BASE, "components", "ContinuityCard.tsx")).read()
        for t in ["session", "insight", "pattern", "unresolved"]:
            self.assertIn(t, content, f"ContinuityCard missing type: {t}")

    def test_continuity_card_has_colored_border(self):
        """Cards should have type-specific colored left borders."""
        content = open(os.path.join(BASE, "components", "ContinuityCard.tsx")).read()
        self.assertIn("borderLeft", content)

    def test_continuity_card_shows_recurring_patterns(self):
        """Should indicate recurring patterns."""
        content = open(os.path.join(BASE, "components", "ContinuityCard.tsx")).read()
        self.assertIn("recurring", content)
        self.assertIn("Recurring pattern", content)

    def test_continue_page_has_thought_strip(self):
        """ContinuePage must show 'recent thought' strip at top."""
        content = open(os.path.join(BASE, "pages", "ContinuePage.tsx")).read()
        # Should show the first continuity entry prominently
        self.assertIn("entries[0]", content)


class TestSemanticDock(unittest.TestCase):
    """Semantic Dock must act as the nervous system of Anion."""

    def test_dock_shows_active_thread(self):
        content = open(os.path.join(BASE, "components", "SemanticDock.tsx")).read()
        self.assertIn("Active Thread", content)

    def test_dock_shows_related_threads(self):
        content = open(os.path.join(BASE, "components", "SemanticDock.tsx")).read()
        self.assertIn("Related", content)
        self.assertIn("relatedThreads", content)

    def test_dock_shows_cross_device(self):
        content = open(os.path.join(BASE, "components", "SemanticDock.tsx")).read()
        self.assertIn("Devices", content)
        self.assertIn("crossDevice", content)

    def test_dock_shows_recent_context(self):
        content = open(os.path.join(BASE, "components", "SemanticDock.tsx")).read()
        self.assertIn("Recent Context", content)

    def test_dock_hidden_in_brain_mode(self):
        """SemanticDock should not show in Brain mode."""
        content = open(os.path.join(BASE, "App.tsx")).read()
        self.assertIn("showDock", content)
        self.assertIn("isBrain", content)


class TestSemanticSearch(unittest.TestCase):
    """Semantic search must resolve natural language queries, not just filenames."""

    def test_explore_page_has_search_hints(self):
        """Explore page should show example semantic queries."""
        content = open(os.path.join(BASE, "pages", "ExplorePage.tsx")).read()
        self.assertIn("continue routing work", content)

    def test_api_has_semantic_search(self):
        """API layer must have semanticSearch function."""
        content = open(os.path.join(BASE, "lib", "api.ts")).read()
        self.assertIn("semanticSearch", content)
        self.assertIn("async function semanticSearch", content)

    def test_explore_page_uses_semantic_search(self):
        """ExplorePage must call semanticSearch on query."""
        content = open(os.path.join(BASE, "pages", "ExplorePage.tsx")).read()
        self.assertIn("semanticSearch", content)


class TestAPICompleteness(unittest.TestCase):
    """Verify all required API endpoints are wrapped."""

    def setUp(self):
        self.content = open(os.path.join(BASE, "lib", "api.ts")).read()

    def test_existing_apis_preserved(self):
        """All existing API functions must still exist."""
        for fn in ["getGreeting", "getAmbientState", "getSuggestions",
                    "getAnticipation", "sendAssistantRequest", "approvePlan",
                    "cancelPlan", "getFirstExperience", "getSuggestionV2",
                    "recordFeedback", "getFeedbackStats"]:
            self.assertIn(fn, self.content, f"Existing API missing: {fn}")

    def test_new_semantic_apis_present(self):
        """All Phase UX-X APIs must be present."""
        for fn in ["getThreads", "getGoals", "getContinuity",
                    "getDeepContext", "getCrossDevice", "getResourceState",
                    "getWorkspaceThreads", "semanticSearch"]:
            self.assertIn(fn, self.content, f"New API missing: {fn}")

    def test_demo_data_fallbacks(self):
        """API must have graceful demo data fallbacks."""
        for fn in ["getDemoThreads", "getDemoGoals", "getDemoContinuity",
                    "getDemoContext", "getDemoCrossDevice"]:
            self.assertIn(fn, self.content, f"Demo fallback missing: {fn}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
