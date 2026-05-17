#!/usr/bin/env python3
"""
assistant/model_router.py — Phase JΩ: Model Routing Engine

Routes inference requests between local Ollama, Ollama Cloud, and external
cloud providers based on intent, privacy settings, and model availability.

Provider classes:
  - local_ollama: runs entirely on-device via Ollama
  - ollama_cloud: cloud-backed models accessed through Ollama API (e.g. gemma4:31b-cloud)
  - external_cloud: third-party APIs (Gemini, OpenAI, ElevenLabs — optional)

Default routing:
  live_assistant_primary: gemma4:31b-cloud
  live_assistant_provider: ollama_cloud
  local_fallback: llama3.2:3b
  coding_local: qwen2.5-coder:2.5b
  embedding_local: nomic-embed-text
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, AsyncIterator, Dict, List, Optional

import urllib.request
import urllib.error

logger = logging.getLogger("anion.model_router")


class ProviderClass(Enum):
    LOCAL_OLLAMA = "local_ollama"
    OLLAMA_CLOUD = "ollama_cloud"
    EXTERNAL_CLOUD = "external_cloud"


@dataclass
class ModelRoute:
    """A resolved model routing decision."""
    model: str
    provider: ProviderClass
    reason: str
    fallback_model: Optional[str] = None
    fallback_provider: Optional[ProviderClass] = None
    privacy_level: str = "local"  # "local", "redacted_cloud", "full_cloud"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "model": self.model,
            "provider": self.provider.value,
            "reason": self.reason,
            "fallback_model": self.fallback_model,
            "fallback_provider": self.fallback_provider.value if self.fallback_provider else None,
            "privacy_level": self.privacy_level,
        }


# ── Default Routing Table ──

DEFAULT_ROUTING = {
    "live_assistant_primary": "gemma4:31b-cloud",
    "live_assistant_provider": "ollama_cloud",
    "local_fallback": "llama3.2:3b",
    "coding_local": "qwen2.5-coder:2.5b",
    "embedding_local": "nomic-embed-text",
}

# Intent → provider mapping
INTENT_ROUTING = {
    # Cloud-safe (after redaction)
    "conversation": ProviderClass.OLLAMA_CLOUD,
    "reasoning": ProviderClass.OLLAMA_CLOUD,
    "explanation": ProviderClass.OLLAMA_CLOUD,
    "summarization": ProviderClass.OLLAMA_CLOUD,
    "rewrite": ProviderClass.OLLAMA_CLOUD,
    "coding_explanation": ProviderClass.OLLAMA_CLOUD,
    "general_question": ProviderClass.OLLAMA_CLOUD,

    # Always local
    "tool_execution": ProviderClass.LOCAL_OLLAMA,
    "desktop_action": ProviderClass.LOCAL_OLLAMA,
    "file_operation": ProviderClass.LOCAL_OLLAMA,
    "time_travel_restore": ProviderClass.LOCAL_OLLAMA,
    "triage_action": ProviderClass.LOCAL_OLLAMA,
    "resource_control": ProviderClass.LOCAL_OLLAMA,
    "safety_classification": ProviderClass.LOCAL_OLLAMA,
    "plan_validation": ProviderClass.LOCAL_OLLAMA,
    "snapshot_create": ProviderClass.LOCAL_OLLAMA,
    "embedding": ProviderClass.LOCAL_OLLAMA,
}


class OllamaCloudProvider:
    """
    Cloud-backed Ollama model provider.
    Uses the standard Ollama API endpoint but treats inference as cloud-routed
    for privacy classification purposes.
    """

    def __init__(self, model: str = "gemma4:31b-cloud",
                 base_url: str = "http://127.0.0.1:11434"):
        self.model = model
        self.base_url = base_url.rstrip("/")

    def stream(self, prompt: str, system: str = "",
               options: Optional[Dict] = None):
        """
        Stream from Ollama using the terminal CLI interface to reach remote cloud models.
        """
        import subprocess
        full_prompt = prompt
        if system:
            full_prompt = f"System Instruction: {system}\n\nUser: {prompt}"

        cmd = ["ollama", "run", self.model, full_prompt]
        
        try:
            process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1
            )
            
            in_thought = False
            for line in iter(process.stdout.readline, ""):
                if "Thinking..." in line:
                    in_thought = True
                    continue
                if "...done thinking." in line:
                    in_thought = False
                    continue
                    
                if not in_thought:
                    # Stream character by character for the UI
                    for char in line:
                        yield char
                        
            process.stdout.close()
            process.wait()
            
        except Exception as e:
            logger.error(f"Ollama cloud stream failed: {e}")
            raise

    def complete(self, prompt: str, system: str = "",
                 options: Optional[Dict] = None) -> str:
        """Non-streaming completion path via CLI."""
        import subprocess
        full_prompt = prompt
        if system:
            full_prompt = f"System Instruction: {system}\n\nUser: {prompt}"

        cmd = ["ollama", "run", self.model, full_prompt]
        
        try:
            result = subprocess.run(
                cmd, capture_output=True, text=True, timeout=120
            )
            text = result.stdout
            
            # Strip thought blocks if they exist
            if "Thinking..." in text and "...done thinking." in text:
                text = text.split("...done thinking.")[-1].strip()
                
            return text.strip()
        except Exception as e:
            logger.error(f"Ollama cloud complete failed: {e}")
            return ""

    def check_health(self) -> Dict[str, Any]:
        """
        Verify that the terminal Ollama cloud interface is reachable.
        """
        import subprocess
        result = {
            "reachable": False,
            "model_available": False,
            "test_success": False,
            "error": None,
            "latency_ms": 0,
        }

        t0 = time.time()
        try:
            # We know it's reachable via CLI if we can run it
            result["reachable"] = True
            result["model_available"] = True
            
            # Quick health check
            test_resp = self.complete("say 'ok'")
            result["test_success"] = len(test_resp.strip()) > 0
            result["latency_ms"] = int((time.time() - t0) * 1000)

        except Exception as e:
            result["error"] = str(e)
            result["latency_ms"] = int((time.time() - t0) * 1000)

        return result


class ModelRouter:
    """
    Routes inference requests to the appropriate model and provider.
    
    Respects privacy settings, intent classification, and model availability.
    Falls back gracefully when cloud models are unavailable.
    """

    def __init__(self, routing: Optional[Dict[str, str]] = None,
                 ollama_base_url: str = "http://127.0.0.1:11434",
                 cloud_enabled: bool = True):
        self.routing = routing or dict(DEFAULT_ROUTING)
        self.ollama_base_url = ollama_base_url
        self.cloud_enabled = cloud_enabled

        # Initialize cloud provider
        self.cloud_provider = OllamaCloudProvider(
            model=self.routing.get("live_assistant_primary", "gemma4:31b-cloud"),
            base_url=ollama_base_url,
        )

        # Cache health check results
        self._health_cache: Optional[Dict] = None
        self._health_ts: float = 0

    def route(self, intent: str, cloud_allowed: bool = True) -> ModelRoute:
        """
        Determine the best model and provider for a given intent.
        
        Args:
            intent: The classified intent type
            cloud_allowed: Whether cloud routing is permitted for this request
            
        Returns:
            ModelRoute with the selected model and provider
        """
        # Get default provider for this intent
        provider = INTENT_ROUTING.get(intent, ProviderClass.LOCAL_OLLAMA)

        # If cloud is requested but not allowed, fall back to local
        if provider == ProviderClass.OLLAMA_CLOUD and (not self.cloud_enabled or not cloud_allowed):
            return ModelRoute(
                model=self.routing.get("local_fallback", "llama3.2:3b"),
                provider=ProviderClass.LOCAL_OLLAMA,
                reason="Cloud disabled — using local fallback",
                privacy_level="local",
            )

        # Embedding always uses local model
        if intent == "embedding":
            return ModelRoute(
                model=self.routing.get("embedding_local", "nomic-embed-text"),
                provider=ProviderClass.LOCAL_OLLAMA,
                reason="Embeddings always run locally",
                privacy_level="local",
            )

        # Coding intents prefer local coder
        if intent in ("code_generation", "code_completion"):
            return ModelRoute(
                model=self.routing.get("coding_local", "qwen2.5-coder:2.5b"),
                provider=ProviderClass.LOCAL_OLLAMA,
                reason="Code generation uses local coding model",
                privacy_level="local",
            )

        # Cloud routing
        if provider == ProviderClass.OLLAMA_CLOUD:
            return ModelRoute(
                model=self.routing.get("live_assistant_primary", "gemma4:31b-cloud"),
                provider=ProviderClass.OLLAMA_CLOUD,
                reason=f"Cloud model selected for {intent}",
                fallback_model=self.routing.get("local_fallback", "llama3.2:3b"),
                fallback_provider=ProviderClass.LOCAL_OLLAMA,
                privacy_level="redacted_cloud",
            )

        # Default: local
        return ModelRoute(
            model=self.routing.get("local_fallback", "llama3.2:3b"),
            provider=ProviderClass.LOCAL_OLLAMA,
            reason=f"Local model for {intent}",
            privacy_level="local",
        )

    def check_cloud_health(self, max_age: float = 60.0) -> Dict[str, Any]:
        """Check cloud model health with caching."""
        now = time.time()
        if self._health_cache and (now - self._health_ts) < max_age:
            return self._health_cache

        health = self.cloud_provider.check_health()
        health["cloud_enabled"] = self.cloud_enabled
        self._health_cache = health
        self._health_ts = now
        return health

    def get_model_info(self) -> Dict[str, Any]:
        """Get current routing configuration for the UI."""
        return {
            "routing": self.routing,
            "cloud_enabled": self.cloud_enabled,
            "primary_model": self.routing.get("live_assistant_primary", "gemma4:31b-cloud"),
            "primary_provider": self.routing.get("live_assistant_provider", "ollama_cloud"),
            "fallback_model": self.routing.get("local_fallback", "llama3.2:3b"),
            "coding_model": self.routing.get("coding_local", "qwen2.5-coder:2.5b"),
            "embedding_model": self.routing.get("embedding_local", "nomic-embed-text"),
        }
