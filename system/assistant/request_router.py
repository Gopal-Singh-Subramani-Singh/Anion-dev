#!/usr/bin/env python3
"""
assistant/request_router.py — Phase F: Unified Grounded Request Pipeline

Canonical request entry point for ALL assistant interactions regardless
of UI surface (full assistant, ambient bar, suggestion chip, nudge,
hotkey, plan modification).

Pipeline:
  1. Input normalization
  2. Request classification (deterministic + fallback hybrid)
  3. Deterministic routing check → grounded handlers
  4. Context + memory gathering
  5. Prompt builder invocation if LLM path needed
  6. Plan path if execution-related
  7. Structured response assembly
  8. Streaming event emission if appropriate

Every request is logged with full routing metadata for observability.
"""

import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger("anion-request-router")


# ── Request Classification ──────────────────────────────────────────────────

class RequestClass:
    """Canonical request classes for deterministic routing."""
    GROUNDED_SYSTEM = "grounded_system_query"
    MEMORY_CONTINUITY = "memory_continuity_query"
    ASSISTANT_REASONING = "assistant_reasoning_query"
    EXECUTION_INTENT = "execution_intent"
    EXECUTION_ENVIRONMENT = "execution_environment_intent"  # Phase G
    META_QUERY = "meta_query"
    UNKNOWN = "unknown"


# Keyword sets for deterministic classification — ordered by specificity
_GROUNDED_SYSTEM_PATTERNS = [
    # Changed files
    ("what files changed", "changed_files"),
    ("what changed", "changed_files"),
    ("files did i edit", "changed_files"),
    ("recently changed", "changed_files"),
    ("recent file", "changed_files"),
    ("file modifications", "changed_files"),
    ("what files were modified", "changed_files"),
    ("modified files", "changed_files"),
    # Active context
    ("what am i working on", "active_context"),
    ("what app is active", "active_context"),
    ("what file is open", "active_context"),
    ("where am i right now", "active_context"),
    ("what am i doing right now", "active_context"),
    ("current context", "active_context"),
    ("current file", "active_context"),
    ("active window", "active_context"),
    ("active app", "active_context"),
    ("what workspace", "active_context"),
    ("which workspace", "active_context"),
    # Resource state
    ("what is using cpu", "resource_state"),
    ("cpu usage", "resource_state"),
    ("what's using resources", "resource_state"),
    ("why is system slow", "resource_state"),
    ("what's spiking", "resource_state"),
    ("resource usage", "resource_state"),
    ("ram usage", "resource_state"),
    ("memory usage", "resource_state"),
    ("system resources", "resource_state"),
    # Errors
    ("what kept failing", "repeated_errors"),
    ("what errors", "repeated_errors"),
    ("what was wrong", "repeated_errors"),
    ("what failed", "repeated_errors"),
    ("recent errors", "repeated_errors"),
    ("any errors", "repeated_errors"),
]

_MEMORY_CONTINUITY_PATTERNS = [
    ("continue where i left off", "continuity_resume"),
    ("what was i doing", "continuity_past"),
    ("what did i do earlier", "continuity_past"),
    ("what was i working on yesterday", "continuity_past"),
    ("what was i working on", "continuity_past"),
    ("unfinished work", "continuity_resume"),
    ("pick up where", "continuity_resume"),
    ("resume work", "continuity_resume"),
    ("last session", "continuity_past"),
    ("what happened earlier", "continuity_past"),
    ("what happened last time", "continuity_past"),
]

_META_PATTERNS = [
    ("what can you do", "capabilities"),
    ("why did you suggest", "explain_behavior"),
    ("why did you say", "explain_behavior"),
    ("what are you tracking", "explain_tracking"),
    ("what do you remember", "explain_memory"),
    ("how do you know", "explain_source"),
    ("what signals", "explain_tracking"),
    ("what data do you have", "explain_tracking"),
]

_EXECUTION_PATTERNS = [
    "open ", "create ", "run ", "delete ",
    "start ", "stop ", "execute ", "install ",
]

