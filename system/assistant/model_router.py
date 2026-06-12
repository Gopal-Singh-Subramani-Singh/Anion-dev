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
import urllib.error
import urllib.request
from dataclasses import dataclass
from enum import Enum
from typing import Any

logger = logging.getLogger("anion.model_router")


def _cloud_guard():
    """Best-effort handle to the global CloudGuard (Tier 1, Step 2)."""
    try:
        from anion_cloud_guard import get_cloud_guard
        return get_cloud_guard()
    except Exception:
        return None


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
    fallback_model: str | None = None
    fallback_provider: ProviderClass | None = None
    privacy_level: str = "local"  # "local", "redacted_cloud", "full_cloud"

    def to_dict(self) -> dict[str, Any]:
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

    # Tier 1, Step 2 — which leg of the budget each completion counts toward.
    route_label = "cloud"

    def _record_completion(self, latency_ms: float, tokens: int = 0) -> None:
        try:
            from anion_cloud_guard import get_cloud_guard
            get_cloud_guard().record_completion(
                route=self.route_label, model=self.model,
                latency_ms=latency_ms, tokens=tokens,
            )
        except Exception:
            pass

    def stream(self, prompt: str, system: str = "",
               options: dict | None = None, model: str | None = None):
        """
        Stream from Ollama using the standard HTTP API.
        """

        payload = {
            "model": model or self.model,
            "prompt": prompt,
            "stream": True,
            "keep_alive": "30m",
        }
        if system:
            payload["system"] = system
        if options:
            payload["options"] = options

        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/api/generate",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST"
        )

        try:
            with urllib.request.urlopen(req, timeout=120) as response:
                for line in response:
                    if line:
                        obj = json.loads(line.decode("utf-8"))
                        response_token = obj.get("response", "")
                        for char in response_token:
                            yield char
        except Exception as e:
            logger.error(f"Ollama cloud stream failed: {e}")
            raise

    def complete(self, prompt: str, system: str = "",
                 options: dict | None = None, timeout: float = 120.0,
                 model: str | None = None) -> str:
        """Non-streaming completion path via HTTP API."""

        payload = {
            "model": model or self.model,
            "prompt": prompt,
            "stream": False,
            "keep_alive": "30m",
        }
        if system:
            payload["system"] = system
        if options:
            payload["options"] = options

        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/api/generate",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST"
        )

        try:
            t0 = time.monotonic()
            with urllib.request.urlopen(req, timeout=timeout) as response:
                body = response.read().decode("utf-8")
                obj = json.loads(body)
                self._record_completion(
                    (time.monotonic() - t0) * 1000.0, int(obj.get("eval_count", 0)))
                return obj.get("response", "").strip()
        except Exception as e:
            logger.error(f"Ollama cloud complete failed: {e}")
            return ""

    # ── Phase ARIA-AGENTIC: tool-aware chat ──────────────────────────

    class CloudUnavailable(Exception):
        """Raised when /api/chat is unreachable or returns non-200."""

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        options: dict[str, Any] | None = None,
        timeout: float = 15.0,
        model: str | None = None,
    ) -> dict[str, Any]:
        """Single-turn chat with optional tool-calling.

        Returns the parsed ``message`` dict from Ollama, which has the
        shape::

            {
              "role": "assistant",
              "content": "<text or empty>",
              "tool_calls": [
                {"id": "...", "function": {"name": "...", "arguments": {...}}}
              ]
            }

        Raises ``OllamaCloudProvider.CloudUnavailable`` on any network /
        protocol failure so the caller can fall back deterministically
        instead of pretending an empty response is success.
        """
        import urllib.error
        import urllib.request

        payload: dict[str, Any] = {
            "model": model or self.model,
            "messages": messages,
            "stream": False,
            "keep_alive": "30m",
        }
        if tools:
            payload["tools"] = tools
        if options:
            payload["options"] = options

        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/api/chat",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            t0 = time.monotonic()
            with urllib.request.urlopen(req, timeout=timeout) as response:
                body = response.read().decode("utf-8")
                obj = json.loads(body)
            self._record_completion(
                (time.monotonic() - t0) * 1000.0, int(obj.get("eval_count", 0)))
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError) as exc:
            raise OllamaCloudProvider.CloudUnavailable(
                f"cloud chat failed: {exc.__class__.__name__}: {exc}"
            ) from exc
        except (json.JSONDecodeError, ValueError) as exc:
            raise OllamaCloudProvider.CloudUnavailable(
                f"cloud chat returned non-JSON: {exc}"
            ) from exc
        except Exception as exc:  # pragma: no cover — defensive
            raise OllamaCloudProvider.CloudUnavailable(
                f"cloud chat unexpected error: {exc}"
            ) from exc

        msg = obj.get("message") or {}
        # Normalise the shape we hand back so callers can rely on it.
        return {
            "role": msg.get("role", "assistant"),
            "content": msg.get("content", "") or "",
            "tool_calls": list(msg.get("tool_calls") or []),
            "done": bool(obj.get("done", True)),
            "model": obj.get("model", self.model),
            "eval_count": obj.get("eval_count", 0),
        }

    def check_health(self) -> dict[str, Any]:
        """
        Verify that the Ollama cloud interface is reachable.
        """
        result = {
            "reachable": False,
            "model_available": False,
            "test_success": False,
            "error": None,
            "latency_ms": 0,
        }

        t0 = time.time()
        try:
            # Quick health check
            test_resp = self.complete("say 'ok'", timeout=2.0)
            is_ok = len(test_resp.strip()) > 0

            result["reachable"] = is_ok
            result["model_available"] = is_ok
            result["test_success"] = is_ok
            result["latency_ms"] = int((time.time() - t0) * 1000)

            if not is_ok:
                result["error"] = "Ollama returned empty response or timed out"

        except Exception as e:
            result["reachable"] = False
            result["model_available"] = False
            result["error"] = str(e)
            result["latency_ms"] = int((time.time() - t0) * 1000)

        return result


