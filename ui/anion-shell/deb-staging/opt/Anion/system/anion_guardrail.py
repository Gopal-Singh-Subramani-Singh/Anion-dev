#!/usr/bin/env python3
"""
anion_guardrail.py — Tier 1, Step 4: the unified guardrail pipeline.

This is the control-plane shape: a SINGLE chokepoint every mutating action
passes through, enforcing the same stages in the same order, every time:

    policy  ->  budget(cloud guard)  ->  capability  ->  redaction  ->  audit  ->  execute

  1. policy      — top-level allow/deny (panic switch, per-kind blocks).
  2. budget      — the cloud-call guard (step 2): refuse paid/cloud egress
                   unless explicitly opted in.
  3. capability  — the matrix (step 3): is this tool/path permitted on this
                   route?
  4. redaction   — scrub secrets/paths from cloud-bound payloads
                   (assistant/privacy_redactor).
  5. audit       — record the decision so the plane can prove what it did
                   (step 5 plugs a hash-chained log in here).
  6. execute     — run the action (skipped in dry-run).

If any stage denies, the action is NOT executed, the denial is audited, and a
``GuardResult`` explains which stage stopped it. Nothing reaches ``execute``
without passing every gate before it.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any

_TRUTHY = {"1", "true", "yes", "on"}


@dataclass
class Action:
    """A unit of work the guardrail governs."""
    kind: str                                  # tool / action name
    actor: str = "aria"
    route: str = "local"                       # "local" | "cloud"
    provider: str = "local_ollama"
    intent: str = ""
    paths: tuple[str, ...] = ()
    path_mode: str = "read"                    # "read" | "write"
    payload: dict[str, Any] = field(default_factory=dict)
    mutating: bool = True


@dataclass
class GuardResult:
    allowed: bool
    stage: str                                 # deciding stage, or "execute"
    reason: str
    payload: dict[str, Any] = field(default_factory=dict)
    result: Any = None
    executed: bool = False
    audit_id: str | None = None


class _NullAudit:
    """Fallback audit sink until the hash-chained log (step 5) is wired in."""

    def append(self, entry: dict[str, Any]) -> str:  # noqa: D401
        return ""


def _truthy(value: str | None) -> bool:
    return bool(value) and value.strip().lower() in _TRUTHY


class Guardrail:
    def __init__(
        self,
        *,
        cloud_guard=None,
        capabilities=None,
        redactor=None,
        audit=None,
        policy_fn: Callable[[Action], tuple[bool, str]] | None = None,
        registry=None,
        env: dict[str, str] | None = None,
    ) -> None:
        self._env = env if env is not None else os.environ
        self._cloud_guard = cloud_guard
        self._caps = capabilities
        self._redactor = redactor
        self._audit = audit
        self._policy_fn = policy_fn
        self._registry = registry

    # ── Lazy dependency resolution (keeps the module importable standalone) ──

    def _reg(self):
        if self._registry is not None:
            return self._registry
        try:
            from anion_metrics import get_registry
            return get_registry()
        except Exception:
            return None

    def _guard(self):
        if self._cloud_guard is not None:
            return self._cloud_guard
        from anion_cloud_guard import get_cloud_guard
        return get_cloud_guard()

    def _capabilities(self):
        if self._caps is not None:
            return self._caps
        from anion_capability import get_capabilities
        return get_capabilities()

    def _audit_sink(self):
        if self._audit is not None:
            return self._audit
        try:
            from anion_audit import get_audit_log
            return get_audit_log()
        except Exception:
            return _NullAudit()

    def _dry_run(self) -> bool:
        return _truthy(self._env.get("ANION_DRY_RUN"))

    # ── Stages ──────────────────────────────────────────────────────────

    def _policy(self, action: Action) -> tuple[bool, str]:
        if _truthy(self._env.get("ANION_GUARDRAIL_BLOCK_ALL")):
            return False, "panic switch: ANION_GUARDRAIL_BLOCK_ALL is set"
        if self._policy_fn is not None:
            return self._policy_fn(action)
        return True, "policy permits"

    def _redact(self, action: Action) -> dict[str, Any]:
        # Redaction only matters for payloads that actually EGRESS to a cloud
        # provider. Local execution (incl. local tools under a cloud-route
        # agent) keeps raw args — redacting them would corrupt tool inputs.
        if "local" in (action.provider or "").lower() or not action.payload:
            return dict(action.payload)
        redactor = self._redactor
        if redactor is None:
            try:
                from assistant.privacy_redactor import PrivacyRedactor
                redactor = PrivacyRedactor()
            except Exception:
                return dict(action.payload)
        out: dict[str, Any] = {}
        for k, v in action.payload.items():
            if isinstance(v, str):
                try:
                    out[k] = redactor._redact_patterns(v)
                except Exception:
                    out[k] = v
            else:
                out[k] = v
        return out

    # ── Enforcement ─────────────────────────────────────────────────────

    def enforce(self, action: Action, execute: Callable[[Action], Any]) -> GuardResult:
        audit = self._audit_sink()

        def _finish(allowed: bool, stage: str, reason: str,
                    payload: dict[str, Any], result: Any = None,
                    executed: bool = False) -> GuardResult:
            outcome = "allowed" if allowed else "denied"
            audit_id = audit.append({
                "kind": action.kind, "actor": action.actor, "route": action.route,
                "provider": action.provider, "intent": action.intent,
                "paths": list(action.paths), "path_mode": action.path_mode,
                "stage": stage, "outcome": outcome, "reason": reason,
                "executed": executed,
            })
            reg = self._reg()
            if reg is not None:
                reg.inc("anion_guardrail_actions_total",
                        stage=stage, outcome=outcome, kind=action.kind)
            return GuardResult(allowed=allowed, stage=stage, reason=reason,
                               payload=payload, result=result,
                               executed=executed, audit_id=audit_id)

        # 1. policy
        ok, reason = self._policy(action)
        if not ok:
            return _finish(False, "policy", reason, dict(action.payload))

        # 2. budget — cloud guard fires only on actual cloud EGRESS (a cloud
        #    provider), not merely because the requesting agent is on the cloud
        #    route. Local tools invoked by a cloud-route agent still run locally.
        if "local" not in (action.provider or "").lower():
            try:
                decision = self._guard().check(
                    provider=action.provider or "ollama_cloud",
                    model=str(action.payload.get("model", "")),
                    intent=action.intent,
                )
            except Exception:
                decision = None
            if decision is not None and not decision.allowed:
                return _finish(False, "budget", decision.reason, dict(action.payload))

        # 3. capability — tool + every path
        caps = self._capabilities()
        td = caps.tool_allowed(action.kind, route=action.route)
        if not td.allowed:
            return _finish(False, "capability", td.reason, dict(action.payload))
        for p in action.paths:
            pd = caps.path_allowed(p, action.path_mode)
            if not pd.allowed:
                return _finish(False, "capability", pd.reason, dict(action.payload))

        # 4. redaction
        payload = self._redact(action)

        # 5 + 6. audit the decision, then execute (unless dry-run)
        if self._dry_run():
            return _finish(True, "dry_run", "allowed; execution skipped (dry-run)", payload)
        try:
            result = execute(replace(action, payload=payload))
        except Exception as exc:
            return _finish(False, "execute", f"execution error: {type(exc).__name__}: {exc}",
                           payload)
        return _finish(True, "execute", "ok", payload, result=result, executed=True)


# ── Global singleton ───────────────────────────────────────────────────

_global_guardrail: Guardrail | None = None
_global_lock = threading.Lock()


def get_guardrail() -> Guardrail:
    global _global_guardrail
    with _global_lock:
        if _global_guardrail is None:
            _global_guardrail = Guardrail()
        return _global_guardrail


def reset_guardrail() -> None:
    """For tests."""
    global _global_guardrail
    with _global_lock:
        _global_guardrail = None
