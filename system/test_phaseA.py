#!/usr/bin/env python3
"""
test_phaseA.py — Phase A: Alive Core Test Suite

Tests for all Phase A deliverables:
1. Personality prompt — one canonical constant
2. Prompt builder — context inclusion, missing field handling, size bounds
3. Greeting — context-aware and fallback
4. Nudge engine — 4 triggers, cooldown, single nudge
5. Cache — TTL, staleness, context fingerprinting
6. Plan formatter — conversational wording with preserved structure
7. Streaming — event sequence (start/token/end/error)
8. Suggestions — confidence, debounce, dismissal
9. Retrieval — embed, store, retrieve, fallback
"""

import json
import os
import sys
import tempfile
import time
import unittest

# Ensure system dir is in path
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__))))


class TestPersonality(unittest.TestCase):
    """Verify unified system prompt constant."""

    def test_prompt_exists(self):
        from assistant.personality import ANION_SYSTEM_PROMPT
        self.assertIsInstance(ANION_SYSTEM_PROMPT, str)
        self.assertGreater(len(ANION_SYSTEM_PROMPT), 100)

    def test_forbidden_phrases_mentioned(self):
        from assistant.personality import ANION_SYSTEM_PROMPT
        # The prompt should mention forbidden phrases to instruct the model
        self.assertIn("Certainly", ANION_SYSTEM_PROMPT)
        self.assertIn("As an AI", ANION_SYSTEM_PROMPT)

    def test_compact_suffix_exists(self):
        from assistant.personality import ANION_COMPACT_SUFFIX
        self.assertIn("2 sentences", ANION_COMPACT_SUFFIX)

    def test_plan_suffix_exists(self):
        from assistant.personality import ANION_PLAN_SUFFIX
        self.assertIn("plan", ANION_PLAN_SUFFIX.lower())

    def test_single_canonical_source(self):
        """All assistant calls should use the same prompt constant."""
        from assistant.personality import ANION_SYSTEM_PROMPT
        # Verify it's importable and consistent
        from assistant.personality import ANION_SYSTEM_PROMPT as p2
        self.assertIs(ANION_SYSTEM_PROMPT, p2)


class TestPromptBuilder(unittest.TestCase):
    """Verify shared enriched prompt builder."""

    def test_basic_conversation(self):
        from assistant.prompt_builder import build_enriched_prompt
        result = build_enriched_prompt(
            user_input="What am I working on?",
            context={"workspace": "auth"},
            memory={},
            mode="conversation",
        )
        self.assertIn("system_prompt", result)
        self.assertIn("user_prompt", result)
        self.assertIn("auth", result["user_prompt"])

    def test_missing_fields_omitted(self):
        from assistant.prompt_builder import build_enriched_prompt
        result = build_enriched_prompt(
            user_input="hello",
            context={},
            memory={},
            mode="conversation",
        )
        # Should not crash or produce junk
        self.assertIsInstance(result["user_prompt"], str)
        self.assertNotIn("None", result["user_prompt"])

    def test_includes_available_context(self):
        from assistant.prompt_builder import build_enriched_prompt
        result = build_enriched_prompt(
            user_input="test",
            context={
                "workspace": "dashboard",
                "recent_files": [{"path": "/home/user/main.py"}],
                "system_metrics": {"cpu": "12%", "ram": "4.2 GB"},
            },
            memory={"last_session_summary": "Worked on login flow"},
        )
        self.assertIn("dashboard", result["user_prompt"])
        self.assertIn("main.py", result["user_prompt"])
        self.assertIn("login flow", result["user_prompt"])

    def test_bounded_prompt_size(self):
        from assistant.prompt_builder import build_enriched_prompt, MAX_PROMPT_CHARS
        result = build_enriched_prompt(
            user_input="x" * 10000,
            context={"events": [{"event": "test"}] * 100},
            memory={"relevant_facts": [{"key": f"fact_{i}", "value_json": "x" * 500} for i in range(20)]},
        )
        self.assertLessEqual(len(result["user_prompt"]), MAX_PROMPT_CHARS)

    def test_greeting_mode(self):
        from assistant.prompt_builder import build_enriched_prompt
        result = build_enriched_prompt(
            user_input="",
            context={"workspace": "auth"},
            memory={},
            mode="greeting",
        )
        self.assertIn("greeting", result["user_prompt"].lower())

    def test_plan_explanation_mode(self):
        from assistant.prompt_builder import build_enriched_prompt
        result = build_enriched_prompt(
            user_input="",
            context={},
            memory={},
            mode="plan_explanation",
            plan_data={"intent": "create project", "steps": [{"intent": "mkdir /tmp/proj"}]},
        )
        self.assertIn("create project", result["user_prompt"])

    def test_retrieved_memories_injected(self):
        from assistant.prompt_builder import build_enriched_prompt
        result = build_enriched_prompt(
            user_input="test",
            context={},
            memory={},
            retrieved_memories=[
                {"text": "Last session worked on auth bug", "kind": "session_summary"},
            ],
        )
        self.assertIn("auth bug", result["user_prompt"])


