#!/usr/bin/env python3
"""
test_phaseC.py — Phase C: Memory & Continuity Test Suite

Tests for:
1. Session Summary Engine (deterministic fallback logic)
2. Behavioral Pattern Engine (logic-based tracking)
3. Continuity Engine (orchestration & memory API)
4. Prompt Builder integration (continuity context)
5. Memory-aware Suggestions & Nudges
6. Memory-aware Greetings
"""

import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


# ═══════════════════════════════════════════════════════════════════════════════
# 1. Session Summary Engine
# ═══════════════════════════════════════════════════════════════════════════════

class TestSessionSummary(unittest.TestCase):
    def test_deterministic_summary(self):
        from anion_continuity import generate_session_summary_deterministic
        
        events = [
            {"event": "window_focus", "metadata": {"app": "VSCode"}},
            {"event": "fs.file_modified", "metadata": {"path": "/home/u/app.py"}},
            {"event": "fs.file_modified", "metadata": {"path": "/home/u/utils.py"}},
            {"event": "fs.file_modified", "metadata": {"path": "/home/u/app.py"}},
            {"event": "intent", "metadata": {"query": "how to fix tests"}},
            {"event": "terminal_error", "metadata": {"stderr": "AssertionError"}},
        ]
        context = {
            "workspace": "backend",
            "session_duration_minutes": 120,
        }
        
        summary = generate_session_summary_deterministic(events, context)
        self.assertIn("backend", summary)
        self.assertIn("app.py", summary)
        self.assertIn("VSCode", summary)
        self.assertIn("fix tests", summary)
        self.assertIn("error", summary)
        
    def test_empty_events_and_context(self):
        from anion_continuity import generate_session_summary_deterministic
        summary = generate_session_summary_deterministic([], {})
        self.assertEqual(summary, "")

# ═══════════════════════════════════════════════════════════════════════════════
# 2. Behavioral Pattern Engine
# ═══════════════════════════════════════════════════════════════════════════════

class DummyLogger:
    def __init__(self, events):
        self._events = events
        
    def events_tail(self, **kwargs):
        return self._events

class TestBehavioralPatterns(unittest.TestCase):
    def test_repeated_files(self):
        from anion_continuity import BehavioralPatternEngine
        
        events = [
            {"metadata": {"path": "/home/u/app.py"}} for _ in range(5)
        ] + [
            {"metadata": {"path": "/home/u/test.py"}} for _ in range(2)
        ]
        
        engine = BehavioralPatternEngine(DummyLogger(events))
        files = engine.get_top_repeated_files()
        
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0]["name"], "app.py")
        self.assertEqual(files[0]["count"], 5)
        
    def test_frequent_workspace_by_time(self):
        from anion_continuity import BehavioralPatternEngine
        
        events = [
            {"timestamp": "2026-04-22T10:00:00Z", "metadata": {"workspace": "frontend"}} for _ in range(4)
        ] + [
            {"timestamp": "2026-04-22T22:00:00Z", "metadata": {"workspace": "backend"}} for _ in range(5)
        ]
        
        engine = BehavioralPatternEngine(DummyLogger(events))
        
        # Test morning
        ws_morning = engine.get_frequent_workspace_by_time(hour=10)
        self.assertEqual(len(ws_morning), 1)
        self.assertEqual(ws_morning[0]["workspace"], "frontend")
        
        # Test night
        ws_night = engine.get_frequent_workspace_by_time(hour=22)
        self.assertEqual(len(ws_night), 1)
        self.assertEqual(ws_night[0]["workspace"], "backend")
        
    def test_recent_intents(self):
        from anion_continuity import BehavioralPatternEngine
        
        events = [
            {"metadata": {"query": "run tests now"}} for _ in range(3)
        ] + [
            {"metadata": {"query": "RUN tests please"}} for _ in range(2)
        ] + [
            {"metadata": {"query": "start server"}} for _ in range(1)
        ]
        
        engine = BehavioralPatternEngine(DummyLogger(events))
        intents = engine.get_recent_intents()
        
        # "run tests now" and "run tests please" both start with "run tests"
        self.assertGreater(len(intents), 0)
        self.assertEqual(intents[0]["intent"], "run tests now") # from lowercase first 3 words

# ═══════════════════════════════════════════════════════════════════════════════
# 3. Continuity Engine Orchestration
# ═══════════════════════════════════════════════════════════════════════════════

class DummyRetrieval:
    def __init__(self):
        self.items = []
        # Dummy lock to prevent AttributeError
        import threading
        self._lock = threading.RLock()
        
    def store_memory_item(self, kind, text, workspace=None, metadata=None):
        self.items.append({"kind": kind, "text": text, "workspace": workspace})
        return "id"
        
    def retrieve_relevant_memories(self, query_text, workspace=None, limit=5):
        return [i for i in self.items if i.get("kind") == "session_summary"]

    def _get_conn(self):
        class DummyCursor:
            def execute(self, *args, **kwargs): pass
            def fetchall(self): return [{"kind": "session_summary", "cnt": 1}]
            def fetchone(self): return [1]
            @property
            def rowcount(self): return 1
        class DummyConn:
            def cursor(self): return DummyCursor()
            def commit(self): pass
        return DummyConn()

class DummyAwareness:
    def get_context_dict(self):
        return {"workspace": "test_ws"}

