#!/usr/bin/env python3
"""
anion_assistant.py — Anion OS Phase F: Deep Intelligence Loop

Provides a conversational interface grounded in system state.
All requests route through the canonical Phase F request pipeline:
  classify → deterministic route → grounded handler → LLM fallback

Phase F additions:
  - Unified request router for all UI surfaces
  - Deterministic grounded handlers for system-state queries
  - Insight synthesis from combined signals
  - Meta transparency (why did you say that)
  - Behavior timing / interruption control
  - Grounded fallback policy
"""

import json
import logging
import os
import sys
import threading
import time
import uuid
from typing import Any, Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# Phase A imports
from assistant.personality import ANION_SYSTEM_PROMPT
from assistant.prompt_builder import build_enriched_prompt
from assistant.cache import AssistantCache
from assistant.greeting import build_session_greeting, build_greeting_with_llm
from assistant.plan_formatter import format_plan_conversational
from assistant.retrieval import MemoryRetrieval
from assistant.streaming import StreamingSession, StreamEvent

# Phase F imports
from assistant.request_router import RequestRouter, classify_request, RequestClass
from assistant.grounded_handlers import GroundedHandlers
from assistant.response_composer import compose_grounded_response
from assistant.insights import InsightEngine
from assistant.interruption import InterruptionTimer
from assistant.meta_explain import MetaExplainer

QUERY_COMMAND = "command"
QUERY_QUERY = "query"
QUERY_HYBRID = "hybrid"

class AssistantSessionMemory:
    def __init__(self, max_messages=30, max_actions=15):
        self.history = []
        self.max_messages = max_messages
        self.max_actions = max_actions

    def push_message(self, role: str, text: str, qtype: str = ""):
        self.history.append({"role": role, "text": text, "qtype": qtype})
        if len(self.history) > self.max_messages:
            self.history = self.history[-self.max_messages:]

    def push_action(self, intent: str, plan_id: str = "", confidence: float = 0.0):
        self.history.append({"role": "system_action", "intent": intent, "plan_id": plan_id, "confidence": confidence})
        if len(self.history) > self.max_actions:
            self.history = [h for h in self.history if h.get("role") != "system_action"] + \
                           [h for h in self.history if h.get("role") == "system_action"][-self.max_actions:]

    def recent(self, count=5):
        return self.history[-count:]

def sanitize_user_message(msg: str) -> str:
    return msg.strip()

def classify_message(msg: str) -> str:
    lq = msg.lower()
    
    # 1. Semantic + Action Hybrid
    if any(kw in lq for kw in ("related", "similar", "belong", "what", "find")) and any(kw in lq for kw in ("open", "run", "launch", "execute")):
        return QUERY_HYBRID
        
    # 2. Hybrid general
    if "and" in lq and ("open" in lq or "run" in lq or "create" in lq) and ("what" in lq or "how" in lq or "why" in lq):
        return QUERY_HYBRID
        
    # 3. Pure Semantic Queries
    if any(kw in lq for kw in ("show related files", "similar to this", "related to this", "what belongs to")):
        return "semantic_query"
        
    # 4. Command
    if any(kw in lq for kw in ("create", "open", "run", "delete", "move", "start", "stop", "launch")):
        return QUERY_COMMAND
        
    # 5. General Query
    return QUERY_QUERY

def build_grounded_response(msg: str, ctx: dict, session: AssistantSessionMemory) -> str:
    if not ctx:
        return "I don't have enough context."
    
    out = ["Current context:"]
    
    metrics = ctx.get("system_metrics")
    if metrics:
        out.append("System Metrics:")
        out.append(f"- CPU: {metrics.get('cpu', 'Unknown')}")
        out.append(f"- RAM: {metrics.get('ram', 'Unknown')}")
        out.append(f"- Battery: {metrics.get('battery', 'Unknown')}")
        
    events = ctx.get("events", [])
    if events:
        out.append("Recent activity:")
        for e in events:
            out.append(f"- {e.get('event')}")
            
    files = ctx.get("files", [])
    if files:
        out.append("Related files:")
        for f in files:
            out.append(f"- {f.get('path')}")
            
    return "\n".join(out)