class OllamaLocalProvider(OllamaCloudProvider):
    """
    Local-only Ollama provider with the same ``chat()`` tool-calling
    surface as the cloud provider. Used by the agentic loop's local
    fallback so cloud outages don't lose all agency, and to host
    local-only tools (e.g. read_pinned_file) that may never run on
    the cloud route.

    Inherits the URL handling, streaming, completion, and chat
    plumbing — only the default model differs and the privacy
    classification is "local" rather than "redacted_cloud".
    """

    def __init__(self, model: str = "llama3.2:3b",
                 base_url: str = "http://127.0.0.1:11434"):
        super().__init__(model=model, base_url=base_url)

    route_label = "local"

    def check_health(self) -> dict[str, Any]:
        """Same probe as the cloud provider but we mark the role as local."""
        result = super().check_health()
        result["provider_class"] = "local_ollama"
        return result


class ModelRouter:
    """
    Routes inference requests to the appropriate model and provider.
    
    Respects privacy settings, intent classification, and model availability.
    Falls back gracefully when cloud models are unavailable.
    """

    def __init__(self, routing: dict[str, str] | None = None,
                 ollama_base_url: str = "http://127.0.0.1:11434",
                 cloud_enabled: bool | None = None,
                 use_hub_roles: bool = True):
        self.routing = routing or dict(DEFAULT_ROUTING)
        self.ollama_base_url = ollama_base_url
        # Local-first default: when the caller doesn't state a preference,
        # the CloudGuard decides — and it defaults to OFF unless the user
        # has explicitly opted in (env/settings). Explicit bools win.
        self.guard = _cloud_guard()
        if cloud_enabled is None:
            cloud_enabled = bool(self.guard.cloud_enabled()) if self.guard else False
        self.cloud_enabled = cloud_enabled

        # Layer the user's persisted role assignments from model_hub on top
        # of the static defaults. This is what makes ARIA actually use the
        # model the user picked in the Model Hub UI.
        self._hub_roles_loaded = False
        if use_hub_roles:
            self.refresh_from_model_hub()

        # Initialize cloud provider
        self.cloud_provider = OllamaCloudProvider(
            model=self.routing.get("live_assistant_primary", "gemma4:31b-cloud"),
            base_url=ollama_base_url,
        )
        # Local provider — same Ollama HTTP API, different default model.
        # Used by the ARIA agentic loop as the cloud-fallback host and
        # as the only host allowed to run local-only tools.
        self.local_provider = OllamaLocalProvider(
            model=self.routing.get("local_fallback", "llama3.2:3b"),
            base_url=ollama_base_url,
        )

        # Cache health check results
        self._health_cache: dict | None = None
        self._health_ts: float = 0

    # ─────────────────────────────────────────────────────────
    # Hub-role overlay
    # ─────────────────────────────────────────────────────────

    # Hub role key  →  routing key in self.routing
    _HUB_ROLE_TO_ROUTING = {
        "primary_assistant": "live_assistant_primary",
        "coding":            "coding_local",
        "embedding":         "embedding_local",
        "fast_fallback":     "local_fallback",
        # ``summary`` and ``vision`` aren't currently consulted by the
        # static intent table; we still record them so callers that go
        # through ``model_for_role()`` get the right answer.
    }

    def refresh_from_model_hub(self) -> dict[str, Any]:
        """Overlay role assignments persisted by the Model Hub on top of
        the static routing table.

        Safe to call repeatedly — used after a user changes a role in the
        UI to make the change effective without a daemon restart.
        """
        try:
            # Local import: avoids forcing model_hub onto every importer
            # of this module (test isolation).
            import sys
            sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
            from model_hub import ModelHub  # type: ignore
            hub = ModelHub()
            roles_with_provider = hub.get_roles_with_providers()

        except Exception as exc:
            logger.debug("model_router: hub roles unavailable: %s", exc)
            return {"loaded": False, "error": str(exc)}

        applied: dict[str, dict[str, str]] = {}
        has_explicit_fallback = "fast_fallback" in roles_with_provider

        for hub_role, info in roles_with_provider.items():
            routing_key = self._HUB_ROLE_TO_ROUTING.get(hub_role)
            if not routing_key:
                continue
            model_id = info.get("model_id", "")
            if not model_id:
                continue
            self.routing[routing_key] = model_id
            applied[hub_role] = {
                "model_id": model_id,
                "provider": info.get("provider", "local_ollama"),
                "routing_key": routing_key,
            }

            # If primary_assistant is set, pick its provider for live_assistant_provider
            if hub_role == "primary_assistant":
                provider_type = info.get("provider", "ollama_cloud")
                self.routing["live_assistant_provider"] = provider_type

                # Use primary as fallback if no explicit fallback is set and primary is local
                if provider_type == "local_ollama" and not has_explicit_fallback:
                    self.routing["local_fallback"] = model_id

        # Refresh provider clients to point at the freshly-overlaid models.
        if hasattr(self, "cloud_provider") and self.cloud_provider is not None:
            self.cloud_provider.model = self.routing.get(
                "live_assistant_primary", self.cloud_provider.model
            )
        if hasattr(self, "local_provider") and self.local_provider is not None:
            self.local_provider.model = self.routing.get(
                "local_fallback", self.local_provider.model
            )

        self._hub_roles_loaded = True
        if applied:
            logger.info("model_router: applied %d hub role(s): %s",
                        len(applied), list(applied.keys()))
        return {"loaded": True, "applied": applied}

    def model_for_role(self, hub_role: str, default: str = "") -> str:
        """Look up the user-assigned model for a hub role (e.g. ``coding``).

        Falls back to the routing default, then to the supplied ``default``.
        """
        routing_key = self._HUB_ROLE_TO_ROUTING.get(hub_role)
        if routing_key and routing_key in self.routing:
            return self.routing[routing_key]
        return default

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

        # If the user has assigned a *local* model to primary_assistant in the
        # Model Hub, downgrade cloud-leaning intents to local. The user's
        # explicit role assignment wins over the default intent routing.
        primary_provider = (self.routing.get("live_assistant_provider") or "").lower()
        if (
            provider == ProviderClass.OLLAMA_CLOUD
            and primary_provider == "local_ollama"
        ):
            return ModelRoute(
                model=self.routing.get("live_assistant_primary", "llama3.2:3b"),
                provider=ProviderClass.LOCAL_OLLAMA,
                reason=f"User assigned local primary for {intent}",
                privacy_level="local",
            )

        # If cloud is requested but not allowed, fall back to local
        if provider == ProviderClass.OLLAMA_CLOUD and (not self.cloud_enabled or not cloud_allowed):
            if self.guard is not None:
                # Record the cloud call that *would* have happened.
                self.guard.record_refused(
                    model=self.routing.get("live_assistant_primary", "gemma4:31b-cloud"),
                    intent=intent,
                    provider="ollama_cloud",
                )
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
            cloud_model = self.routing.get("live_assistant_primary", "gemma4:31b-cloud")
            if self.guard is not None:
                self.guard.record_allowed(model=cloud_model, provider="ollama_cloud")
            return ModelRoute(
                model=cloud_model,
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

    def check_cloud_health(self, max_age: float = 60.0) -> dict[str, Any]:
        """Check cloud model health with caching."""
        now = time.time()
        if self._health_cache and (now - self._health_ts) < max_age:
            return self._health_cache

        health = self.cloud_provider.check_health()
        health["cloud_enabled"] = self.cloud_enabled
        self._health_cache = health
        self._health_ts = now
        return health

    def get_model_info(self) -> dict[str, Any]:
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