# Phase G: Environment-specific intent patterns
_ENVIRONMENT_PATTERNS = [
    ("open terminal", "launch_app"),
    ("open browser", "launch_app"),
    ("launch ", "launch_app"),
    ("switch to browser", "focus_window"),
    ("switch to terminal", "focus_window"),
    ("switch to editor", "focus_window"),
    ("focus on ", "focus_window"),
    ("bring up ", "focus_window"),
    ("go to workspace", "switch_workspace"),
    ("switch workspace", "switch_workspace"),
    ("switch to workspace", "switch_workspace"),
    ("move this to workspace", "move_window"),
    ("move window to", "move_window"),
    ("move to workspace", "move_window"),
    ("organize my workspace", "layout_plan"),
    ("organize my desktop", "layout_plan"),
    ("organize windows", "layout_plan"),
    ("clean up my desktop", "layout_plan"),
    ("tidy up", "layout_plan"),
    ("focus mode", "focus_mode"),
    ("enter focus mode", "focus_mode"),
    ("distraction free", "focus_mode"),
    ("exit focus mode", "focus_mode_exit"),
    ("leave focus mode", "focus_mode_exit"),
    ("restore layout", "focus_mode_exit"),
    ("what windows are open", "desktop_query"),
    ("which apps are open", "desktop_query"),
    ("list my windows", "desktop_query"),
    ("show my workspaces", "desktop_query"),
    ("what's on my desktop", "desktop_query"),
    ("how many windows", "desktop_query"),
]


# ── Request Routing Metadata ────────────────────────────────────────────────

@dataclass
class RequestMeta:
    """Full routing metadata for a single assistant request."""
    request_id: str = ""
    request_text: str = ""
    request_class: str = RequestClass.UNKNOWN
    sub_type: str = ""          # e.g. "changed_files", "active_context"
    route_type: str = ""        # "deterministic", "llm", "plan", "fallback"
    used_deterministic_handler: bool = False
    used_retrieval: bool = False
    used_llm: bool = False
    used_plan_path: bool = False
    handler_name: str = ""
    classification_method: str = ""  # "keyword", "llm", "fallback"
    latency_ms: int = 0
    timestamp: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "request_id": self.request_id,
            "request_class": self.request_class,
            "sub_type": self.sub_type,
            "route_type": self.route_type,
            "used_deterministic_handler": self.used_deterministic_handler,
            "used_retrieval": self.used_retrieval,
            "used_llm": self.used_llm,
            "used_plan_path": self.used_plan_path,
            "handler_name": self.handler_name,
            "classification_method": self.classification_method,
            "latency_ms": self.latency_ms,
        }


# ── Classifier ──────────────────────────────────────────────────────────────

def classify_request(message: str) -> tuple:
    """Classify a user message into a request class and sub-type.

    Returns (request_class, sub_type, method).
    Uses deterministic keyword matching first, LLM only if needed.
    """
    lq = message.lower().strip()
    if not lq:
        return (RequestClass.UNKNOWN, "", "empty")

    # 1. Grounded system queries
    for pattern, sub_type in _GROUNDED_SYSTEM_PATTERNS:
        if pattern in lq:
            return (RequestClass.GROUNDED_SYSTEM, sub_type, "keyword")

    # 2. Memory / continuity queries
    for pattern, sub_type in _MEMORY_CONTINUITY_PATTERNS:
        if pattern in lq:
            return (RequestClass.MEMORY_CONTINUITY, sub_type, "keyword")

    # 3. Meta queries
    for pattern, sub_type in _META_PATTERNS:
        if pattern in lq:
            return (RequestClass.META_QUERY, sub_type, "keyword")

    # 4. Phase G: Environment intents (before generic execution)
    for pattern, sub_type in _ENVIRONMENT_PATTERNS:
        if pattern in lq:
            return (RequestClass.EXECUTION_ENVIRONMENT, sub_type, "keyword")

    # 5. Execution intents
    for pattern in _EXECUTION_PATTERNS:
        if lq.startswith(pattern) or f" {pattern}" in f" {lq}":
            return (RequestClass.EXECUTION_INTENT, "action", "keyword")

    # 6. Default: assistant reasoning query
    return (RequestClass.ASSISTANT_REASONING, "", "fallback")


# ── Request Router ──────────────────────────────────────────────────────────