class TestContinuityEngine(unittest.TestCase):
    def test_session_lifecycle(self):
        from anion_continuity import ContinuityEngine
        
        events = [{"event": "window_focus", "metadata": {"app": "VSCode"}}]
        logger = DummyLogger(events)
        retrieval = DummyRetrieval()
        awareness = DummyAwareness()
        
        engine = ContinuityEngine(logger, retrieval, awareness)
        
        # End session
        summary = engine.on_session_end()
        self.assertIsNotNone(summary)
        
        # Verify it was stored
        self.assertGreater(len(retrieval.items), 0)
        self.assertEqual(retrieval.items[0]["kind"], "session_summary")
        
        # Start new session
        # Bypass cooldown
        engine._last_summary_time = 0
        resume = engine.on_session_start()
        self.assertIn("last_summary", resume)
        self.assertIn("VSCode", resume["last_summary"])
        
    def test_memory_api(self):
        from anion_continuity import ContinuityEngine
        engine = ContinuityEngine(retrieval=DummyRetrieval())
        
        summary = engine.get_memory_summary()
        self.assertIn("total_items", summary)
        
        items = engine.list_memory_items()
        self.assertIsInstance(items, list)
        
        deleted = engine.delete_memory_item("test_id")
        self.assertTrue(deleted)
        
        count = engine.reset_memory()
        self.assertEqual(count, 1)

# ═══════════════════════════════════════════════════════════════════════════════
# 4. Prompt Builder Integration
# ═══════════════════════════════════════════════════════════════════════════════

class TestPromptBuilderContinuity(unittest.TestCase):
    def test_continuity_block_injected(self):
        from assistant.prompt_builder import build_enriched_prompt
        
        cont_ctx = {
            "last_session_summary": "• Fixed auth bug\n• Created tests\n• Unfinished: write docs",
            "relevant_memories": [{"text": "Fact: uses pytest", "kind": "fact"}],
            "patterns": ["User frequently edits `auth.py`"],
        }
        
        result = build_enriched_prompt(
            user_input="hello",
            context={},
            memory={},
            continuity_context=cont_ctx,
        )
        
        prompt = result["user_prompt"]
        self.assertIn("Fixed auth bug", prompt)
        self.assertIn("uses pytest", prompt)
        self.assertIn("auth.py", prompt)

# ═══════════════════════════════════════════════════════════════════════════════
# 5. Suggestions & Nudges
# ═══════════════════════════════════════════════════════════════════════════════

class TestMemoryAwareAssistant(unittest.TestCase):
    def test_continue_unfinished_suggestion(self):
        from assistant.suggestions import SuggestionEngine
        engine = SuggestionEngine()
        
        mem = {
            "continuity_context": {
                "last_session_summary": "• Did setup\n• Unfinished: test coverage"
            }
        }
        
        chip = engine._continue_unfinished({}, mem, [])
        self.assertIsNotNone(chip)
        self.assertEqual(chip.source, "continuity_unfinished")
        self.assertIn("test coverage", chip.payload)
        
    def test_revisit_file_suggestion(self):
        from assistant.suggestions import SuggestionEngine
        engine = SuggestionEngine()
        
        mem = {
            "continuity_context": {
                "patterns": ["Frequently edits `main.py` (5x)"]
            }
        }
        
        chip = engine._revisit_file_from_memory({}, mem, [])
        self.assertIsNotNone(chip)
        self.assertEqual(chip.source, "continuity_revisit")
        self.assertIn("main.py", chip.payload)
        
    def test_stuck_file_nudge(self):
        from assistant.nudges import NudgeEngine
        engine = NudgeEngine()
        engine._last_user_input_time = 0
        
        ctx = {
            "most_returned_file": "/home/u/auth.py",
            "continuity_context": {
                "last_session_summary": "• Error in auth.py"
            }
        }
        
        nudge = engine.evaluate(ctx)
        self.assertIsNotNone(nudge)
        self.assertEqual(nudge.nudge_type, "stuck_file")
        self.assertIn("auth.py", nudge.text)
        
    def test_similar_work_nudge(self):
        from assistant.nudges import NudgeEngine
        engine = NudgeEngine()
        engine._last_user_input_time = 0
        
        ctx = {
            "continuity_context": {
                "relevant_memories": [
                    {"kind": "session_summary", "text": "• Setup webpack", "similarity": 0.9}
                ]
            }
        }
        
        # Hack to bypass specific conditions if needed, though evaluate should hit it
        nudge = engine._check_similar_work(ctx, time.time())
        self.assertIsNotNone(nudge)
        self.assertEqual(nudge.nudge_type, "similar_work")
        self.assertIn("Setup webpack", nudge.text)

# ═══════════════════════════════════════════════════════════════════════════════
# 6. Greetings
# ═══════════════════════════════════════════════════════════════════════════════

class TestGreetings(unittest.TestCase):
    def test_continuity_greeting(self):
        from assistant.greeting import build_session_greeting
        
        ctx = {"workspace": "frontend"}
        cont = {
            "last_session_summary": "• Built UI\n• Unfinished: styling"
        }
        
        greeting = build_session_greeting(ctx, {}, continuity_context=cont)
        self.assertIn("unfinished", greeting.lower())
        self.assertIn("styling", greeting.lower())
        
        cont2 = {
            "last_session_summary": "• Refactored API"
        }
        greeting2 = build_session_greeting(ctx, {}, continuity_context=cont2)
        self.assertIn("refactored api", greeting2.lower())


if __name__ == "__main__":
    unittest.main()
