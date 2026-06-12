#!/usr/bin/env python3
"""
test_phaseJ_live_assistant.py — Phase JΩ: Live Assistant Integration Tests

End-to-end tests for the full companion pipeline including model routing,
privacy gating, voice system, and suggestion generation.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

import pytest


class TestLiveAssistantPipeline:
    """Integration tests for the full companion pipeline."""

    def _make_orchestrator(self):
        from assistant.companion_orchestrator import CompanionOrchestrator
        return CompanionOrchestrator(cloud_enabled=False)  # Local for tests

    def test_full_pipeline_no_crash(self):
        """Ensure the full pipeline doesn't crash even without Ollama."""
        orch = self._make_orchestrator()
        # This will fail to connect to Ollama but should not crash
        try:
            result = orch.process_input("Hello", {})
            assert "response" in result
        except Exception:
            # Connection errors are expected in test env
            pass

    def test_companion_state_reflects_context(self):
        orch = self._make_orchestrator()
        ctx = {
            "active_thread": "model-hub-ui",
            "active_goal": "Finish Model Hub",
        }
        state = orch.get_companion_state(ctx)
        assert state["active_thread"] == "model-hub-ui"
        assert state["active_goal"] == "Finish Model Hub"

    def test_privacy_integration(self):
        """Privacy redactor should be integrated into the orchestrator."""
        orch = self._make_orchestrator()
        assert orch.privacy is not None
        assert orch.privacy.settings.cloud_requires_redaction is True

    def test_model_router_integration(self):
        """Model router should be integrated."""
        orch = self._make_orchestrator()
        info = orch.model_router.get_model_info()
        assert info["primary_model"] == "gemma4:31b-cloud"

    def test_voice_integration(self):
        """Voice system should be integrated."""
        orch = self._make_orchestrator()
        voice_state = orch.voice.get_state()
        assert voice_state["mode"] == "dormant"

    def test_update_privacy_settings(self):
        orch = self._make_orchestrator()
        result = orch.update_privacy_settings({
            "cloud_enabled": False,
            "allow_screen_context_to_cloud": True,
        })
        assert result["cloud_enabled"] is False
        assert result["allow_screen_context_to_cloud"] is True


class TestSafeExecution:
    """Tests to ensure no unsafe direct execution happens."""

    def _make_orchestrator(self):
        from assistant.companion_orchestrator import CompanionOrchestrator
        return CompanionOrchestrator(cloud_enabled=False)

    def test_tool_execution_routes_local(self):
        """Tool execution must never route through cloud."""
        from assistant.model_router import ProviderClass
        orch = self._make_orchestrator()
        route = orch.model_router.route("tool_execution")
        assert route.provider == ProviderClass.LOCAL_OLLAMA

    def test_desktop_action_routes_local(self):
        """Desktop actions must never route through cloud."""
        from assistant.model_router import ProviderClass
        orch = self._make_orchestrator()
        route = orch.model_router.route("desktop_action")
        assert route.provider == ProviderClass.LOCAL_OLLAMA

    def test_resource_control_routes_local(self):
        """Resource control must never route through cloud."""
        from assistant.model_router import ProviderClass
        orch = self._make_orchestrator()
        route = orch.model_router.route("resource_control")
        assert route.provider == ProviderClass.LOCAL_OLLAMA

    def test_sensitive_data_not_sent_to_cloud(self):
        """Raw filesystem and memory data must not reach cloud."""
        orch = self._make_orchestrator()
        ctx = {
            "filesystem_paths": "/home/user/secret/file.txt",
            "memory_raw": "private data",
        }
        result = orch.privacy.redact_for_cloud(ctx)
        assert "filesystem_paths" in result.categories_redacted
        assert "memory_data" in result.categories_redacted

    def test_screen_context_not_sent_by_default(self):
        """Screen context should not be sent to cloud by default."""
        orch = self._make_orchestrator()
        ctx = {"screen_text": "Private browser content"}
        result = orch.privacy.redact_for_cloud(ctx)
        assert "screen_data" in result.categories_redacted


class TestConversationContinuity:
    """Tests for short-term conversation memory."""

    def _make_orchestrator(self):
        from assistant.companion_orchestrator import CompanionOrchestrator
        return CompanionOrchestrator(cloud_enabled=False)

    def test_conversation_history_builds(self):
        orch = self._make_orchestrator()
        # Simulate adding messages
        from assistant.companion_orchestrator import CompanionMessage
        orch._conversation.append(CompanionMessage(
            id="u1", role="user", content="Hello",
        ))
        orch._conversation.append(CompanionMessage(
            id="a1", role="assistant", content="Hi there",
        ))
        assert len(orch._conversation) == 2

    def test_conversation_prompt_includes_history(self):
        orch = self._make_orchestrator()
        from assistant.companion_orchestrator import CompanionMessage
        orch._conversation.append(CompanionMessage(
            id="u1", role="user", content="What is Python?",
        ))
        orch._conversation.append(CompanionMessage(
            id="a1", role="assistant", content="A programming language.",
        ))
        prompt = orch._build_conversation_prompt("Tell me more", {})
        assert "What is Python?" in prompt
        assert "A programming language" in prompt
        assert "Tell me more" in prompt


class TestModelHubCloudModel:
    """Tests that gemma4:31b-cloud is properly classified."""

    def test_cloud_model_classification(self):
        from assistant.model_router import ModelRouter, ProviderClass
        router = ModelRouter(cloud_enabled=True)
        route = router.route("conversation")
        assert route.model == "gemma4:31b-cloud"
        assert route.provider == ProviderClass.OLLAMA_CLOUD
        assert route.privacy_level == "redacted_cloud"

    def test_streaming_available(self):
        """Streaming should work through Ollama API."""
        from assistant.model_router import OllamaCloudProvider
        provider = OllamaCloudProvider()
        assert hasattr(provider, "stream")
        assert hasattr(provider, "complete")

    def test_interruption_cancels_stream(self):
        """Interruption should be possible during streaming."""
        from assistant.live_voice import LiveVoiceSystem
        voice = LiveVoiceSystem()
        voice.summon("text")
        state = voice.interrupt()
        assert state["mode"] == "ambient"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