class RequestRouter:
    """Canonical request router for all assistant interactions.

    Consolidates all UI surfaces through one pipeline:
      classify → route → gather context → respond → log

    Integration:
      - Grounded handlers: assistant/grounded_handlers.py
      - Response composer: assistant/response_composer.py
      - Insight engine: assistant/insights.py
      - Meta explainer: assistant/meta_explain.py
    """

    def __init__(
        self,
        grounded_handlers=None,
        response_composer=None,
        insight_engine=None,
        meta_explainer=None,
        interruption_controller=None,
        event_logger=None,
        desktop_action_executor=None,  # Phase G
    ):
        self._grounded = grounded_handlers
        self._composer = response_composer
        self._insights = insight_engine
        self._meta = meta_explainer
        self._interruption = interruption_controller
        self._event_logger = event_logger
        self._desktop_executor = desktop_action_executor  # Phase G
        self._last_route_meta: Optional[RequestMeta] = None

    @property
    def last_route_meta(self) -> Optional[RequestMeta]:
        """Last request routing metadata (for meta transparency)."""
        return self._last_route_meta

    def route(
        self,
        message: str,
        context: Dict[str, Any],
        memory: Dict[str, Any],
        continuity_context: Optional[Dict[str, Any]] = None,
        gateway=None,
        plan_callback: Optional[Callable] = None,
        retrieved_memories: Optional[List[Dict]] = None,
    ) -> Dict[str, Any]:
        """Route a request through the canonical pipeline.

        Returns a structured response dict with:
          - content: the response text
          - source: response source metadata
          - meta: routing metadata
          - plan: plan data if execution path
          - insight: active insight if any
        """
        start = time.time()
        meta = RequestMeta(
            request_id=str(uuid.uuid4()),
            request_text=message,
            timestamp=start,
        )

        # 1. Classify
        req_class, sub_type, method = classify_request(message)
        meta.request_class = req_class
        meta.sub_type = sub_type
        meta.classification_method = method

        # 2. Route based on class
        response = None

        if req_class == RequestClass.GROUNDED_SYSTEM:
            response = self._handle_grounded(meta, sub_type, context, memory, continuity_context)

        elif req_class == RequestClass.MEMORY_CONTINUITY:
            response = self._handle_continuity(meta, sub_type, context, memory, continuity_context)

        elif req_class == RequestClass.META_QUERY:
            response = self._handle_meta(meta, sub_type, message, context, continuity_context)

        elif req_class == RequestClass.EXECUTION_ENVIRONMENT:
            response = self._handle_environment(meta, sub_type, message, context)

        elif req_class == RequestClass.EXECUTION_INTENT:
            response = self._handle_execution(meta, message, plan_callback)

        # 3. If no deterministic response, fall through to LLM
        if response is None:
            response = {
                "content": None,  # signal to caller: needs LLM
                "source": {"source_type": "llm", "confidence": 0.5},
                "needs_llm": True,
            }
            meta.route_type = "llm"
            meta.used_llm = True

        # 4. Attach insight if available
        insight = None
        if self._insights:
            try:
                insight = self._insights.synthesize(context, continuity_context, memory)
                if insight:
                    response["insight"] = insight
            except Exception:
                pass

        # 5. Finalize metadata
        meta.latency_ms = int((time.time() - start) * 1000)
        response["meta"] = meta.to_dict()
        response["request_id"] = meta.request_id

        # 6. Log routing decision
        self._log_route(meta)
        self._last_route_meta = meta

        return response

    # ── Route handlers ──

    def _handle_grounded(
        self, meta: RequestMeta, sub_type: str,
        context: Dict, memory: Dict,
        continuity: Optional[Dict],
    ) -> Optional[Dict]:
        """Route to deterministic grounded handlers."""
        if not self._grounded:
            return None

        handler_map = {
            "changed_files": self._grounded.handle_changed_files,
            "active_context": self._grounded.handle_active_context,
            "resource_state": self._grounded.handle_resource_state,
            "repeated_errors": self._grounded.handle_repeated_errors,
        }

        handler = handler_map.get(sub_type)
        if not handler:
            return None

        try:
            result = handler(context, memory, continuity)
        except Exception as e:
            logger.error("Grounded handler %s failed: %s", sub_type, e)
            return None

        if result is None:
            return None

        meta.used_deterministic_handler = True
        meta.route_type = "deterministic"
        meta.handler_name = sub_type

        return {
            "content": result.get("text", ""),
            "source": {
                "source_type": "deterministic",
                "handler": sub_type,
                "source_refs": result.get("refs", []),
                "confidence": result.get("confidence", 0.9),
                "has_offer": result.get("has_offer", False),
            },
            "needs_llm": False,
        }

    def _handle_continuity(
        self, meta: RequestMeta, sub_type: str,
        context: Dict, memory: Dict,
        continuity: Optional[Dict],
    ) -> Optional[Dict]:
        """Route to continuity/memory handlers."""
        if not self._grounded:
            return None

        try:
            result = self._grounded.handle_continuity(
                sub_type, context, memory, continuity
            )
        except Exception as e:
            logger.error("Continuity handler failed: %s", e)
            return None

        if result is None:
            return None

        meta.used_deterministic_handler = True
        meta.route_type = "deterministic"
        meta.handler_name = f"continuity_{sub_type}"

        return {
            "content": result.get("text", ""),
            "source": {
                "source_type": "deterministic",
                "handler": f"continuity_{sub_type}",
                "source_refs": result.get("refs", []),
                "confidence": result.get("confidence", 0.8),
                "has_offer": result.get("has_offer", False),
            },
            "needs_llm": False,
        }

    def _handle_meta(
        self, meta: RequestMeta, sub_type: str,
        message: str, context: Dict,
        continuity: Optional[Dict],
    ) -> Optional[Dict]:
        """Route to meta-transparency handlers."""
        if not self._meta:
            return None

        try:
            result = self._meta.explain(
                sub_type, message, context, continuity,
                last_route=self._last_route_meta,
            )
        except Exception as e:
            logger.error("Meta handler failed: %s", e)
            return None

        if result is None:
            return None

        meta.used_deterministic_handler = True
        meta.route_type = "deterministic"
        meta.handler_name = f"meta_{sub_type}"

        return {
            "content": result.get("text", ""),
            "source": {
                "source_type": "meta",
                "handler": f"meta_{sub_type}",
                "confidence": result.get("confidence", 0.7),
            },
            "needs_llm": False,
        }

    def _handle_environment(
        self, meta: RequestMeta, sub_type: str,
        message: str, context: Dict,
    ) -> Optional[Dict]:
        """Phase G: Route environment intents to desktop action layer."""
        # Desktop query sub-types are handled by grounded handlers
        if sub_type == "desktop_query" and self._grounded:
            try:
                result = self._grounded.handle_desktop_state(context, {}, None)
                if result:
                    meta.used_deterministic_handler = True
                    meta.route_type = "deterministic"
                    meta.handler_name = "desktop_state"
                    return {
                        "content": result.get("text", ""),
                        "source": {
                            "source_type": "deterministic",
                            "handler": "desktop_state",
                            "confidence": result.get("confidence", 0.9),
                        },
                        "needs_llm": False,
                    }
            except Exception as e:
                logger.error("Desktop state handler failed: %s", e)

        # Action sub-types generate plans requiring approval
        meta.used_plan_path = True
        meta.route_type = "environment_plan"
        meta.handler_name = f"env_{sub_type}"

        # Build a structured plan via the desktop executor
        if self._desktop_executor:
            try:
                plan = self._build_environment_plan(sub_type, message, context)
                if plan:
                    meta.used_deterministic_handler = True
                    return {
                        "content": plan.get("description", ""),
                        "source": {
                            "source_type": "environment_plan",
                            "handler": f"env_{sub_type}",
                            "confidence": 0.85,
                        },
                        "plan": plan,
                        "needs_llm": False,
                    }
            except Exception as e:
                logger.error("Environment plan creation failed: %s", e)

        # Fallback: signal that LLM should handle it
        return None

    def _build_environment_plan(
        self, sub_type: str, message: str, context: Dict
    ) -> Optional[Dict]:
        """Phase G: Build an environment action plan from intent."""
        from anion_desktop_actions import ActionType

        desktop_ctx = context.get("desktop", {})
        lq = message.lower().strip()

        if sub_type == "launch_app":
            # Extract app name from message
            app = ""
            for keyword in ["open ", "launch "]:
                if keyword in lq:
                    app = lq.split(keyword, 1)[-1].strip().split()[0]
                    break
            if app:
                return {
                    "intent": f"Launch {app}",
                    "intent_class": "environment",
                    "description": f"I'll launch {app} for you.",
                    "steps": [{"action_type": ActionType.LAUNCH_APP, "params": {"app": app}, "description": f"Launch {app}"}],
                }

        elif sub_type == "focus_window":
            app = ""
            for keyword in ["switch to ", "focus on ", "bring up "]:
                if keyword in lq:
                    app = lq.split(keyword, 1)[-1].strip().split()[0]
                    break
            if app:
                return {
                    "intent": f"Focus {app}",
                    "intent_class": "environment",
                    "description": f"I'll switch focus to {app}.",
                    "steps": [{"action_type": ActionType.FOCUS_WINDOW, "params": {"app_hint": app}, "description": f"Focus {app}"}],
                }

        elif sub_type == "switch_workspace":
            import re
            match = re.search(r'workspace\s+(\w+)', lq)
            ws_name = match.group(1) if match else ""
            if ws_name:
                return {
                    "intent": f"Switch to workspace {ws_name}",
                    "intent_class": "environment",
                    "description": f"I'll switch to workspace {ws_name}.",
                    "steps": [{"action_type": ActionType.SWITCH_WORKSPACE, "params": {"workspace": ws_name}, "description": f"Switch to workspace {ws_name}"}],
                }

        elif sub_type == "move_window":
            import re
            match = re.search(r'workspace\s+(\w+)', lq)
            ws_name = match.group(1) if match else ""
            if ws_name:
                return {
                    "intent": f"Move window to workspace {ws_name}",
                    "intent_class": "environment",
                    "description": f"I'll move the current window to workspace {ws_name}.",
                    "steps": [{"action_type": ActionType.MOVE_WINDOW, "params": {"workspace": ws_name}, "description": f"Move to workspace {ws_name}"}],
                }

        elif sub_type == "focus_mode":
            return {
                "intent": "Enter focus mode",
                "intent_class": "environment",
                "description": "I'll move background apps away and keep your current window focused.",
                "steps": [{"action_type": ActionType.FOCUS_MODE_ENTER, "params": {}, "description": "Move distractions to another workspace"}],
            }

        elif sub_type == "focus_mode_exit":
            return {
                "intent": "Exit focus mode",
                "intent_class": "environment",
                "description": "I'll restore your previous window layout.",
                "steps": [{"action_type": ActionType.FOCUS_MODE_EXIT, "params": {}, "description": "Restore previous layout"}],
            }

        elif sub_type == "layout_plan":
            return {
                "intent": "Organize workspace",
                "intent_class": "environment",
                "description": "I'll organize your windows across workspaces for a cleaner layout.",
                "steps": [
                    {"action_type": "analyze_layout", "params": {}, "description": "Analyze current window layout"},
                    {"action_type": "suggest_layout", "params": {}, "description": "Suggest optimal arrangement"},
                ],
            }

        return None

    def _handle_execution(
        self, meta: RequestMeta, message: str,
        plan_callback: Optional[Callable],
    ) -> Optional[Dict]:
        """Route execution intents to the plan system. Returns None to let
        the existing plan path handle it via the assistant."""
        meta.used_plan_path = True
        meta.route_type = "plan"
        # Return None — the calling assistant will handle plan creation
        # via the existing intent engine. We just mark the route.
        return None

    # ── Logging ──

    def _log_route(self, meta: RequestMeta) -> None:
        """Log routing decision for observability."""
        logger.info(
            "REQUEST [%s] class=%s sub=%s route=%s handler=%s det=%s llm=%s latency=%dms",
            meta.request_id[:8],
            meta.request_class,
            meta.sub_type,
            meta.route_type,
            meta.handler_name,
            meta.used_deterministic_handler,
            meta.used_llm,
            meta.latency_ms,
        )
        if self._event_logger:
            try:
                self._event_logger.log_event("system", "assistant.request_routed", meta.to_dict())
            except Exception:
                pass
