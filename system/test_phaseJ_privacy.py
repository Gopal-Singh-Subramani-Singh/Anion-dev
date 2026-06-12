#!/usr/bin/env python3
"""
test_phaseJ_privacy.py — Phase JΩ: Privacy Redactor Tests

Tests privacy redaction gate, cloud safety classification, and sensitive pattern detection.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

import pytest


class TestPrivacyRedactor:
    """Tests for the PrivacyRedactor class."""

    def _make_redactor(self, **kwargs):
        from assistant.privacy_redactor import PrivacyRedactor, PrivacySettings
        settings = PrivacySettings(**kwargs)
        return PrivacyRedactor(settings=settings)

    def test_redactor_creation(self):
        redactor = self._make_redactor()
        assert redactor is not None
        assert redactor.settings.cloud_enabled is True
        assert redactor.settings.cloud_requires_redaction is True

    def test_redact_filesystem_paths(self):
        redactor = self._make_redactor()
        context = {
            "query": "Help me with this file",
            "filesystem_paths": "/home/user/.ssh/id_rsa, /etc/passwd",
        }
        result = redactor.redact_for_cloud(context)
        assert result.is_safe_for_cloud
        assert "filesystem_paths" in result.categories_redacted
        assert "/home/user" not in result.redacted_text

    def test_redact_memory_data(self):
        redactor = self._make_redactor()
        context = {
            "query": "What did I do?",
            "memory_raw": "sensitive memory contents here",
        }
        result = redactor.redact_for_cloud(context)
        assert "memory_data" in result.categories_redacted

    def test_redact_terminal_data(self):
        redactor = self._make_redactor()
        context = {
            "terminal_log": "$ sudo apt install something\npassword: xxx",
        }
        result = redactor.redact_for_cloud(context)
        assert "terminal_data" in result.categories_redacted

    def test_redact_screen_data(self):
        redactor = self._make_redactor()
        context = {
            "screen_text": "Visible text from browser",
        }
        result = redactor.redact_for_cloud(context)
        assert "screen_data" in result.categories_redacted

    def test_allow_screen_when_opted_in(self):
        redactor = self._make_redactor(allow_screen_context_to_cloud=True)
        context = {
            "screen_text": "Visible text from browser",
        }
        result = redactor.redact_for_cloud(context)
        assert "screen_data" not in result.categories_redacted

    def test_cloud_disabled_blocks_all(self):
        redactor = self._make_redactor(cloud_enabled=False)
        context = {"query": "Hello"}
        result = redactor.redact_for_cloud(context)
        assert not result.is_safe_for_cloud

    def test_sensitive_pattern_emails(self):
        redactor = self._make_redactor()
        context = {
            "query": "Send to user@example.com",
        }
        result = redactor.redact_for_cloud(context)
        assert "[REDACTED]" in result.redacted_text or result.redactions_applied > 0

    def test_sensitive_pattern_api_keys(self):
        redactor = self._make_redactor()
        context = {
            "query": "api_key=sk-1234567890abcdef",
        }
        result = redactor.redact_for_cloud(context)
        assert "[REDACTED]" in result.redacted_text

    def test_sensitive_app_exclusion(self):
        redactor = self._make_redactor()
        context = {
            "active_app": "keepassxc",
            "visible_text": "password entry",
        }
        result = redactor.redact_for_cloud(context)
        assert "sensitive_app" in result.categories_redacted

    def test_is_query_safe_for_cloud(self):
        redactor = self._make_redactor()
        assert redactor.is_query_safe_for_cloud("What is Python?")
        assert not redactor.is_query_safe_for_cloud("api_key=sk-12345")

    def test_classify_intent_routing_local(self):
        redactor = self._make_redactor()
        assert redactor.classify_intent_routing("tool_execution") == "local"
        assert redactor.classify_intent_routing("desktop_action") == "local"
        assert redactor.classify_intent_routing("time_travel_restore") == "local"

    def test_classify_intent_routing_cloud(self):
        redactor = self._make_redactor()
        assert redactor.classify_intent_routing("conversation") == "cloud"
        assert redactor.classify_intent_routing("explanation") == "cloud"
        assert redactor.classify_intent_routing("summarization") == "cloud"

    def test_privacy_settings_from_dict(self):
        from assistant.privacy_redactor import PrivacySettings
        d = {
            "cloud_enabled": False,
            "cloud_model": "test-model",
            "allow_screen_context_to_cloud": True,
        }
        settings = PrivacySettings.from_dict(d)
        assert settings.cloud_enabled is False
        assert settings.cloud_model == "test-model"
        assert settings.allow_screen_context_to_cloud is True

    def test_redaction_result_to_dict(self):
        from assistant.privacy_redactor import RedactionResult
        result = RedactionResult(redactions_applied=3, categories_redacted=["a", "b"])
        d = result.to_dict()
        assert d["redactions_applied"] == 3
        assert len(d["categories_redacted"]) == 2


class TestSensitivePatterns:
    """Test specific sensitive pattern detection."""

    def _make_redactor(self):
        from assistant.privacy_redactor import PrivacyRedactor
        return PrivacyRedactor()

    def test_credit_card_pattern(self):
        redactor = self._make_redactor()
        assert not redactor.is_query_safe_for_cloud("My card is 4111-1111-1111-1111")

    def test_ssh_key_pattern(self):
        redactor = self._make_redactor()
        text = "ssh-rsa AAAAB3NzaC1yc2E user@host"
        context = {"data": text}
        result = redactor.redact_for_cloud(context)
        assert "[REDACTED]" in result.redacted_text

    def test_safe_query_passes(self):
        redactor = self._make_redactor()
        assert redactor.is_query_safe_for_cloud("Explain how Python generators work")
        assert redactor.is_query_safe_for_cloud("What should I do next?")


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
