import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))

from anion_assistant import (
    classify_message,
    build_grounded_response,
    build_suggestions,
    SessionMemory,
)


class TestPhase12Classification(unittest.TestCase):
    def test_classify_command(self):
        self.assertEqual(classify_message("open browser"), "command")

    def test_classify_query(self):
        self.assertEqual(classify_message("what changed today?"), "query")

    def test_classify_hybrid(self):
        self.assertEqual(classify_message("what changed today and open browser"), "hybrid")


class TestPhase12Grounding(unittest.TestCase):
    def test_fallback_when_no_context(self):
        out = build_grounded_response("what am i doing?", {})
        self.assertEqual(out, "I don't have enough context.")

    def test_grounded_response_uses_real_fields(self):
        ctx = {
            "workspace": "anion-dev",
            "behavior": "Processing intent…",
            "history": [{"event": "intent_v1"}],
            "memory": [{"summary": "Updated planner logic"}],
            "semantic": [{"path": "/repo/system/aniond.py"}],
        }
        out = build_grounded_response("what changed today?", ctx)
        self.assertIn("Workspace: anion-dev", out)
        self.assertIn("Recent actions: 1 item(s)", out)
        self.assertIn("/repo/system/aniond.py", out)


class TestPhase12Suggestions(unittest.TestCase):
    def test_suggestions_include_reason_and_confidence(self):
        ctx = {"semantic": [{"path": "/repo/system/main.py"}]}
        items = build_suggestions("hybrid", ctx)
        self.assertTrue(items)
        self.assertTrue(all("reason" in s and "confidence" in s for s in items))


class TestPhase12SessionMemory(unittest.TestCase):
    def test_session_memory_is_short_term_bounded(self):
        mem = SessionMemory(max_messages=3, max_chars=20)
        for i in range(10):
            mem.add("user", f"message-{i}-" + ("x" * 100))
        self.assertEqual(len(mem.messages), 3)
        self.assertTrue(all(len(m["text"]) <= 21 for m in mem.messages))

    def test_rapid_input_stability(self):
        mem = SessionMemory(max_messages=16, max_chars=200)
        for i in range(200):
            mem.add("user", f"burst-{i}")
        self.assertEqual(len(mem.messages), 16)
        self.assertEqual(mem.messages[-1]["text"], "burst-199")


if __name__ == "__main__":
    unittest.main(verbosity=2)