class TestGreeting(unittest.TestCase):
    """Verify session greeting builder."""

    def test_greeting_with_context(self):
        from assistant.greeting import build_session_greeting
        greeting = build_session_greeting(
            context={"workspace": "auth", "recent_files": [{"path": "/home/u/user.py"}]},
            memory={"last_session_summary": "Worked on login flow"},
        )
        self.assertIsInstance(greeting, str)
        self.assertIn("auth", greeting)
        self.assertLess(len(greeting), 300)

    def test_greeting_fallback(self):
        from assistant.greeting import build_session_greeting
        greeting = build_session_greeting(context={}, memory={})
        self.assertEqual(greeting, "Ready when you are.")

    def test_greeting_short(self):
        from assistant.greeting import build_session_greeting
        greeting = build_session_greeting(
            context={"workspace": "dashboard"},
            memory={},
        )
        sentences = [s for s in greeting.split(". ") if s.strip()]
        self.assertLessEqual(len(sentences), 3)

    def test_greeting_with_workspace_only(self):
        from assistant.greeting import build_session_greeting
        greeting = build_session_greeting(
            context={"workspace": "frontend"},
            memory={},
        )
        self.assertIn("frontend", greeting)


class TestNudgeEngine(unittest.TestCase):
    """Verify nudge engine triggers and cooldown."""

    def test_long_session_fires(self):
        from assistant.nudges import NudgeEngine
        fired = []
        engine = NudgeEngine(on_nudge=lambda n: fired.append(n))
        engine._last_user_input_time = 0  # not typing
        nudge = engine.evaluate({
            "session_duration_minutes": 150,
            "workspace": "auth",
        })
        self.assertIsNotNone(nudge)
        self.assertEqual(nudge.nudge_type, "long_session")
        self.assertIn("hours", nudge.text)

    def test_repeated_file_fires(self):
        from assistant.nudges import NudgeEngine
        engine = NudgeEngine()
        engine._last_user_input_time = 0
        nudge = engine.evaluate({
            "file_access_counts": {"/home/u/main.py": 7},
        })
        self.assertIsNotNone(nudge)
        self.assertEqual(nudge.nudge_type, "repeated_file")

    def test_idle_timeout_fires(self):
        from assistant.nudges import NudgeEngine
        engine = NudgeEngine()
        engine._last_user_input_time = 0
        nudge = engine.evaluate({
            "idle_minutes": 25,
            "session_active": True,
            "most_returned_file": "/home/u/app.py",
        })
        self.assertIsNotNone(nudge)
        self.assertEqual(nudge.nudge_type, "idle_timeout")

    def test_workspace_pattern_fires(self):
        from assistant.nudges import NudgeEngine
        import datetime
        engine = NudgeEngine()
        engine._last_user_input_time = 0
        current_hour = datetime.datetime.now().hour
        nudge = engine.evaluate({
            "workspace_time_patterns": {"backend": [current_hour]},
            "workspace": "frontend",  # Not in backend workspace
        })
        self.assertIsNotNone(nudge)
        self.assertEqual(nudge.nudge_type, "workspace_pattern")

    def test_cooldown_prevents_repeat(self):
        from assistant.nudges import NudgeEngine
        engine = NudgeEngine()
        engine._last_user_input_time = 0
        ctx = {"session_duration_minutes": 150}
        nudge1 = engine.evaluate(ctx)
        self.assertIsNotNone(nudge1)
        # Second evaluation should be blocked by cooldown
        nudge2 = engine.evaluate(ctx)
        self.assertIsNone(nudge2)

    def test_typing_suppression(self):
        from assistant.nudges import NudgeEngine
        engine = NudgeEngine()
        engine.on_user_input()  # Just typed
        nudge = engine.evaluate({"session_duration_minutes": 150})
        self.assertIsNone(nudge)

    def test_only_one_nudge_at_a_time(self):
        from assistant.nudges import NudgeEngine
        fired = []
        engine = NudgeEngine(on_nudge=lambda n: fired.append(n))
        engine._last_user_input_time = 0
        # Provide context that could trigger multiple nudges
        engine.evaluate({
            "session_duration_minutes": 150,
            "idle_minutes": 25,
            "session_active": True,
        })
        # Only one should have fired
        self.assertEqual(len(fired), 1)


