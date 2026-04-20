#!/usr/bin/env python3
import unittest

from anion_assistant import (
    NOT_ENOUGH_CONTEXT,
    bounded_message,
    build_action_suggestion,
    classify_message_type,
    detect_query_topic,
)


class TestPhase12AssistantHelpers(unittest.TestCase):
    def test_message_classification(self):
        self.assertEqual(classify_message_type("what am I doing?"), "query")
        self.assertEqual(classify_message_type("open browser"), "command")
        self.assertEqual(classify_message_type("what changed today and open browser"), "hybrid")

    def test_query_topic_detection(self):
        self.assertEqual(detect_query_topic("what am I doing?"), "current_activity")
        self.assertEqual(detect_query_topic("what changed today?"), "today_changes")
        self.assertEqual(detect_query_topic("show related files"), "related_files")
        self.assertEqual(detect_query_topic("what did you just do"), "last_action")
        self.assertEqual(detect_query_topic("explain this"), "general")

    def test_bounded_message(self):
        src = "x" * 2000
        out = bounded_message(src, 1200)
        self.assertEqual(len(out), 1200)

    def test_action_suggestion_has_reason_and_confidence(self):
        s = build_action_suggestion("open browser", "command")
        self.assertTrue(s.get("title"))
        self.assertTrue(s.get("reason"))
        self.assertGreater(float(s.get("confidence", 0)), 0)

    def test_no_context_constant(self):
        self.assertEqual(NOT_ENOUGH_CONTEXT, "I don't have enough context.")


if __name__ == "__main__":
    unittest.main(verbosity=2)
