#!/usr/bin/env python3
"""
assistant/privacy_redactor.py — Phase JΩ: Privacy Redaction Gate

Ensures sensitive context is stripped before routing to cloud models.
All cloud-bound payloads pass through this gate. Local inference bypasses it.

Categories of sensitive data:
- Raw filesystem paths
- Memory database contents
- Semantic index raw data
- Selected text from sensitive apps
- Password/banking content
- Raw screenshots
- Unredacted terminal logs
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set


# ── Sensitive Patterns ──

_HOME = os.path.expanduser("~")
_SENSITIVE_PATH_PREFIXES = {
    _HOME,
    "/etc/",
    "/root/",
    "/var/",
    "/tmp/",
}

_SENSITIVE_APP_NAMES = {
    "keepassxc", "keepass", "bitwarden", "1password",
    "gnome-keyring", "seahorse",
    "firefox-private", "tor-browser",
    "ledger", "electrum", "bitcoin",
    "signal", "telegram",
}

_SENSITIVE_PATTERNS = [
    re.compile(r"password\s*[:=]\s*\S+", re.IGNORECASE),
    re.compile(r"api[_-]?key\s*[:=]\s*\S+", re.IGNORECASE),
    re.compile(r"token\s*[:=]\s*\S+", re.IGNORECASE),
    re.compile(r"secret\s*[:=]\s*\S+", re.IGNORECASE),
    re.compile(r"ssh-rsa\s+\S+", re.IGNORECASE),
    re.compile(r"-----BEGIN\s+(RSA|DSA|EC|OPENSSH)?\s*PRIVATE KEY-----"),
    re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b"),
    re.compile(r"\b\d{4}[\s-]?\d{4}[\s-]?\d{4}[\s-]?\d{4}\b"),  # credit card
    re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),  # SSN pattern
]


@dataclass
class RedactionResult:
    """Result of a privacy redaction pass."""
    original_length: int = 0
    redacted_length: int = 0
    redactions_applied: int = 0
    categories_redacted: List[str] = field(default_factory=list)
    is_safe_for_cloud: bool = True
    redacted_text: str = ""
    warnings: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "original_length": self.original_length,
            "redacted_length": self.redacted_length,
            "redactions_applied": self.redactions_applied,
            "categories_redacted": self.categories_redacted,
            "is_safe_for_cloud": self.is_safe_for_cloud,
            "warnings": self.warnings,
        }


@dataclass
class PrivacySettings:
    """User-controlled privacy gates."""
    cloud_enabled: bool = True
    cloud_provider: str = "ollama_cloud"
    cloud_model: str = "gemma4:31b-cloud"
    allow_screen_context_to_cloud: bool = False
    allow_file_context_to_cloud: bool = False
    allow_memory_context_to_cloud: bool = False
    allow_terminal_context_to_cloud: bool = False
    cloud_requires_redaction: bool = True

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "PrivacySettings":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})

    def to_dict(self) -> Dict[str, Any]:
        return {
            "cloud_enabled": self.cloud_enabled,
            "cloud_provider": self.cloud_provider,
            "cloud_model": self.cloud_model,
            "allow_screen_context_to_cloud": self.allow_screen_context_to_cloud,
            "allow_file_context_to_cloud": self.allow_file_context_to_cloud,
            "allow_memory_context_to_cloud": self.allow_memory_context_to_cloud,
            "allow_terminal_context_to_cloud": self.allow_terminal_context_to_cloud,
            "cloud_requires_redaction": self.cloud_requires_redaction,
        }


class PrivacyRedactor:
    """
    Privacy gate for cloud inference.
    
    All context must pass through redact_for_cloud() before being sent
    to any cloud-backed model (including ollama_cloud models like gemma4:31b-cloud).
    """

    def __init__(self, settings: Optional[PrivacySettings] = None):
        self.settings = settings or PrivacySettings()
        self._excluded_apps: Set[str] = set(_SENSITIVE_APP_NAMES)

    def redact_for_cloud(self, context: Dict[str, Any]) -> RedactionResult:
        """
        Redact sensitive content from a context dict before cloud routing.
        
        Returns a RedactionResult with the cleaned context as redacted_text.
        """
        result = RedactionResult()
        safe_parts: List[str] = []
        categories: Set[str] = set()

        # Check if cloud is even enabled
        if not self.settings.cloud_enabled:
            result.is_safe_for_cloud = False
            result.warnings.append("Cloud inference is disabled in settings.")
            return result

        # Process each context field
        for key, value in context.items():
            if value is None:
                continue

            text = str(value) if not isinstance(value, str) else value
            result.original_length += len(text)

            # Gate: filesystem paths
            if key in ("filesystem_paths", "raw_paths", "file_list", "key_files"):
                if not self.settings.allow_file_context_to_cloud:
                    categories.add("filesystem_paths")
                    result.redactions_applied += 1
                    safe_parts.append(f"[{key}: redacted — {len(text)} chars of file paths]")
                    continue

            # Gate: memory/semantic index
            if key in ("memory_raw", "semantic_index", "raw_memories", "episodic_raw"):
                if not self.settings.allow_memory_context_to_cloud:
                    categories.add("memory_data")
                    result.redactions_applied += 1
                    safe_parts.append(f"[{key}: redacted — private memory data]")
                    continue

            # Gate: terminal logs
            if key in ("terminal_log", "terminal_output", "shell_history"):
                if not self.settings.allow_terminal_context_to_cloud:
                    categories.add("terminal_data")
                    result.redactions_applied += 1
                    safe_parts.append(f"[{key}: redacted — terminal output]")
                    continue

            # Gate: screen context
            if key in ("screen_text", "screenshot", "ocr_text", "visible_text", "selected_text"):
                if not self.settings.allow_screen_context_to_cloud:
                    categories.add("screen_data")
                    result.redactions_applied += 1
                    safe_parts.append(f"[{key}: redacted — screen content]")
                    continue

            # Check for sensitive app
            active_app = context.get("active_app", "").lower()
            if active_app in self._excluded_apps:
                categories.add("sensitive_app")
                result.redactions_applied += 1
                result.warnings.append(f"Active app '{active_app}' is in the exclusion list.")
                safe_parts.append(f"[{key}: redacted — sensitive app context]")
                continue

            # Apply pattern-based redaction if required
            if self.settings.cloud_requires_redaction:
                cleaned = self._redact_patterns(text)
                if cleaned != text:
                    categories.add("pattern_match")
                    result.redactions_applied += 1
                safe_parts.append(f"{key}: {cleaned}")
            else:
                safe_parts.append(f"{key}: {text}")

        result.redacted_text = "\n".join(safe_parts)
        result.redacted_length = len(result.redacted_text)
        result.categories_redacted = sorted(categories)
        result.is_safe_for_cloud = True

        # If too much was redacted, flag it
        if result.original_length > 0:
            ratio = result.redacted_length / result.original_length
            if ratio < 0.3 and result.redactions_applied > 2:
                result.warnings.append(
                    "Heavy redaction applied. Consider handling locally for better results."
                )

        return result

    def _redact_patterns(self, text: str) -> str:
        """Apply regex-based redaction to text."""
        cleaned = text

        # Redact filesystem paths
        cleaned = re.sub(
            re.escape(_HOME) + r"/[^\s\"']+",
            "[PATH_REDACTED]",
            cleaned
        )

        # Redact sensitive patterns
        for pattern in _SENSITIVE_PATTERNS:
            cleaned = pattern.sub("[REDACTED]", cleaned)

        return cleaned

    def is_query_safe_for_cloud(self, query: str) -> bool:
        """Quick check if a user query is safe to send to cloud."""
        if not self.settings.cloud_enabled:
            return False
        # Check for embedded secrets
        for pattern in _SENSITIVE_PATTERNS:
            if pattern.search(query):
                return False
        # Check for raw path references
        if _HOME in query:
            return False
        return True

    def classify_intent_routing(self, intent: str) -> str:
        """
        Classify whether an intent should route to cloud or stay local.
        
        Returns: 'cloud', 'local', or 'ask_user'
        """
        # Always local intents
        local_only = {
            "tool_execution", "desktop_action", "file_operation",
            "time_travel_restore", "triage_action", "resource_control",
            "safety_classification", "plan_validation", "snapshot_create",
        }
        if intent in local_only:
            return "local"

        # Cloud-safe intents (after redaction)
        cloud_safe = {
            "conversation", "reasoning", "explanation",
            "summarization", "rewrite", "coding_explanation",
            "general_question",
        }
        if intent in cloud_safe and self.settings.cloud_enabled:
            return "cloud"

        # Mixed intents — need to ask
        return "ask_user"