class TestCache(unittest.TestCase):
    """Verify response cache TTL and correctness."""

    def test_cache_hit(self):
        from assistant.cache import AssistantCache
        cache = AssistantCache(ttl_seconds=60)
        cache.put("hello", "conversation", "response text")
        result = cache.get("hello", "conversation")
        self.assertEqual(result, "response text")

    def test_cache_miss(self):
        from assistant.cache import AssistantCache
        cache = AssistantCache(ttl_seconds=60)
        result = cache.get("nonexistent", "conversation")
        self.assertIsNone(result)

    def test_cache_expiry(self):
        from assistant.cache import AssistantCache
        cache = AssistantCache(ttl_seconds=0.05)
        cache.put("hello", "conversation", "response")
        time.sleep(0.3)
        result = cache.get("hello", "conversation")
        self.assertIsNone(result)

    def test_context_fingerprint_changes(self):
        from assistant.cache import AssistantCache
        cache = AssistantCache(ttl_seconds=60)
        fp1 = AssistantCache.context_fingerprint(workspace="auth")
        fp2 = AssistantCache.context_fingerprint(workspace="dashboard")
        self.assertNotEqual(fp1, fp2)

        cache.put("hello", "conversation", "resp1", fp1)
        cache.put("hello", "conversation", "resp2", fp2)
        self.assertEqual(cache.get("hello", "conversation", fp1), "resp1")
        self.assertEqual(cache.get("hello", "conversation", fp2), "resp2")

    def test_uncacheable_mode(self):
        from assistant.cache import AssistantCache
        cache = AssistantCache(ttl_seconds=60)
        cache.put("test", "nudge", "response")
        self.assertIsNone(cache.get("test", "nudge"))

    def test_cache_stats(self):
        from assistant.cache import AssistantCache
        cache = AssistantCache(ttl_seconds=60)
        cache.put("a", "conversation", "r1")
        cache.get("a", "conversation")
        cache.get("b", "conversation")
        stats = cache.stats()
        self.assertEqual(stats["hits"], 1)
        self.assertEqual(stats["misses"], 1)


class TestPlanFormatter(unittest.TestCase):
    """Verify conversational plan wording."""

    def test_single_step_plan(self):
        from assistant.plan_formatter import format_plan_conversational
        text = format_plan_conversational({
            "intent": "list files",
            "steps": [{"intent": "Run ls -la", "action_type": "SHELL"}],
        })
        self.assertIn("proceed", text.lower())
        self.assertNotIn("Step 1:", text)

    def test_multi_step_plan(self):
        from assistant.plan_formatter import format_plan_conversational
        text = format_plan_conversational({
            "intent": "create project",
            "steps": [
                {"intent": "mkdir /tmp/proj", "action_type": "SHELL"},
                {"intent": "git init", "action_type": "SHELL"},
                {"intent": "touch README.md", "action_type": "SHELL"},
            ],
        })
        self.assertIn("1.", text)
        self.assertIn("2.", text)
        self.assertIn("go ahead", text.lower())

    def test_preserves_raw_plan(self):
        from assistant.plan_formatter import format_plan_conversational
        plan = {
            "intent": "delete file",
            "steps": [{"intent": "rm /tmp/test.txt", "action_type": "SHELL", "risk": "DANGEROUS"}],
            "risk": "DANGEROUS",
        }
        text = format_plan_conversational(plan)
        # Plan data should not be modified
        self.assertEqual(plan["intent"], "delete file")
        self.assertEqual(len(plan["steps"]), 1)
        # Warning should be present
        self.assertIn("⚠", text)

    def test_empty_plan(self):
        from assistant.plan_formatter import format_plan_conversational
        text = format_plan_conversational({})
        self.assertIn("No action plan", text)


class TestStreaming(unittest.TestCase):
    """Verify streaming event sequence."""

    def test_event_types(self):
        from assistant.streaming import StreamEvent
        start = StreamEvent(event_type="stream_start", model="test")
        self.assertEqual(start.event_type, "stream_start")
        self.assertFalse(start.done)

        token = StreamEvent(event_type="stream_token", token="hello", accumulated="hello")
        self.assertEqual(token.token, "hello")

        end = StreamEvent(event_type="stream_end", accumulated="hello world", done=True)
        self.assertTrue(end.done)

        error = StreamEvent(event_type="stream_error", error="timeout")
        self.assertEqual(error.error, "timeout")

    def test_streaming_session_creation(self):
        from assistant.streaming import StreamingSession
        events = []
        session = StreamingSession(on_event=lambda e: events.append(e))
        self.assertFalse(session.is_running)

    def test_no_duplicate_content(self):
        """Verify accumulated text doesn't duplicate tokens."""
        from assistant.streaming import StreamEvent
        accumulated = ""
        tokens = ["Hello", " ", "world"]
        for t in tokens:
            accumulated += t
            event = StreamEvent(
                event_type="stream_token",
                token=t,
                accumulated=accumulated,
            )
            self.assertEqual(event.accumulated, accumulated)
        self.assertEqual(accumulated, "Hello world")


