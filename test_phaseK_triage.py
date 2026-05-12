#!/usr/bin/env python3
"""
test_phaseK_triage.py — Phase K Triage Subsystem Tests

Tests the triage intent classification and suggestion generation.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "system"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "system", "assistant"))


class TestTriageIntentClassification(unittest.TestCase):
    """Test triage intent classification in request router."""

    def test_classify_find_duplicates(self):
        from assistant.request_router import classify_request, RequestClass
        cls, sub, method = classify_request("find duplicates in my downloads")
        self.assertEqual(cls, RequestClass.TRIAGE_INTENT)
        self.assertEqual(sub, "find_duplicates")
        self.assertEqual(method, "keyword")

    def test_classify_clean_downloads(self):
        from assistant.request_router import classify_request, RequestClass
        cls, sub, method = classify_request("clean up downloads folder")
        self.assertEqual(cls, RequestClass.TRIAGE_INTENT)
        self.assertEqual(sub, "clean_downloads")

    def test_classify_organize_files(self):
        from assistant.request_router import classify_request, RequestClass
        cls, sub, method = classify_request("organize my files")
        self.assertEqual(cls, RequestClass.TRIAGE_INTENT)
        self.assertEqual(sub, "organize_files")

    def test_classify_cleanup_plan(self):
        from assistant.request_router import classify_request, RequestClass
        cls, sub, method = classify_request("what can i delete to free up space")
        self.assertEqual(cls, RequestClass.TRIAGE_INTENT)
        self.assertEqual(sub, "cleanup_plan")

    def test_classify_review_trash(self):
        from assistant.request_router import classify_request, RequestClass
        cls, sub, method = classify_request("review trash")
        self.assertEqual(cls, RequestClass.TRIAGE_INTENT)
        self.assertEqual(sub, "review_trash")


class TestTriageSuggestionEngine(unittest.TestCase):
    """Test triage suggestion generation."""

    def test_generates_duplicate_suggestion(self):
        from assistant.triage_suggestions import TriageSuggestionEngine
        engine = TriageSuggestionEngine()
        context = {"triage": {"duplicate_groups": 5, "duplicate_files": 12}}
        suggestions = engine.generate_triage_suggestions(context, {})
        self.assertTrue(len(suggestions) > 0)
        self.assertEqual(suggestions[0]["source"], "triage_duplicates")

    def test_generates_stale_suggestion(self):
        from assistant.triage_suggestions import TriageSuggestionEngine
        engine = TriageSuggestionEngine()
        context = {"triage": {"stale_downloads": 8}}
        suggestions = engine.generate_triage_suggestions(context, {})
        self.assertTrue(len(suggestions) > 0)
        self.assertEqual(suggestions[0]["source"], "triage_stale")

    def test_no_suggestions_when_clean(self):
        from assistant.triage_suggestions import TriageSuggestionEngine
        engine = TriageSuggestionEngine()
        context = {"triage": {}}
        suggestions = engine.generate_triage_suggestions(context, {})
        self.assertEqual(len(suggestions), 0)

    def test_ambient_status(self):
        from assistant.triage_suggestions import TriageSuggestionEngine
        engine = TriageSuggestionEngine()
        context = {"triage": {"duplicate_groups": 3, "stale_downloads": 2}}
        status = engine.get_ambient_triage_status(context)
        self.assertIsNotNone(status)
        self.assertIn("5", status)


if __name__ == "__main__":
    unittest.main()
