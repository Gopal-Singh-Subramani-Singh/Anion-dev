import os
import unittest

from system.assistant.smart_hub import SmartHubEngine


class TestPhaseAVATARSmartHub(unittest.TestCase):
    def setUp(self):
        # Use a temporary config path for testing
        self.config_path = "/tmp/anion_test_hub_config.json"
        if os.path.exists(self.config_path):
            os.remove(self.config_path)

        self.engine = SmartHubEngine(config_path=self.config_path)

    def tearDown(self):
        if os.path.exists(self.config_path):
            os.remove(self.config_path)

    def test_add_interest(self):
        self.engine.add_interest("React", weight=0.8)
        interests = self.engine.get_interests()

        found = False
        for i in interests:
            if i["topic"] == "React":
                self.assertEqual(i["weight"], 0.8)
                found = True
        self.assertTrue(found)

    def test_update_from_activity(self):
        ctx = {"active_thread": "working on smart_hub integration", "active_goal": "build ui"}
        self.engine.update_interests_from_activity(ctx)

        interests = self.engine.get_interests()
        topics = [i["topic"] for i in interests]
        self.assertIn("smart_hub", topics)
        self.assertIn("build", topics)

    def test_rank_items(self):
        self.engine.add_interest("python", weight=0.9)

        items = [
            {"id": "1", "title": "New Python release", "summary": "Python 3.14 is out"},
            {"id": "2", "title": "Baking bread", "summary": "How to make sourdough"},
            {"id": "3", "title": "React tutorial", "summary": "Learn React in 10 minutes"}
        ]

        ranked = self.engine.rank_items(items, {"active_thread": "react tutorial"})

        # Python should rank high due to explicit interest (weight 0.9 * 0.3 = 0.27)
        # React should rank high due to active thread match (score + 0.25)
        # Bread should rank lowest (base score 0.3)

        self.assertEqual(ranked[0]["id"], "1") # Python wins
        self.assertEqual(ranked[1]["id"], "3") # React is second
        self.assertEqual(ranked[2]["id"], "2") # Bread is last

if __name__ == '__main__':
    unittest.main()
