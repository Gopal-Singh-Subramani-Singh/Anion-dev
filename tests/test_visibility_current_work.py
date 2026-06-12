import os
import sys
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SYSTEM_DIR = os.path.join(ROOT, "system")
if SYSTEM_DIR not in sys.path:
    sys.path.insert(0, SYSTEM_DIR)

BASE = os.path.join(ROOT, "ui", "anion-shell", "src")


class TestVisibilityCurrentWorkUI(unittest.TestCase):
    def test_current_work_surface_visible(self):
        content = open(
            os.path.join(BASE, "components", "CurrentWorkPanel.tsx"),
            encoding="utf-8",
        ).read()
        self.assertIn("activeThread", content)
        self.assertIn("activeGoal", content)
        self.assertIn("Continuity", content)
        self.assertIn("Suggestion", content)


class TestCurrentWorkResolverPython(unittest.TestCase):
    def test_empty_state_never_says_unknown_thread(self):
        from assistant.current_work_resolver import CurrentWorkResolver
        empty = CurrentWorkResolver().build_empty_current_work()
        self.assertEqual(empty["truth"], "empty")
        self.assertEqual(empty["source_engine"], "empty_state")
        self.assertNotIn("unknown thread", empty["title"].lower())
        self.assertNotIn("unknown thread", (empty.get("summary") or "").lower())

    def test_recovery_uses_thread_engine(self):
        from assistant.current_work_resolver import CurrentWorkResolver

        class FakeThreadEngine:
            def list_threads(self, limit=5):
                return [
                    {
                        "thread_id": "t-1",
                        "name": "Live Assistant Voice Layer",
                        "is_active": True,
                        "summary": "voice work",
                        "files": ["voice_pipeline.py"],
                    }
                ]

        resolver = CurrentWorkResolver({"thread_engine": FakeThreadEngine()})
        result = resolver.resolve({})
        self.assertEqual(result["title"], "Live Assistant Voice Layer")
        self.assertEqual(result["truth"], "real")
        self.assertEqual(result["source_engine"], "semantic_threads")

    def test_recovery_falls_back_to_recent_files(self):
        from assistant.current_work_resolver import CurrentWorkResolver
        resolver = CurrentWorkResolver()
        result = resolver.resolve(
            {"recent_files": ["/tmp/voice_pipeline.py", "/tmp/model_router.py"]}
        )
        # Either inferred or empty, never "Unknown Thread"
        self.assertNotIn("unknown thread", result["title"].lower())
        self.assertIn(result["truth"], {"real", "empty"})

    def test_no_unknown_thread_label_anywhere(self):
        from assistant.current_work_resolver import CurrentWorkResolver

        class BadThreadUX:
            def get_ambient_thread_label(self, ctx):
                return "Unknown Thread"

        resolver = CurrentWorkResolver({"thread_ux": BadThreadUX()})
        result = resolver.resolve({})
        self.assertNotIn("unknown thread", result["title"].lower())


if __name__ == "__main__":
    unittest.main()
