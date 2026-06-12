#!/usr/bin/env python3
"""
test_phaseJ_model_router.py — Phase JΩ: Model Router Tests

Tests model routing logic, provider classification, cloud health checks,
and fallback behavior.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

import pytest


class TestModelRouter:
    """Tests for the ModelRouter class."""

    def _make_router(self, cloud_enabled=True):
        from assistant.model_router import ModelRouter
        return ModelRouter(cloud_enabled=cloud_enabled)

    def test_router_creation(self):
        router = self._make_router()
        assert router is not None
        assert router.cloud_enabled is True

    def test_default_routing_table(self):
        router = self._make_router()
        assert router.routing["live_assistant_primary"] == "gemma4:31b-cloud"
        assert router.routing["live_assistant_provider"] == "ollama_cloud"
        assert router.routing["local_fallback"] == "llama3.2:3b"
        assert router.routing["coding_local"] == "qwen2.5-coder:2.5b"
        assert router.routing["embedding_local"] == "nomic-embed-text"

    def test_conversation_routes_to_cloud(self):
        from assistant.model_router import ProviderClass
        router = self._make_router()
        route = router.route("conversation")
        assert route.provider == ProviderClass.OLLAMA_CLOUD
        assert route.model == "gemma4:31b-cloud"
        assert route.privacy_level == "redacted_cloud"

    def test_tool_execution_routes_local(self):
        from assistant.model_router import ProviderClass
        router = self._make_router()
        route = router.route("tool_execution")
        assert route.provider == ProviderClass.LOCAL_OLLAMA
        assert route.privacy_level == "local"

    def test_desktop_action_routes_local(self):
        from assistant.model_router import ProviderClass
        router = self._make_router()
        route = router.route("desktop_action")
        assert route.provider == ProviderClass.LOCAL_OLLAMA

    def test_time_travel_routes_local(self):
        from assistant.model_router import ProviderClass
        router = self._make_router()
        route = router.route("time_travel_restore")
        assert route.provider == ProviderClass.LOCAL_OLLAMA

    def test_triage_action_routes_local(self):
        from assistant.model_router import ProviderClass
        router = self._make_router()
        route = router.route("triage_action")
        assert route.provider == ProviderClass.LOCAL_OLLAMA

    def test_safety_classification_routes_local(self):
        from assistant.model_router import ProviderClass
        router = self._make_router()
        route = router.route("safety_classification")
        assert route.provider == ProviderClass.LOCAL_OLLAMA

    def test_embedding_always_local(self):
        from assistant.model_router import ProviderClass
        router = self._make_router()
        route = router.route("embedding")
        assert route.provider == ProviderClass.LOCAL_OLLAMA
        assert route.model == "nomic-embed-text"

    def test_cloud_disabled_fallback(self):
        from assistant.model_router import ProviderClass
        router = self._make_router(cloud_enabled=False)
        route = router.route("conversation")
        assert route.provider == ProviderClass.LOCAL_OLLAMA
        assert route.model == "llama3.2:3b"
        assert "disabled" in route.reason.lower() or "local" in route.reason.lower()

    def test_cloud_not_allowed_fallback(self):
        from assistant.model_router import ProviderClass
        router = self._make_router(cloud_enabled=True)
        route = router.route("conversation", cloud_allowed=False)
        assert route.provider == ProviderClass.LOCAL_OLLAMA

    def test_explanation_routes_cloud(self):
        from assistant.model_router import ProviderClass
        router = self._make_router()
        route = router.route("explanation")
        assert route.provider == ProviderClass.OLLAMA_CLOUD

    def test_summarization_routes_cloud(self):
        from assistant.model_router import ProviderClass
        router = self._make_router()
        route = router.route("summarization")
        assert route.provider == ProviderClass.OLLAMA_CLOUD

    def test_rewrite_routes_cloud(self):
        from assistant.model_router import ProviderClass
        router = self._make_router()
        route = router.route("rewrite")
        assert route.provider == ProviderClass.OLLAMA_CLOUD

    def test_fallback_model_set(self):
        router = self._make_router()
        route = router.route("conversation")
        assert route.fallback_model == "llama3.2:3b"

    def test_route_to_dict(self):
        router = self._make_router()
        route = router.route("conversation")
        d = route.to_dict()
        assert "model" in d
        assert "provider" in d
        assert "reason" in d
        assert d["provider"] == "ollama_cloud"

    def test_model_info(self):
        router = self._make_router()
        info = router.get_model_info()
        assert info["primary_model"] == "gemma4:31b-cloud"
        assert info["primary_provider"] == "ollama_cloud"
        assert info["cloud_enabled"] is True


class TestOllamaCloudProvider:
    """Tests for the OllamaCloudProvider class."""

    def test_provider_creation(self):
        from assistant.model_router import OllamaCloudProvider
        provider = OllamaCloudProvider()
        assert provider.model == "gemma4:31b-cloud"
        assert "127.0.0.1" in provider.base_url

    def test_provider_custom_model(self):
        from assistant.model_router import OllamaCloudProvider
        provider = OllamaCloudProvider(model="custom:model")
        assert provider.model == "custom:model"

    def test_health_check_structure(self):
        from assistant.model_router import OllamaCloudProvider
        provider = OllamaCloudProvider()
        # Health check will likely fail in test env but should not crash
        health = provider.check_health()
        assert "reachable" in health
        assert "model_available" in health
        assert "test_success" in health
        assert "latency_ms" in health


class TestProviderClass:
    """Tests for the ProviderClass enum."""

    def test_enum_values(self):
        from assistant.model_router import ProviderClass
        assert ProviderClass.LOCAL_OLLAMA.value == "local_ollama"
        assert ProviderClass.OLLAMA_CLOUD.value == "ollama_cloud"
        assert ProviderClass.EXTERNAL_CLOUD.value == "external_cloud"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