class AssistantSuggestion:
    def __init__(self, text, reason, confidence, suggestion_type="action"):
        self.text = text
        self.reason = reason
        self.confidence = confidence
        self.suggestion_type = suggestion_type

def build_assistant_suggestions(query_type: str, ctx: dict, plan: dict = None) -> List[AssistantSuggestion]:
    suggestions = []
    if (query_type == QUERY_HYBRID or plan) and plan and plan.get("intent"):
        intent_desc = plan.get("intent", "Execute action")
        if len(intent_desc) > 35:
            intent_desc = intent_desc[:32] + "..."
        suggestions.append(AssistantSuggestion(f"Execute: {intent_desc}", "You requested an action.", 0.9, "action"))
    elif query_type == QUERY_HYBRID or plan:
        suggestions.append(AssistantSuggestion("Run plan", "You requested an action.", 0.9, "action"))
        
    if ctx.get("files"):
        suggestions.append(AssistantSuggestion("Show related files details", "There are related files in the context.", 0.8, "info"))
    return suggestions


import gi
gi.require_version('GLib', '2.0')
from gi.repository import GLib

from pydbus import SessionBus
from pydbus.generic import signal

logging.basicConfig(level=logging.INFO, format='%(asctime)s - [%(name)s] %(levelname)s: %(message)s')
logger = logging.getLogger("anion-assistant")

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434/api/generate")
DEFAULT_MODEL = os.environ.get("ANION_MODEL", "qwen2.5-coder:3b")

# Phase A: Use unified system prompt from personality module
SYSTEM_PROMPT = ANION_SYSTEM_PROMPT

