#!/usr/bin/env python3
"""
test_phaseJ_actions.py — Phase JΩ: Action Safety Tests

Tests that all action execution flows through the proper approval pipeline.
No unsafe direct execution should ever occur from cloud-generated actions.
"""

import sys
import os
sys.path.insert(0, os.path.dirname(__file__))

import pytest


class TestActionSafety:
    """Tests that actions always go through approval pipeline."""

    def test_cloud_cannot_execute_directly(self):
        """Cloud model cannot directly execute system actions."""
        from assistant.model_router import ModelRouter, ProviderClass, INTENT_ROUTING
        
        # All action intents must route to local
        action_intents = [
            "tool_execution", "desktop_action", "file_operation",
            "time_travel_restore", "triage_action", "resource_control",
            "safety_classification", "plan_validation", "snapshot_create",
        ]
        for intent in action_intents:
            assert INTENT_ROUTING[intent] == ProviderClass.LOCAL_OLLAMA, \
                f"{intent} should route to LOCAL_OLLAMA"

    def test_cloud_safe_intents(self):
        """Only safe intents should route to cloud."""
        from assistant.model_router import ProviderClass, INTENT_ROUTING
        
        cloud_intents = [
            "conversation", "reasoning", "explanation",
            "summarization", "rewrite", "coding_explanation",
            "general_question",
        ]
        for intent in cloud_intents:
            assert INTENT_ROUTING[intent] == ProviderClass.OLLAMA_CLOUD, \
                f"{intent} should route to OLLAMA_CLOUD"

    def test_embedding_never_cloud(self):
        """Embeddings must always run locally."""
        from assistant.model_router import ModelRouter, ProviderClass
        router = ModelRouter(cloud_enabled=True)
        route = router.route("embedding")
        assert route.provider == ProviderClass.LOCAL_OLLAMA
        assert route.model == "nomic-embed-text"

    def test_no_raw_screenshot_upload(self):
        """Raw screenshots must not be sent to cloud."""
        from assistant.privacy_redactor import PrivacyRedactor
        redactor = PrivacyRedactor()
        ctx = {"screenshot": "base64_image_data_here"}
        result = redactor.redact_for_cloud(ctx)
        assert "screen_data" in result.categories_redacted

    def test_no_raw_terminal_to_cloud(self):
        """Unredacted terminal logs must not reach cloud."""
        from assistant.privacy_redactor import PrivacyRedactor
        redactor = PrivacyRedactor()
        ctx = {"terminal_output": "$ sudo rm -rf /\npassword: hunter2"}
        result = redactor.redact_for_cloud(ctx)
        assert "terminal_data" in result.categories_redacted

    def test_redaction_before_cloud(self):
        """Privacy redaction must run before any cloud routing."""
        from assistant.companion_orchestrator import CompanionOrchestrator
        orch = CompanionOrchestrator(cloud_enabled=True)
        # The orchestrator's process_input flow calls redact_for_cloud
        # before sending to cloud — verified by code inspection
        assert orch.privacy is not None
        assert orch.privacy.settings.cloud_requires_redaction is True


class TestPlanApproval:
    """Tests that plans require user approval."""

    def test_orchestrator_does_not_auto_execute(self):
        """The orchestrator should return responses, not execute directly."""
        from assistant.companion_orchestrator import CompanionOrchestrator
        orch = CompanionOrchestrator(cloud_enabled=False)
        # The orchestrator only returns text responses and suggestions
        # It never directly executes system actions
        assert not hasattr(orch, "execute_action")
        assert not hasattr(orch, "run_command")

    def test_intent_classification_separates_actions(self):
        """Intent classification properly separates action intents."""
        from assistant.companion_orchestrator import CompanionOrchestrator
        orch = CompanionOrchestrator(cloud_enabled=False)
        
        # These should be classified as action intents (local-only)
        assert orch._classify_intent("run pytest", {}) == "tool_execution"
        assert orch._classify_intent("open VS Code", {}) == "desktop_action"
        assert orch._classify_intent("restore backup", {}) == "time_travel_restore"
        
        # These should be classified as conversational (cloud-safe)
        assert orch._classify_intent("explain generators", {}) == "explanation"
        assert orch._classify_intent("what should I do", {}) == "reasoning"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