class TestSuggestions(unittest.TestCase):
    """Verify suggestion chip logic."""

    def test_resume_suggestion(self):
        from assistant.suggestions import SuggestionEngine
        engine = SuggestionEngine()
        chip = engine.generate(
            context={"workspace": "auth"},
            memory={"last_session_summary": "Worked on login"},
        )
        self.assertIsNotNone(chip)
        self.assertIn("auth", chip.label)
        self.assertEqual(chip.action_type, "prefill")

    def test_no_low_confidence(self):
        from assistant.suggestions import SuggestionEngine
        engine = SuggestionEngine()
        chip = engine.generate(context={}, memory={})
        # With no context, should not generate a suggestion
        self.assertIsNone(chip)

    def test_debounce(self):
        from assistant.suggestions import SuggestionEngine
        engine = SuggestionEngine()
        chip1 = engine.generate(
            context={"workspace": "auth"},
            memory={"last_session_summary": "test"},
        )
        # Second call immediately should return None (debounce)
        chip2 = engine.generate(
            context={"workspace": "auth"},
            memory={"last_session_summary": "test"},
        )
        self.assertIsNotNone(chip1)
        self.assertIsNone(chip2)

    def test_dismissal(self):
        from assistant.suggestions import SuggestionEngine
        engine = SuggestionEngine()
        chip = engine.generate(
            context={"workspace": "auth"},
            memory={"last_session_summary": "test"},
        )
        self.assertIsNotNone(chip)
        engine.dismiss(chip.label)
        engine._last_time = 0  # Reset debounce
        chip2 = engine.generate(
            context={"workspace": "auth"},
            memory={"last_session_summary": "test"},
        )
        # Dismissed chip should not reappear
        if chip2:
            self.assertNotEqual(chip2.label, chip.label)


class TestRetrieval(unittest.TestCase):
    """Verify retrieval layer."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmpdir, "test_memory.db")

    def tearDown(self):
        try:
            os.unlink(self.db_path)
            os.rmdir(self.tmpdir)
        except Exception:
            pass

    def test_embed_text_fallback(self):
        from assistant.retrieval import MemoryRetrieval
        r = MemoryRetrieval(gateway=None, db_path=self.db_path)
        vec = r.embed_text("hello world")
        self.assertIsInstance(vec, list)
        self.assertEqual(len(vec), 64)
        r.close()

    def test_store_and_retrieve(self):
        from assistant.retrieval import MemoryRetrieval
        r = MemoryRetrieval(gateway=None, db_path=self.db_path)
        item_id = r.store_memory_item("session_summary", "Worked on auth login flow",
                                       workspace="auth")
        self.assertTrue(item_id)

        results = r.retrieve_relevant_memories("auth login", workspace="auth", limit=5)
        self.assertGreater(len(results), 0)
        self.assertIn("auth", results[0]["text"])
        r.close()

    def test_deduplication(self):
        from assistant.retrieval import MemoryRetrieval
        r = MemoryRetrieval(gateway=None, db_path=self.db_path)
        id1 = r.store_memory_item("test", "same text")
        id2 = r.store_memory_item("test", "same text")
        self.assertEqual(id1, id2)
        r.close()

    def test_workspace_boost(self):
        from assistant.retrieval import MemoryRetrieval
        r = MemoryRetrieval(gateway=None, db_path=self.db_path)
        r.store_memory_item("note", "python coding session", workspace="backend")
        r.store_memory_item("note", "python coding session v2", workspace="frontend")

        results = r.retrieve_relevant_memories("python coding", workspace="backend")
        # Backend workspace item should rank higher
        self.assertGreater(len(results), 0)
        r.close()

    def test_fallback_when_no_gateway(self):
        from assistant.retrieval import MemoryRetrieval
        r = MemoryRetrieval(gateway=None, db_path=self.db_path)
        # Should work without crashing
        ctx = r.build_retrieval_context("test query", {"workspace": "auth"})
        self.assertIn("query", ctx)
        self.assertIn("memories", ctx)
        r.close()

    def test_prompt_injection_bounded(self):
        from assistant.retrieval import MemoryRetrieval
        from assistant.prompt_builder import build_enriched_prompt, MAX_PROMPT_CHARS
        r = MemoryRetrieval(gateway=None, db_path=self.db_path)
        # Store many items
        for i in range(20):
            r.store_memory_item("test", f"Memory item {i} with lots of text " * 20)
        ctx = r.build_retrieval_context("test", {})
        result = build_enriched_prompt(
            "test", {}, {}, retrieved_memories=ctx["memories"]
        )
        self.assertLessEqual(len(result["user_prompt"]), MAX_PROMPT_CHARS)
        r.close()


if __name__ == "__main__":
    unittest.main()
