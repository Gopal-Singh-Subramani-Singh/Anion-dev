import os
import sys
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SYSTEM_DIR = os.path.join(ROOT, "system")
if SYSTEM_DIR not in sys.path:
    sys.path.insert(0, SYSTEM_DIR)

BASE = os.path.join(ROOT, "ui", "anion-shell", "src")


class TestThreadCardUI(unittest.TestCase):
    def test_threads_are_first_class(self):
        content = open(
            os.path.join(BASE, "components", "ThreadCard.tsx"),
            encoding="utf-8",
        ).read()
        self.assertIn("semantic/thread", content, "Semantic path must be visible")
        self.assertIn("Open Folder", content, "Must offer to open semantic folder")


class TestThreadCardHasNoMockData(unittest.TestCase):
    def test_no_unknown_thread_in_card(self):
        content = open(
            os.path.join(BASE, "components", "ThreadCard.tsx"),
            encoding="utf-8",
        ).read()
        self.assertNotIn(
            "Unknown Thread",
            content,
            "ThreadCard.tsx must not hardcode 'Unknown Thread'",
        )


class TestExploreShowsSemanticThreads(unittest.TestCase):
    def test_explore_page_lists_threads(self):
        explore = os.path.join(BASE, "pages", "ExplorePage.tsx")
        self.assertTrue(os.path.exists(explore))
        content = open(explore, encoding="utf-8").read().lower()
        self.assertIn("thread", content)


if __name__ == "__main__":
    unittest.main()
