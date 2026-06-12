import os
import sys
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SYSTEM_DIR = os.path.join(ROOT, "system")
if SYSTEM_DIR not in sys.path:
    sys.path.insert(0, SYSTEM_DIR)

BASE = os.path.join(ROOT, "ui", "anion-shell", "src")


class TestContinuityCardUI(unittest.TestCase):
    def test_continuity_is_called_continuity(self):
        content = open(
            os.path.join(BASE, "components", "ContinuityCard.tsx"),
            encoding="utf-8",
        ).read()
        self.assertIn("linked thread", content.lower())
        self.assertIn("suggested action", content.lower())
        self.assertIn("evidence", content.lower())


class TestGoalCardUI(unittest.TestCase):
    def test_goals_are_visible(self):
        content = open(
            os.path.join(BASE, "components", "GoalCard.tsx"),
            encoding="utf-8",
        ).read()
        self.assertIn("linked semantic thread", content.lower())
        self.assertIn("evidence", content.lower())
        self.assertIn("next action", content.lower())


class TestGoalsAndMemoryEnterDecisionContext(unittest.TestCase):
    def test_goals_appear_in_decision_context(self):
        from assistant.decision_context import DecisionContextBuilder
        from assistant.goal_activation import GoalActivationEngine

        ctx = DecisionContextBuilder({"goal_activation": GoalActivationEngine()}).build(
            "hi",
            {"goals": [{"title": "Prepare Anion for Full Testing"}]},
            {},
        )
        self.assertIn("active_goal", ctx)
        self.assertEqual(
            ctx["active_goal"].get("title", ""), "Prepare Anion for Full Testing"
        )

    def test_memories_appear_in_decision_context(self):
        from assistant.decision_context import DecisionContextBuilder
        from assistant.memory_activation import MemoryActivationEngine

        memories = [
            {"text": "previous voice routing decision", "kind": "decision"},
            {"text": "snapshot before risky edit", "kind": "snapshot"},
        ]
        ctx = DecisionContextBuilder(
            {"memory_activation": MemoryActivationEngine()}
        ).build("voice", {"memories": memories}, {})
        self.assertEqual(len(ctx["relevant_memories"]), 2)


if __name__ == "__main__":
    unittest.main()
