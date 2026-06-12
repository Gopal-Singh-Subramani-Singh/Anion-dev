#!/usr/bin/env python3
"""
test_phaseJ_context.py — Phase JΩ: Context Resolution Tests

Tests deep context extraction, semantic thread integration, and context injection.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

import pytest


class TestCompanionOrchestrator:
    """Tests for the CompanionOrchestrator context handling."""

    def _make_orchestrator(self):
        from assistant.companion_orchestrator import CompanionOrchestrator
        return CompanionOrchestrator(cloud_enabled=False)  # Local only for tests

    def test_orchestrator_creation(self):
        orch = self._make_orchestrator()
        assert orch is not None
        assert orch.state.mode == "ambient"

    def test_intent_classification_desktop(self):
        orch = self._make_orchestrator()
        assert orch._classify_intent("open vs code", {}) == "desktop_action"
        assert orch._classify_intent("launch terminal", {}) == "desktop_action"

    def test_intent_classification_snapshot(self):
        orch = self._make_orchestrator()
        assert orch._classify_intent("snapshot this", {}) == "snapshot_create"
        assert orch._classify_intent("backup my work", {}) == "snapshot_create"

    def test_intent_classification_restore(self):
        orch = self._make_orchestrator()
        assert orch._classify_intent("restore from backup", {}) == "time_travel_restore"
        assert orch._classify_intent("undo last change", {}) == "time_travel_restore"

    def test_intent_classification_triage(self):
        orch = self._make_orchestrator()
        assert orch._classify_intent("cleanup old files", {}) == "triage_action"

    def test_intent_classification_tool(self):
        orch = self._make_orchestrator()
        assert orch._classify_intent("run the tests", {}) == "tool_execution"
        assert orch._classify_intent("execute build", {}) == "tool_execution"

    def test_intent_classification_explanation(self):
        orch = self._make_orchestrator()
        assert orch._classify_intent("explain this error", {}) == "explanation"
        assert orch._classify_intent("what is python", {}) == "explanation"

    def test_intent_classification_summarize(self):
        orch = self._make_orchestrator()
        assert orch._classify_intent("summarize the changes", {}) == "summarization"

    def test_intent_classification_rewrite(self):
        orch = self._make_orchestrator()
        assert orch._classify_intent("rewrite this paragraph", {}) == "rewrite"

    def test_intent_classification_continue(self):
        orch = self._make_orchestrator()
        assert orch._classify_intent("continue my work", {}) == "conversation"
        assert orch._classify_intent("pick up where I left off", {}) == "conversation"

    def test_intent_classification_reasoning(self):
        orch = self._make_orchestrator()
        assert orch._classify_intent("what should I do next", {}) == "reasoning"

    def test_system_prompt_includes_identity(self):
        orch = self._make_orchestrator()
        prompt = orch._build_system_prompt({})
        assert "Anion" in prompt
        assert "calm" in prompt or "intelligent" in prompt

    def test_system_prompt_includes_thread(self):
        orch = self._make_orchestrator()
        prompt = orch._build_system_prompt({"active_thread": "semantic-filesystem"})
        assert "semantic-filesystem" in prompt

    def test_system_prompt_includes_goal(self):
        orch = self._make_orchestrator()
        prompt = orch._build_system_prompt({"active_goal": "Finish Model Hub"})
        assert "Finish Model Hub" in prompt


class TestSuggestionGeneration:
    """Tests for contextual suggestion generation."""

    def _make_orchestrator(self):
        from assistant.companion_orchestrator import CompanionOrchestrator
        return CompanionOrchestrator(cloud_enabled=False)

    def test_max_three_suggestions(self):
        orch = self._make_orchestrator()
        ctx = {
            "active_thread": "semantic-filesystem",
            "active_goal": "Finish Semantic FS",
            "current_blocker": "Thread merge instability",
            "visible_error": "AssertionError",
            "recent_continuity": "Working on audit",
            "cpu_percent": 95,
        }
        suggestions = orch._generate_suggestions(ctx)
        assert len(suggestions) <= 3

    def test_thread_suggestion(self):
        orch = self._make_orchestrator()
        ctx = {"active_thread": "neural-atlas"}
        suggestions = orch._generate_suggestions(ctx)
        thread_suggestions = [s for s in suggestions if s.source == "thread"]
        assert len(thread_suggestions) >= 1
        assert "neural-atlas" in thread_suggestions[0].label

    def test_error_suggestion(self):
        orch = self._make_orchestrator()
        ctx = {"visible_error": "TypeError: foo is not a function"}
        suggestions = orch._generate_suggestions(ctx)
        error_suggestions = [s for s in suggestions if s.source == "error"]
        assert len(error_suggestions) >= 1

    def test_suppress_during_deep_focus(self):
        orch = self._make_orchestrator()
        ctx = {"deep_focus": True, "active_thread": "test"}
        suggestions = orch._generate_suggestions(ctx)
        assert len(suggestions) == 0

    def test_no_generic_suggestions(self):
        orch = self._make_orchestrator()
        suggestions = orch._generate_suggestions({})
        # With no context, suggestions should still be grounded
        for s in suggestions:
            assert s.source != "generic"


class TestCompanionState:
    """Tests for companion state management."""

    def test_companion_state_to_dict(self):
        from assistant.companion_orchestrator import CompanionState
        state = CompanionState()
        d = state.to_dict()
        assert "mode" in d
        assert "conversation" in d
        assert "suggestions" in d
        assert "voice_state" in d

    def test_companion_message_to_dict(self):
        from assistant.companion_orchestrator import CompanionMessage
        msg = CompanionMessage(
            id="test-1", role="assistant", content="Hello",
            model_used="gemma4:31b-cloud", provider="ollama_cloud",
        )
        d = msg.to_dict()
        assert d["model_used"] == "gemma4:31b-cloud"
        assert d["provider"] == "ollama_cloud"

    def test_companion_suggestion_to_dict(self):
        from assistant.companion_orchestrator import CompanionSuggestion
        s = CompanionSuggestion(
            label="Continue work", action="Continue semantic-filesystem",
            source="thread", confidence=0.9,
        )
        d = s.to_dict()
        assert d["label"] == "Continue work"
        assert d["source"] == "thread"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
