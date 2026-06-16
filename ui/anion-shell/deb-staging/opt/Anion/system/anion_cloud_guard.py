#!/usr/bin/env python3
"""
anion_cloud_guard.py — Tier 1, Step 2: the cloud-call guard ($0 / stdlib only).

The budget leg of the control plane, reframed for a zero-dollar project: a
control plane that can't tell you what it sent to a paid endpoint isn't
honest. Instead of metering spend, we *refuse* outbound cloud/paid calls
unless the user has explicitly opted in, and we record what *would* have
gone to the cloud so the cost is visible without ever being incurred.

Rules:
  * Default = local-only. Cloud is OFF unless explicitly enabled.
  * Opt-in via env ``ANION_CLOUD_ENABLED=1`` or a settings ``cloud_enabled``
    flag.
  * Third-party (``external_cloud``) providers ALSO require a user-supplied
    API key — found in settings ``cloud_keys`` or a provider env var. Keys
    are NEVER bundled with Anion.
  * Every refusal is recorded as a "would-have-happened" cloud call in the
    metrics registry, alongside the local call that ran instead.

This module owns the decision; ``model_router`` and the unified guardrail
(step 4) consult it. Provider strings match ``model_router.ProviderClass``
values: ``local_ollama`` / ``ollama_cloud`` / ``external_cloud``.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

# Provider env vars that hold a *user's own* paid-API key. Presence of any
# is what distinguishes "opted in with my key" from "no key, refuse".
PAID_KEY_ENV: dict[str, Sequence[str]] = {
    "external_cloud": (
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "ELEVENLABS_API_KEY",
    ),
}

_TRUTHY = {"1", "true", "yes", "on"}


def is_local_provider(provider: str) -> bool:
    return "local" in (provider or "").lower()


@dataclass(frozen=True)
class CloudDecision:
    allowed: bool
    provider: str
    reason: str


class CloudGuard:
    """Decides whether an outbound cloud call is permitted, and records it."""

    def __init__(
        self,
        *,
        env: Mapping[str, str] | None = None,
        settings: dict | None = None,
        registry=None,
    ) -> None:
        self._env = env if env is not None else os.environ
        self._settings = settings if settings is not None else {}
        self._registry = registry

    # ── Config reads (re-read each call so env/settings changes apply) ──

    def _reg(self):
        if self._registry is not None:
            return self._registry
        try:
            from anion_metrics import get_registry
            return get_registry()
        except Exception:
            return None

    def cloud_enabled(self) -> bool:
        raw = self._env.get("ANION_CLOUD_ENABLED")
        if raw is not None:
            return raw.strip().lower() in _TRUTHY
        return bool(self._settings.get("cloud_enabled", False))

    def has_user_key(self, provider: str) -> bool:
        keys = self._settings.get("cloud_keys") or {}
        if keys.get(provider):
            return True
        return any(self._env.get(name) for name in PAID_KEY_ENV.get(provider, ()))

    def cloud_allowed(self, provider: str = "ollama_cloud") -> bool:
        if is_local_provider(provider):
            return True
        if not self.cloud_enabled():
            return False
        if provider == "external_cloud":
            # Never bundled keys: require the user's own.
            return self.has_user_key(provider)
        return True

    # ── Decision + recording ───────────────────────────────────────────

    def check(self, *, provider: str, model: str = "", intent: str = "") -> CloudDecision:
        """Decide and record. Local providers always pass (and aren't metered)."""
        if is_local_provider(provider):
            return CloudDecision(True, provider, "local provider")
        if self.cloud_allowed(provider):
            self.record_allowed(model=model, provider=provider)
            return CloudDecision(True, provider, "cloud explicitly enabled")
        if not self.cloud_enabled():
            reason = "cloud disabled (local-only default); set ANION_CLOUD_ENABLED=1 to opt in"
        else:
            reason = f"no user-supplied API key for {provider}; refusing (keys are never bundled)"
        self.record_refused(model=model, intent=intent, provider=provider)
        return CloudDecision(False, provider, reason)

    # ── Metrics primitives (used by check() and model_router) ───────────

    def record_refused(self, *, model: str = "", intent: str = "", provider: str = "") -> None:
        reg = self._reg()
        if reg is not None:
            reg.inc("anion_cloud_calls_refused_total", provider=provider, model=model, intent=intent)

    def record_allowed(self, *, model: str = "", provider: str = "") -> None:
        reg = self._reg()
        if reg is not None:
            reg.inc("anion_cloud_calls_allowed_total", provider=provider, model=model)

    def record_completion(
        self,
        *,
        route: str,
        model: str = "",
        latency_ms: float | None = None,
        tokens: int | None = None,
    ) -> None:
        """Record an actual completion (local or cloud): latency + tokens."""
        reg = self._reg()
        if reg is None:
            return
        reg.inc("anion_model_calls_total", route=route, model=model)
        if latency_ms is not None:
            reg.observe("anion_model_latency_ms", latency_ms, route=route, model=model)
        if tokens:
            reg.inc("anion_model_tokens_total", float(tokens), route=route, model=model)

    def publish_state(self) -> None:
        reg = self._reg()
        if reg is not None:
            reg.set_gauge("anion_cloud_enabled", 1 if self.cloud_enabled() else 0)


# ── Global singleton ───────────────────────────────────────────────────

_global_guard: CloudGuard | None = None
_global_lock = threading.Lock()


def get_cloud_guard() -> CloudGuard:
    global _global_guard
    with _global_lock:
        if _global_guard is None:
            _global_guard = CloudGuard()
            _global_guard.publish_state()
        return _global_guard


def reset_cloud_guard() -> None:
    """For tests."""
    global _global_guard
    with _global_lock:
        _global_guard = None