class AnionAssistantService:
    """
    <node>
      <interface name='org.anion.v1.Assistant'>
        <method name='Chat'>
          <arg type='s' name='message' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='ChatStream'>
          <arg type='s' name='message' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='GetGreeting'>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='GetHistory'>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='ClearHistory'>
          <arg type='b' name='result' direction='out'/>
        </method>
        <signal name='MessageReceived'>
          <arg type='s' name='message_json'/>
        </signal>
        <signal name='StreamToken'>
          <arg type='s' name='token_json'/>
        </signal>
      </interface>
    </node>
    """
    MessageReceived = signal()
    StreamToken = signal()

    def __init__(self, bus):
        self.bus = bus
        self.history: List[Dict[str, str]] = []  # Session-level memory
        self.lock = threading.RLock()
        
        try:
            from anion_ct import EventLogger
            self.event_logger = EventLogger()
        except ImportError:
            self.event_logger = None

        try:
            from anion_ollama import get_gateway
            self.gateway = get_gateway(self.event_logger)
        except ImportError:
            self.gateway = None

        # Phase A: Response cache
        self._cache = AssistantCache(max_entries=64, ttl_seconds=120.0)

        # Phase A: Memory retrieval layer
        self._retrieval = MemoryRetrieval(gateway=self.gateway)

        # Phase A: Active streaming session
        self._streaming_session: Optional[StreamingSession] = None

        # Phase F: Initialize intelligence loop components
        self._insight_engine = InsightEngine(event_logger=self.event_logger)
        self._interruption_timer = InterruptionTimer(event_logger=self.event_logger)
        self._grounded_handlers = GroundedHandlers(
            event_logger=self.event_logger,
        )
        self._meta_explainer = MetaExplainer(
            insight_engine=self._insight_engine,
            continuity_engine=None,
            event_logger=self.event_logger,
        )
        # Phase G: Initialize Desktop Action Layer
        from anion_desktop import WindowManager
        from anion_desktop_actions import DesktopActionExecutor
        self._wm = WindowManager()
        self._desktop_executor = DesktopActionExecutor(wm=self._wm, event_logger=self.event_logger)

        self._request_router = RequestRouter(
            grounded_handlers=self._grounded_handlers,
            response_composer=None,
            insight_engine=self._insight_engine,
            meta_explainer=self._meta_explainer,
            interruption_controller=self._interruption_timer,
            event_logger=self.event_logger,
            desktop_action_executor=self._desktop_executor,  # Phase G
        )

    def _fetch_grounding_context(self, query: str) -> str:
        """Fetch data from Memory, Context, Workspace, and Search."""
        context_parts = []
        
        # 1. Recent Context
        try:
            ctx_srv = self.bus.get("org.anion.v1.Context")
            ctx_str = ctx_srv.GetRecentContexts(3, "")
            if ctx_str:
                context_parts.append("RECENT ACTIVITY:\n" + ctx_str)
        except Exception:
            pass
            
        # 2. Workspace State
        try:
            ws_srv = self.bus.get("org.anion.v1.Workspace")
            ws_json = ws_srv.GetActiveWorkspace()
            if ws_json and ws_json != "{}":
                context_parts.append("ACTIVE WORKSPACE:\n" + ws_json)
        except Exception:
            pass
            
        # 3. Memory Facts
        try:
            mem_srv = self.bus.get("org.anion.v1.Memory")
            facts_json = mem_srv.GetRelevantFacts(query, 5)
            if facts_json and facts_json != "[]":
                context_parts.append("USER HABITS & MEMORY:\n" + facts_json)
        except Exception:
            pass
            
        # 4. Search / Semantic
        try:
            search_srv = self.bus.get("org.anion.v1.Search")
            search_text = search_srv.Search(query, 3)
            if search_text:
                context_parts.append("SEARCH RESULTS:\n" + search_text)
        except Exception:
            pass
            
        # 5. Coordinator State
        try:
            coord_srv = self.bus.get("org.anion.v1.Coordinator")
            state_json = coord_srv.GetLatestState()
            if state_json:
                context_parts.append("SYSTEM STATE:\n" + state_json)
        except Exception:
            pass

        return "\n\n".join(context_parts)

    def _classify_intent(self, message: str) -> str:
        """Classify message as 'command', 'query', or 'hybrid'."""
        prompt = f"""Classify the following user message into exactly one of these categories:
- command: The user wants the system to perform an action (e.g. "open a file", "create a folder", "run tests")
- query: The user is asking a question about the system or context (e.g. "what am I doing?", "what changed?")
- hybrid: The user is asking a question and implicitly or explicitly requesting an action.

User message: "{message}"

Respond with ONLY the category name (command, query, or hybrid)."""

        if self.gateway:
            res = self.gateway.generate(prompt=prompt, system_prompt="You are a classifier.", options={"temperature": 0.0})
            if res.ok:
                ans = res.output.strip().lower()
                if "command" in ans: return "command"
                if "hybrid" in ans: return "hybrid"
                return "query"
        
        # Fallback heuristic
        lq = message.lower()
        if any(kw in lq for kw in ("create", "open", "run", "delete", "move", "start", "stop")):
            return "command"
        return "query"

    def Chat(self, message: str) -> str:
        """Process a chat message — Phase F canonical pipeline.

        All requests route through:
          1. Phase F request router (classify + deterministic grounding)
          2. Semantic interception (existing)
          3. Intent/plan path (existing)
          4. LLM enriched prompt (fallback)
        """
        start_time = time.time()
        msg_id = str(uuid.uuid4())

        if self.event_logger:
            self.event_logger.log_event("system", "assistant.query_received", {"message_id": msg_id, "length": len(message)})
            self.event_logger.log_event("system", "assistant.message_received", {"role": "user", "content": message})

        with self.lock:
            self.history.append({"role": "user", "content": message, "id": msg_id})

        # Phase F: Signal user input for interruption timing
        self._interruption_timer.on_user_input()

        # ── Phase F: Canonical request routing ──
        context_data = self._build_context_dict()
        memory_data = self._build_memory_dict(message)
        continuity_ctx = self._build_continuity_context()

        routed = self._request_router.route(
            message=message,
            context=context_data,
            memory=memory_data,
            continuity_context=continuity_ctx,
            gateway=self.gateway,
        )

        # If deterministic handler answered, return immediately
        if not routed.get("needs_llm", True) and routed.get("content"):
            route_meta = routed.get("meta", {})
            result_payload = {
                "id": msg_id,
                "role": "assistant",
                "content": routed["content"],
                "explanation": "",
                "suggestions": [],
                "plan": None,
                "type": route_meta.get("request_class", "query"),
                "route": route_meta,
            }
            # Attach insight preview if available
            if routed.get("insight"):
                result_payload["insight"] = routed["insight"].to_dict() if hasattr(routed["insight"], "to_dict") else {}

            self._finalize_response(result_payload, msg_id, start_time)
            result_str = json.dumps(result_payload)
            GLib.idle_add(self.MessageReceived, result_str)
            return result_str

        # ── Existing paths for non-deterministic requests ──

        # 1. Classify via existing method
        msg_type = self._classify_intent(message)

        # Semantic Query Interception
        lq = message.lower()
        is_semantic = any(kw in lq for kw in ("related files", "similar to", "belongs to", "show related"))

        plan_data = None

        if is_semantic:
            semantic_results = []
            context_target = None
            try:
                ws_srv = self.bus.get("org.anion.v1.Workspace")
                ws_json = ws_srv.GetActiveWorkspace()
                if ws_json and ws_json != "{}":
                    context_target = json.loads(ws_json).get("id")
            except Exception:
                pass
            if context_target:
                try:
                    sem_srv = self.bus.get("org.anion.v1.Semantic")
                    sem_res_str = sem_srv.ContextualSearch(int(context_target), 5)
                    semantic_results = json.loads(sem_res_str)
                except Exception:
                    pass
            if self.event_logger:
                self.event_logger.log_event("system", "semantic.assistant_query_executed", {
                    "query": message, "resolved_context": str(context_target),
                    "result_count": len(semantic_results),
                    "latency_ms": int((time.time() - start_time) * 1000)
                })
            if msg_type in ("command", "hybrid") or "open" in lq:
                msg_type = "hybrid"
            if not semantic_results:
                payload = {"id": str(uuid.uuid4()), "role": "assistant",
                           "content": "I don't have enough context.",
                           "explanation": "", "suggestions": [], "plan": None, "type": msg_type}
                return json.dumps(payload)
            if msg_type in ("command", "hybrid") or "open" in lq:
                msg_type = "hybrid"
                plan_data = {
                    "intent": "Open related files (Deterministic)",
                    "intent_class": "filesystem",
                    "steps": [{"tool": "system.run_safe_command", "args": {"command": f"xdg-open {r['path']}"}} for r in semantic_results if "path" in r]
                }
            files_list = "\n".join([f"- {r.get('path', '')}" for r in semantic_results])
            result_payload = {
                "id": str(uuid.uuid4()), "role": "assistant",
                "content": f"Here are the related files:\n{files_list}",
                "explanation": "Retrieved from Semantic UX engine based on current context.",
                "suggestions": [], "plan": plan_data, "type": msg_type
            }
            return json.dumps(result_payload)

        # 2. Handle commands via Intent Engine
        if msg_type in ("command", "hybrid"):
            try:
                intent_srv = self.bus.get("org.anion.v1.Intent")
                plan_json = intent_srv.CreatePlan(message)
                if plan_json:
                    plan_data = json.loads(plan_json)
            except Exception as e:
                logger.error(f"Failed to create plan: {e}")

        # Check cache
        cache_fp = AssistantCache.context_fingerprint(workspace=self._get_workspace_name())
        cached = self._cache.get(message, "conversation", cache_fp)
        if cached:
            result_payload = json.loads(cached)
            result_payload["cached"] = True
            result_str = json.dumps(result_payload)
            GLib.idle_add(self.MessageReceived, result_str)
            return result_str

        # 3. Build enriched prompt via shared builder
        retrieved = []
        try:
            ret_ctx = self._retrieval.build_retrieval_context(message, context_data)
            retrieved = ret_ctx.get("memories", [])
        except Exception:
            pass

        prompt_parts = build_enriched_prompt(
            user_input=message, context=context_data, memory=memory_data,
            mode="conversation", retrieved_memories=retrieved, plan_data=plan_data,
        )

        result_payload = {
            "id": msg_id, "role": "assistant",
            "content": "I don't have enough context.",
            "explanation": "", "suggestions": [], "plan": plan_data, "type": msg_type,
            "route": routed.get("meta", {}),
        }

        if plan_data:
            plan_data["human_text"] = format_plan_conversational(plan_data)

        if self.gateway:
            res = self.gateway.generate(
                prompt=prompt_parts["user_prompt"], model=DEFAULT_MODEL,
                system_prompt=prompt_parts["system_prompt"],
                options={"temperature": 0.2}, timeout=15.0
            )
            if res.ok and not res.fallback_used:
                result_payload["content"] = res.output.strip()
            else:
                if self.event_logger:
                    self.event_logger.log_event("system", "assistant.response_failed",
                                                {"reason": res.error or res.fallback_reason})

        self._finalize_response(result_payload, msg_id, start_time)

        result_str = json.dumps(result_payload)
        self._cache.put(message, "conversation", result_str, cache_fp)
        GLib.idle_add(self.MessageReceived, result_str)
        return result_str

    def _finalize_response(self, payload: Dict, msg_id: str, start_time: float) -> None:
        """Phase F: Common response finalization — history, logging, timing."""
        latency_ms = int((time.time() - start_time) * 1000)
        with self.lock:
            self.history.append({"role": "assistant", "content": payload["content"], "id": msg_id})
            if len(self.history) > 20:
                self.history = self.history[-20:]
        if self.event_logger:
            self.event_logger.log_event("system", "assistant.response_generated", {
                "message_id": msg_id, "type": payload.get("type", ""),
                "latency_ms": latency_ms, "has_plan": bool(payload.get("plan")),
                "route": payload.get("route", {}),
            })
        self._interruption_timer.on_assistant_interaction()

    def _build_continuity_context(self) -> Optional[Dict[str, Any]]:
        """Phase F: Build continuity context from D-Bus or local continuity engine."""
        try:
            mem_srv = self.bus.get("org.anion.v1.Memory")
            summary_json = mem_srv.GetRelevantFacts("session summary", 3)
            if summary_json and summary_json != "[]":
                facts = json.loads(summary_json)
                return {
                    "last_session_summary": facts[0].get("value_json", "") if facts else "",
                    "relevant_memories": facts,
                    "patterns": [],
                }
        except Exception:
            pass
        return None

    def GetHistory(self) -> str:
        with self.lock:
            return json.dumps(self.history)

    def ClearHistory(self) -> bool:
        with self.lock:
            self.history.clear()
        self._cache.clear()
        return True

    def GetGreeting(self) -> str:
        """Phase A: Generate context-aware session greeting."""
        context_data = self._build_context_dict()
        memory_data = self._build_memory_dict("")
        retrieved = []
        try:
            ret_ctx = self._retrieval.build_retrieval_context("", context_data)
            retrieved = ret_ctx.get("memories", [])
        except Exception:
            pass
        greeting = build_greeting_with_llm(
            context_data, memory_data, retrieved, gateway=self.gateway
        )
        if self.event_logger:
            self.event_logger.log_event("system", "assistant_greeting", {
                "text": greeting,
                "source_context": context_data.get("workspace", ""),
            })
        return json.dumps({"text": greeting})

    def ChatStream(self, message: str) -> str:
        """Phase A: Start a streaming chat response. Returns stream session ID."""
        msg_id = str(uuid.uuid4())
        context_data = self._build_context_dict()
        memory_data = self._build_memory_dict(message)
        retrieved = []
        try:
            ret_ctx = self._retrieval.build_retrieval_context(message, context_data)
            retrieved = ret_ctx.get("memories", [])
        except Exception:
            pass
        prompt_parts = build_enriched_prompt(
            user_input=message,
            context=context_data,
            memory=memory_data,
            mode="conversation",
            retrieved_memories=retrieved,
        )

        def on_event(event: StreamEvent):
            token_data = {
                "session_id": msg_id,
                "event_type": event.event_type,
                "token": event.token,
                "accumulated": event.accumulated,
                "done": event.done,
                "error": event.error,
            }
            try:
                GLib.idle_add(self.StreamToken, json.dumps(token_data))
            except Exception:
                pass

        self._streaming_session = StreamingSession(
            on_event=on_event,
            event_logger=self.event_logger,
        )
        self._streaming_session.start(
            prompt=prompt_parts["user_prompt"],
            system_prompt=prompt_parts["system_prompt"],
            model=DEFAULT_MODEL,
            options={"temperature": 0.2},
        )
        return json.dumps({"session_id": msg_id, "status": "streaming"})

    # Phase A: Helper methods for building context/memory dicts

    def _build_context_dict(self) -> Dict[str, Any]:
        """Build context dict from D-Bus services and local Desktop State."""
        ctx: Dict[str, Any] = {}
        
        # Phase G: Inject real-time desktop state
        if hasattr(self, '_wm'):
            ctx["desktop"] = self._wm.get_context_dict()
        try:
            ws_srv = self.bus.get("org.anion.v1.Workspace")
            ws_json = ws_srv.GetActiveWorkspace()
            if ws_json and ws_json != "{}":
                ws = json.loads(ws_json)
                ctx["workspace"] = ws.get("name", "")
        except Exception:
            pass
        try:
            ctx_srv = self.bus.get("org.anion.v1.Context")
            ctx_str = ctx_srv.GetRecentContexts(5, "")
            if ctx_str:
                snapshots = json.loads(ctx_str)
                if snapshots:
                    ctx["active_app"] = snapshots[0].get("active_app", "")
                    ctx["events"] = [{"event": s.get("active_window_title", "")} for s in snapshots[:5]]
        except Exception:
            pass
        return ctx

    def _build_memory_dict(self, message: str) -> Dict[str, Any]:
        """Build memory dict from D-Bus services."""
        mem: Dict[str, Any] = {}
        try:
            mem_srv = self.bus.get("org.anion.v1.Memory")
            facts_json = mem_srv.GetRelevantFacts(message, 5)
            if facts_json and facts_json != "[]":
                mem["relevant_facts"] = json.loads(facts_json)
        except Exception:
            pass
        mem["chat_history"] = [
            {"role": h.get("role", ""), "text": h.get("content", "")}
            for h in self.history[-5:]
        ]
        return mem

    def _get_workspace_name(self) -> str:
        try:
            ws_srv = self.bus.get("org.anion.v1.Workspace")
            ws_json = ws_srv.GetActiveWorkspace()
            if ws_json and ws_json != "{}":
                return json.loads(ws_json).get("name", "")
        except Exception:
            pass
        return ""


def main():
    logger.info("Starting anion-assistant service...")
    sys_path = os.path.dirname(os.path.abspath(__file__))
    if sys_path not in sys.path:
        sys.path.insert(0, sys_path)

    bus = SessionBus()
    service = AnionAssistantService(bus)
    bus.publish("org.anion.v1.Assistant", service)
    logger.info("D-Bus service org.anion.v1.Assistant started.")
    
    # Emit observability event
    try:
        from anion_ct import EventLogger
        el = EventLogger()
        el.log_event("system", "assistant.chat_opened", {})
    except Exception:
        pass
    
    loop = GLib.MainLoop()
    try:
        loop.run()
    except KeyboardInterrupt:
        logger.info("Exiting...")

if __name__ == "__main__":
    main()
