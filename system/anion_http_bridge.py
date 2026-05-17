#!/usr/bin/env python3
"""
anion_http_bridge.py — Phase T: HTTP Bridge for Tauri Frontend

Exposes the existing aniond UNIX socket API as a local HTTP server.
The Tauri frontend connects to this instead of the UNIX socket directly.

Features:
- JSON RPC passthrough to aniond via UNIX socket
- Server-Sent Events (SSE) for streaming chat responses
- CORS headers for local Tauri WebView access
- Greeting, suggestions, nudges, awareness endpoints
- Plan approval/rejection endpoints

Runs alongside aniond — does NOT replace it.
"""

from __future__ import annotations

import json
import os
import socket
import sys
import threading
import time
import urllib.request
import urllib.error
from http.server import HTTPServer, BaseHTTPRequestHandler
from typing import Any, Dict, Optional

# Daemon socket path
DEFAULT_SOCK = os.path.expanduser(os.environ.get("ANIOND_SOCK", "~/.anion/aniond.sock"))
HTTP_PORT = int(os.environ.get("ANION_HTTP_PORT", "9120"))
OLLAMA_BASE_URL = os.environ.get("ANION_OLLAMA_URL", "http://127.0.0.1:11434")
DEFAULT_MODEL = os.environ.get("ANION_MODEL", "qwen2.5-coder:3b")

# Import assistant modules for greeting/suggestion/nudge generation
try:
    from assistant.greeting import build_session_greeting
    from assistant.suggestions import SuggestionEngine
    from assistant.nudges import NudgeEngine, NudgeEvent
    from assistant.anticipation import AnticipationEngine
    from assistant.personality import ANION_SYSTEM_PROMPT
    from assistant.prompt_builder import build_enriched_prompt
    from assistant.presence_formatter import (
        format_session_duration,
        format_focus_context,
        format_workspace_label,
        format_nudge_preview,
        format_anion_status,
        format_status_emoji,
    )
    HAS_ASSISTANT = True
except ImportError:
    HAS_ASSISTANT = False
    ANION_SYSTEM_PROMPT = "You are Anion, a helpful AI assistant."

# Phase H++ imports
try:
    from assistant.first_experience import FirstExperienceEngine
    from assistant.suggestions_v2 import SuggestionEngineV2
    from assistant.policy import BehaviorPolicyEngine
    from assistant.feedback import FeedbackEngine
    from assistant.session_metrics import SessionMetrics
    from assistant.wow_engine import WowEngine
    from assistant.trust_guard import TrustGuard
    HAS_PHASE_HPP = True
except ImportError:
    HAS_PHASE_HPP = False

# Phase R imports
try:
    from assistant.activation import ActivationEngine
    from assistant.validation import ValidationEngine
    from assistant.policy_refinement import PolicyRefinementEngine
    HAS_PHASE_R = True
except ImportError:
    HAS_PHASE_R = False

# Phase S imports
try:
    from semantic_threads import SemanticThreadEngine
    from semantic_time_views import TemporalViewEngine
    from semantic_activation import SemanticActivationLayer
    from semantic_thread_ux import SemanticThreadUX
    from semantic_thread_audit import SemanticThreadAudit
    HAS_PHASE_S = True
except ImportError:
    HAS_PHASE_S = False

# Import presence engine
try:
    from anion_presence import PresenceEngine, PresenceState
    HAS_PRESENCE = True
except ImportError:
    HAS_PRESENCE = False

# Phase K imports
try:
    from anion_deep_context import DeepContextEngine
    from anion_resource_control import (
        ResourceMonitor as ResourceMonitorK,
        ResourcePolicyEngine,
        CgroupController,
        ActivePolicyTracker,
    )
    from anion_time_travel import TimeTravelEngine
    from assistant.resource_policy import ResourcePolicyAssistant
    from assistant.recovery_assistant import RecoveryAssistant
    HAS_PHASE_K = True
except ImportError:
    HAS_PHASE_K = False

# Phase UX-K+++ Brain Health imports
try:
    from anion_brain_health import (
        get_brain_snapshot as _brain_snapshot,
        get_subsystem_nodes as _brain_nodes,
        get_recent_events as _brain_events,
        check_subsystem as _brain_check,
    )
    HAS_BRAIN_HEALTH = True
except ImportError:
    HAS_BRAIN_HEALTH = False

# Phase JΩ Companion imports
try:
    from assistant.companion_orchestrator import CompanionOrchestrator
    from assistant.model_router import ModelRouter
    from assistant.privacy_redactor import PrivacyRedactor, PrivacySettings
    from assistant.live_voice import LiveVoiceSystem
    HAS_PHASE_J = True
except ImportError:
    HAS_PHASE_J = False

# ── Daemon RPC ──

def daemon_call(op: str, payload: Optional[Dict[str, Any]] = None,
                sock_path: str = DEFAULT_SOCK, timeout: float = 10.0) -> Dict[str, Any]:
    """Send a single RPC to aniond via UNIX socket."""
    req = {"op": op, "payload": payload or {}}
    raw = json.dumps(req, ensure_ascii=False).encode("utf-8")

    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(sock_path)
        s.sendall(raw)
        resp_bytes = b""
        while True:
            chunk = s.recv(65536)
            if not chunk:
                break
            resp_bytes += chunk
        if not resp_bytes:
            return {"ok": False, "error": "empty response from daemon"}
        return json.loads(resp_bytes.decode("utf-8", errors="replace"))
    except socket.timeout:
        return {"ok": False, "error": "timeout calling daemon"}
    except FileNotFoundError:
        return {"ok": False, "error": f"socket not found: {sock_path}"}
    except ConnectionRefusedError:
        return {"ok": False, "error": "connection refused"}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    finally:
        try:
            s.close()
        except Exception:
            pass


# ── Shared State ──

class BridgeState:
    """Shared state for the HTTP bridge."""

    def __init__(self):
        self.suggestion_engine = SuggestionEngine() if HAS_ASSISTANT else None
        self.nudge_engine = NudgeEngine() if HAS_ASSISTANT else None
        self.anticipation_engine = AnticipationEngine() if HAS_ASSISTANT else None
        self.presence_engine = PresenceEngine() if HAS_PRESENCE else None
        self._context_cache: Dict[str, Any] = {}
        self._context_ts: float = 0
        self._greeting_cache: str = ""
        self._greeting_ts: float = 0

        # Phase H++ engines
        if HAS_PHASE_HPP:
            self.first_experience = FirstExperienceEngine()
            self.suggestion_v2 = SuggestionEngineV2()
            self.policy_engine = BehaviorPolicyEngine()
            feedback_path = os.path.expanduser("~/.anion/feedback_state.json")
            self.feedback_engine = FeedbackEngine(persist_path=feedback_path)
            metrics_dir = os.path.expanduser("~/.anion/metrics/")
            self.session_metrics = SessionMetrics(persist_dir=metrics_dir)
            self.wow_engine = WowEngine()
            self.trust_guard = TrustGuard()
            # Start session tracking
            self.session_metrics.on_session_start()
            self.wow_engine.on_session_start()
        else:
            self.first_experience = None
            self.suggestion_v2 = None
            self.policy_engine = None
            self.feedback_engine = None
            self.session_metrics = None
            self.wow_engine = None
            self.trust_guard = None

        # Phase R engines
        if HAS_PHASE_R:
            self.activation_engine = ActivationEngine()
            validation_path = os.path.expanduser("~/.anion/validation_state.json")
            self.validation_engine = ValidationEngine(persist_path=validation_path)
            self.refinement_engine = PolicyRefinementEngine()
            self.validation_engine.record_session_start()
        else:
            self.activation_engine = None
            self.validation_engine = None
            self.refinement_engine = None

        # Phase S engines
        if HAS_PHASE_S:
            try:
                from anion_ct import EventLogger as _EL
                _logger = _EL()
                self.thread_engine = SemanticThreadEngine(
                    _logger._conn, _logger._lock, _logger)
                self.time_engine = TemporalViewEngine(
                    thread_engine=self.thread_engine, event_logger=_logger)
                self.semantic_activation = SemanticActivationLayer(
                    thread_engine=self.thread_engine, time_engine=self.time_engine,
                    event_logger=_logger)
                self.thread_ux = SemanticThreadUX(
                    activation_layer=self.semantic_activation,
                    thread_engine=self.thread_engine)
                self.thread_audit = SemanticThreadAudit(
                    _logger._conn, _logger._lock, self.thread_engine)
                # Note: run_thread_audit should be called periodically by the coordinator/tick
            except Exception:
                self.thread_engine = None
                self.time_engine = None
                self.semantic_activation = None
                self.thread_ux = None
                self.thread_audit = None
        else:
            self.thread_engine = None
            self.time_engine = None
            self.semantic_activation = None
            self.thread_ux = None
            self.thread_audit = None

        # Phase K engines
        if HAS_PHASE_K:
            try:
                from anion_ct import EventLogger as _ELK
                _logk = _ELK()
                from anion_deep_context import ensure_deep_context_tables
                from anion_resource_control import ensure_resource_tables
                from anion_time_travel import ensure_snapshot_tables
                ensure_deep_context_tables(_logk)
                ensure_resource_tables(_logk)
                ensure_snapshot_tables(_logk)

                self.deep_context_engine = DeepContextEngine(logger=_logk)
                self.resource_monitor_k = ResourceMonitorK(logger=_logk)
                self.resource_policy_engine = ResourcePolicyEngine(
                    logger=_logk, monitor=self.resource_monitor_k)
                self.cgroup_controller = CgroupController(logger=_logk)
                self.policy_tracker = ActivePolicyTracker(logger=_logk)
                self.time_travel_engine = TimeTravelEngine(logger=_logk)
                self.resource_policy_assistant = ResourcePolicyAssistant(
                    resource_monitor=self.resource_monitor_k,
                    policy_engine=self.resource_policy_engine,
                    policy_tracker=self.policy_tracker)
                self.recovery_assistant = RecoveryAssistant(
                    time_travel_engine=self.time_travel_engine)
            except Exception:
                self.deep_context_engine = None
                self.resource_monitor_k = None
                self.resource_policy_engine = None
                self.cgroup_controller = None
                self.policy_tracker = None
                self.time_travel_engine = None
                self.resource_policy_assistant = None
                self.recovery_assistant = None
        else:
            self.deep_context_engine = None
            self.resource_monitor_k = None
            self.resource_policy_engine = None
            self.cgroup_controller = None
            self.policy_tracker = None
            self.time_travel_engine = None
            self.resource_policy_assistant = None
            self.recovery_assistant = None

        # Phase JΩ Companion
        if HAS_PHASE_J:
            try:
                self.companion = CompanionOrchestrator(cloud_enabled=True)
            except Exception:
                self.companion = None
        else:
            self.companion = None

    def get_brain_state(self) -> Dict[str, Any]:
        """Aggregate system state into clean neural clusters for the Brain UI visualization."""
        import time as _t
        import random

        nodes = [
            {"id": "core-node", "label": "Assistant Core", "zone": "core", "color": "#fbbf24", "status": "active", "latency_ms": 40},
            {"id": "n1", "label": "Reasoning", "zone": "core", "color": "#a855f7", "status": "active", "latency_ms": 15},
            {"id": "n2", "label": "Planning", "zone": "core", "color": "#a855f7", "status": "active", "latency_ms": 12},
            {"id": "n3", "label": "Context", "zone": "awareness", "color": "#06b6d4", "status": "active", "latency_ms": 18},
            {"id": "n4", "label": "Vision", "zone": "awareness", "color": "#06b6d4", "status": "active", "latency_ms": 14},
            {"id": "n5", "label": "Semantic", "zone": "memory", "color": "#3b82f6", "status": "active", "latency_ms": 20},
            {"id": "n6", "label": "Episodic", "zone": "memory", "color": "#3b82f6", "status": "active", "latency_ms": 10},
            {"id": "n7", "label": "Executor", "zone": "action", "color": "#22c55e", "status": "active", "latency_ms": 25},
            {"id": "n8", "label": "Keyboard", "zone": "action", "color": "#22c55e", "status": "active", "latency_ms": 8},
            {"id": "n9", "label": "Language", "zone": "core", "color": "#a855f7", "status": "active", "latency_ms": 22},
            {"id": "n10", "label": "Math", "zone": "core", "color": "#a855f7", "status": "active", "latency_ms": 5},
            {"id": "n11", "label": "Audio", "zone": "awareness", "color": "#06b6d4", "status": "active", "latency_ms": 11},
            {"id": "n12", "label": "Presence", "zone": "awareness", "color": "#06b6d4", "status": "active", "latency_ms": 30},
            {"id": "n13", "label": "Working", "zone": "memory", "color": "#3b82f6", "status": "active", "latency_ms": 28},
            {"id": "n14", "label": "LongTerm", "zone": "memory", "color": "#3b82f6", "status": "active", "latency_ms": 15},
            {"id": "n15", "label": "Mouse", "zone": "action", "color": "#22c55e", "status": "active", "latency_ms": 9},
            {"id": "n16", "label": "Terminal", "zone": "action", "color": "#22c55e", "status": "active", "latency_ms": 18},
        ]
        
        edges = [
            {"from": "core-node", "to": "n3", "type": "cross"},
            {"from": "core-node", "to": "n5", "type": "cross"},
            {"from": "n1", "to": "core-node", "type": "cross"},
            {"from": "n7", "to": "core-node", "type": "cross"},
            {"from": "n12", "to": "core-node", "type": "cross"},
            {"from": "n1", "to": "n3", "type": "cross"},
            {"from": "n1", "to": "n5", "type": "cross"},
            {"from": "n2", "to": "n7", "type": "cross"},
            {"from": "n3", "to": "n12", "type": "cross"},
            {"from": "n4", "to": "n11", "type": "cross"},
            {"from": "n5", "to": "n13", "type": "cross"},
            {"from": "n7", "to": "n15", "type": "cross"},
            {"from": "n9", "to": "n10", "type": "cross"},
            {"from": "n13", "to": "n14", "type": "cross"},
            {"from": "n16", "to": "n7", "type": "cross"},
            {"from": "n1", "to": "n9", "type": "cross"},
            {"from": "n3", "to": "n4", "type": "cross"},
            {"from": "n12", "to": "n13", "type": "cross"},
            {"from": "n12", "to": "n1", "type": "cross"},
            {"from": "n13", "to": "n1", "type": "cross"},
            {"from": "n7", "to": "n16", "type": "cross"}
        ]

        pulses = []
        ctx = self.get_context()
        try:
            ev_resp = daemon_call("events_tail", {"n": 5})
            if ev_resp and ev_resp.get("ok"):
                events = ev_resp.get("data", [])
                if isinstance(events, dict) and "rows" in events:
                    events = events["rows"]
                    
                zone_nodes = {"core": [], "awareness": [], "memory": [], "action": []}
                for n in nodes: zone_nodes[n["zone"]].append(n["id"])
                
                def get_rand_node(zone):
                    return random.choice(zone_nodes[zone]) if zone_nodes[zone] else None

                for ev in events:
                    src = ev.get("source", "")
                    action = ev.get("action", "")
                    if not src or not action: continue
                    
                    path = []
                    pulse_type = "semantic"
                    
                    if src == "desktop":
                        path = [get_rand_node("awareness"), "core-node", get_rand_node("action")]
                    elif src in ("fs_watch", "semantic_fs"):
                        path = [get_rand_node("memory"), "core-node", get_rand_node("action")]
                    elif src == "resource":
                        path = [get_rand_node("awareness"), "core-node", get_rand_node("action")]
                        pulse_type = "resource"
                    elif src == "triage":
                        path = ["core-node", get_rand_node("action"), "core-node"]
                        pulse_type = "triage"
                    elif src == "ai":
                        path = ["core-node", get_rand_node("memory"), "core-node"]
                        pulse_type = "assistant"
                    else:
                        path = [random.choice(nodes)["id"], "core-node", random.choice(nodes)["id"]]
                        
                    path = [p for p in path if p is not None]
                    if len(path) >= 2:
                        pulses.append({"path": path, "type": pulse_type, "label": action[:20]})
        except Exception:
            pass

        mood = "Healthy"
        if len(pulses) > 3:
            mood = "Focused"
        if len(pulses) >= 5:
            mood = "Under Load"
            
        current_thread = "semantic-filesystem" if pulses else "idle-maintenance"
        recent_thoughts = [p["label"] for p in pulses[-3:]]
        
        return {
            "nodes": nodes,
            "edges": edges,
            "pulses": pulses,
            "health": {
                "total": len(nodes),
                "active": len(nodes),
                "degraded": 0,
                "down": 0,
                "overall": "healthy"
            },
            "current_activity": "processing events" if pulses else "idle",
            "mood": mood,
            "current_thread": current_thread,
            "recent_thoughts": recent_thoughts,
            "timestamp": _t.time()
        }

    def get_context(self, max_age: float = 5.0) -> Dict[str, Any]:
        """Get context from daemon with caching."""
        now = time.time()
        if (now - self._context_ts) < max_age and self._context_cache:
            return self._context_cache
        try:
            resp = daemon_call("awareness_context")
            if resp.get("ok"):
                self._context_cache = resp.get("data", {})
                self._context_ts = now
        except Exception:
            pass
        return self._context_cache

    def get_greeting(self) -> str:
        """Generate a session greeting."""
        now = time.time()
        if (now - self._greeting_ts) < 60 and self._greeting_cache:
            return self._greeting_cache
        ctx = self.get_context()
        if HAS_ASSISTANT:
            greeting = build_session_greeting(ctx, {})
        else:
            greeting = "Ready when you are."
        self._greeting_cache = greeting
        self._greeting_ts = now
        return greeting

    def get_suggestion(self) -> Optional[Dict]:
        """Get the current best suggestion chip."""
        if not self.suggestion_engine:
            return None
        ctx = self.get_context()
        chip = self.suggestion_engine.generate(ctx, {})
        if chip:
            return {
                "label": chip.label,
                "action_type": chip.action_type,
                "payload": chip.payload,
                "confidence": chip.confidence,
                "source": chip.source,
            }
        return None

    def get_nudge(self) -> Optional[Dict]:
        """Evaluate nudge triggers."""
        if not self.nudge_engine:
            return None
        ctx = self.get_context()
        nudge = self.nudge_engine.evaluate(ctx)
        if nudge:
            return {
                "nudge_type": nudge.nudge_type,
                "text": nudge.text,
                "confidence": nudge.confidence,
            }
        # Return active nudge if still showing
        active = self.nudge_engine.active_nudge
        if active:
            return {
                "nudge_type": active.nudge_type,
                "text": active.text,
                "confidence": active.confidence,
            }
        return None

    def get_anticipation(self) -> Optional[Dict]:
        """Get current anticipation."""
        if not self.anticipation_engine:
            return None
        ctx = self.get_context()
        try:
            mem_resp = daemon_call("memory_recall", {"limit": 15})
            memory = mem_resp.get("data", {}) if mem_resp.get("ok") else {}
            
            # Additional continuity fetching
            cont_resp = daemon_call("continuity_summary")
            if cont_resp.get("ok") and isinstance(cont_resp.get("data"), dict):
                memory["recent_session"] = cont_resp.get("data")
                
            desktop = {
                "workspace": ctx.get("workspace"),
                "active_app": ctx.get("active_app"),
                "active_window_title": ctx.get("active_window_title"),
            }
            ctx["active_file"] = ctx.get("active_file") or ctx.get("active_window_title")
            
            prediction = self.anticipation_engine.predict(ctx, memory, [], desktop)
            return prediction
        except Exception:
            return None

    def get_presence(self) -> Dict:
        """Get current presence state for the ambient bar."""
        ctx = self.get_context()
        result = {
            "status": "available",
            "status_emoji": "○",
            "workspace": format_workspace_label(ctx.get("workspace", "")) if HAS_ASSISTANT else (ctx.get("workspace") or "default"),
            "session_duration": format_session_duration(ctx.get("session_duration_minutes", 0)) if HAS_ASSISTANT else f"{int(ctx.get('session_duration_minutes', 0))}m",
            "focus_context": format_focus_context(ctx.get("active_window_title", "")) if HAS_ASSISTANT else "",
            "nudge_preview": "",
        }

        nudge = self.get_nudge()
        if nudge:
            result["nudge_preview"] = format_nudge_preview(nudge.get("text", "")) if HAS_ASSISTANT else nudge.get("text", "")[:48]

        anticipation = self.get_anticipation()
        result["anticipation_preview"] = anticipation.get("suggestion_label", "") if anticipation else ""

        if self.presence_engine:
            state = self.presence_engine.state.value
            result["status"] = format_anion_status(presence_state=state) if HAS_ASSISTANT else state
            if HAS_ASSISTANT:
                result["status_emoji"] = format_status_emoji(presence_state=state)
            visual = self.presence_engine.visual
            result["accent_color"] = visual.accent_color
            result["glow_intensity"] = visual.glow_intensity

        return result


_state = BridgeState()


# ── HTTP Handler ──

class BridgeHandler(BaseHTTPRequestHandler):
    """HTTP request handler for the Tauri frontend bridge."""

    def log_message(self, format, *args):
        """Suppress default logging to stderr."""
        pass

    def _set_cors(self):
        """Set CORS headers for Tauri WebView."""
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _json_response(self, data: Any, status: int = 200):
        """Send JSON response."""
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._set_cors()
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _sse_headers(self):
        """Send SSE headers for streaming."""
        self.send_response(200)
        self._set_cors()
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

    def do_OPTIONS(self):
        """Handle CORS preflight."""
        self.send_response(204)
        self._set_cors()
        self.end_headers()

    def do_GET(self):
        """Handle GET requests."""
        path = self.path.split("?")[0]

        if path == "/api/ping":
            resp = daemon_call("ping")
            self._json_response(resp)

        elif path == "/api/greeting":
            greeting = _state.get_greeting()
            self._json_response({"ok": True, "data": {"greeting": greeting}})

        elif path == "/api/suggestions":
            chip = _state.get_suggestion()
            self._json_response({"ok": True, "data": {"suggestion": chip}})

        elif path == "/api/nudge":
            nudge = _state.get_nudge()
            self._json_response({"ok": True, "data": {"nudge": nudge}})

        elif path == "/api/anticipation":
            anticipation = _state.get_anticipation()
            self._json_response({"ok": True, "data": {"anticipation": anticipation}})

        elif path == "/api/presence":
            presence = _state.get_presence()
            self._json_response({"ok": True, "data": presence})

        elif path == "/api/awareness":
            resp = daemon_call("awareness_context")
            self._json_response(resp)

        elif path == "/api/plans":
            resp = daemon_call("plans_list", {"limit": 10})
            self._json_response(resp)

        elif path == "/api/continuity":
            resp = daemon_call("continuity_summary")
            self._json_response(resp)

        elif path == "/api/goals":
            resp = daemon_call("goals_list", {"limit": 15})
            self._json_response(resp)

        elif path == "/api/memory":
            resp = daemon_call("memory_recall", {"limit": 15})
            self._json_response(resp)

        elif path == "/api/activity":
            resp = daemon_call("events_tail", {"n": 20})
            self._json_response(resp)

        # Phase H++ GET endpoints
        elif path == "/api/first_experience":
            if _state.first_experience:
                ctx = _state.get_context()
                try:
                    mem_resp = daemon_call("memory_recall", {"limit": 10})
                    memory = mem_resp.get("data", {}) if mem_resp.get("ok") else {}
                    cont_resp = daemon_call("continuity_summary")
                    continuity = cont_resp.get("data") if cont_resp.get("ok") else None
                except Exception:
                    memory, continuity = {}, None
                result = _state.first_experience.generate(ctx, memory, continuity)
                self._json_response({"ok": True, "data": result.to_dict()})
            else:
                self._json_response({"ok": False, "error": "not available"})

        elif path == "/api/suggestions_v2":
            if _state.suggestion_v2:
                ctx = _state.get_context()
                anticipation = _state.get_anticipation()
                chip = _state.suggestion_v2.generate(ctx, {}, anticipation=anticipation)
                self._json_response({"ok": True, "data": {"suggestion": chip.to_dict() if chip else None}})
            else:
                self._json_response({"ok": True, "data": {"suggestion": None}})

        elif path == "/api/feedback/stats":
            if _state.feedback_engine:
                self._json_response({"ok": True, "data": _state.feedback_engine.get_stats()})
            else:
                self._json_response({"ok": True, "data": {}})

        elif path == "/api/feedback/metrics":
            if _state.feedback_engine:
                self._json_response({"ok": True, "data": _state.feedback_engine.get_validation_metrics()})
            else:
                self._json_response({"ok": True, "data": {}})

        # Session metrics endpoints
        elif path == "/api/metrics/session":
            if _state.session_metrics:
                self._json_response({"ok": True, "data": _state.session_metrics.get_snapshot()})
            else:
                self._json_response({"ok": True, "data": {}})

        elif path == "/api/metrics/health":
            if _state.session_metrics:
                self._json_response({"ok": True, "data": _state.session_metrics.get_aggregate_health()})
            else:
                self._json_response({"ok": True, "data": {}})

        elif path == "/api/metrics/personas":
            if _state.session_metrics:
                self._json_response({"ok": True, "data": _state.session_metrics.get_persona_risks()})
            else:
                self._json_response({"ok": True, "data": {}})

        elif path == "/api/metrics/history":
            if _state.session_metrics:
                self._json_response({"ok": True, "data": _state.session_metrics.get_history(10)})
            else:
                self._json_response({"ok": True, "data": []})

        # Wow moment endpoint
        elif path == "/api/wow":
            if _state.wow_engine:
                ctx = _state.get_context()
                try:
                    mem_resp = daemon_call("memory_recall", {"limit": 10})
                    memory = mem_resp.get("data", {}) if mem_resp.get("ok") else {}
                    cont_resp = daemon_call("continuity_summary")
                    continuity = cont_resp.get("data") if cont_resp.get("ok") else None
                    anticipation = _state.get_anticipation()
                except Exception:
                    memory, continuity, anticipation = {}, None, None
                moment = _state.wow_engine.evaluate(ctx, memory, continuity, anticipation)
                self._json_response({"ok": True, "data": moment.to_dict() if moment else None})
            else:
                self._json_response({"ok": True, "data": None})

        # Phase R GET endpoints
        elif path == "/api/activation":
            if _state.activation_engine:
                ctx = _state.get_context()
                try:
                    mem_resp = daemon_call("memory_recall", {"limit": 10})
                    memory = mem_resp.get("data", {}) if mem_resp.get("ok") else {}
                    cont_resp = daemon_call("continuity_summary")
                    continuity = cont_resp.get("data") if cont_resp.get("ok") else None
                    anticipation = _state.get_anticipation()
                except Exception:
                    memory, continuity, anticipation = {}, None, None
                activations = _state.activation_engine.activate(
                    ctx, memory, anticipation=anticipation, continuity=continuity)
                self._json_response({"ok": True, "data": {
                    "activations": [a.to_dict() for a in activations],
                    "top": activations[0].to_dict() if activations else None,
                }})
            else:
                self._json_response({"ok": True, "data": {"activations": [], "top": None}})

        elif path == "/api/validation/metrics":
            if _state.validation_engine:
                self._json_response({"ok": True, "data": _state.validation_engine.get_metrics_dict()})
            else:
                self._json_response({"ok": True, "data": {}})

        elif path == "/api/refinement/state":
            if _state.refinement_engine:
                self._json_response({"ok": True, "data": _state.refinement_engine.get_state()})
            else:
                self._json_response({"ok": True, "data": {}})

        # Phase S GET endpoints
        elif path == "/api/threads":
            if _state.thread_engine:
                threads = _state.thread_engine.list_threads(limit=20)
                self._json_response({"ok": True, "data": {"threads": threads}})
            else:
                self._json_response({"ok": True, "data": {"threads": []}})

        elif path.startswith("/api/thread/"):
            thread_slug = path.split("/api/thread/")[1].split("?")[0]
            if _state.thread_engine and thread_slug:
                thread = _state.thread_engine.get_thread(thread_slug)
                if thread:
                    thread["files"] = _state.thread_engine.get_thread_files(thread["thread_id"])
                    self._json_response({"ok": True, "data": thread})
                else:
                    self._json_response({"ok": False, "error": "thread not found"}, 404)
            else:
                self._json_response({"ok": False, "error": "not available"})

        elif path == "/api/thread_resume":
            if _state.thread_ux:
                ctx = _state.get_context()
                card = _state.thread_ux.build_thread_resume_card(ctx)
                self._json_response({"ok": True, "data": card})
            else:
                self._json_response({"ok": True, "data": None})

        elif path == "/api/thread_suggestions":
            if _state.thread_ux:
                ctx = _state.get_context()
                suggestions = _state.thread_ux.get_thread_suggestions(ctx)
                self._json_response({"ok": True, "data": {"suggestions": suggestions}})
            else:
                self._json_response({"ok": True, "data": {"suggestions": []}})

        elif path == "/api/thread_changes":
            if _state.thread_ux:
                summary = _state.thread_ux.build_thread_change_summary("today")
                self._json_response({"ok": True, "data": summary})
            else:
                self._json_response({"ok": True, "data": None})

        elif path == "/api/ambient_thread":
            if _state.thread_ux:
                ctx = _state.get_context()
                label = _state.thread_ux.get_ambient_thread_label(ctx)
                self._json_response({"ok": True, "data": {"thread_label": label}})
            else:
                self._json_response({"ok": True, "data": {"thread_label": None}})

        elif path == "/api/workspace_threads":
            if _state.thread_ux:
                ctx = _state.get_context()
                ws = ctx.get("workspace", "")
                info = _state.thread_ux.get_workspace_thread_info(ws)
                drift = _state.semantic_activation.detect_workspace_thread_drift(ctx) if _state.semantic_activation else None
                self._json_response({"ok": True, "data": {"threads": info, "drift": drift}})
            else:
                self._json_response({"ok": True, "data": {"threads": {}, "drift": None}})

        elif path == "/api/cross_device":
            if _state.thread_ux and _state.thread_engine:
                ctx = _state.get_context()
                # Detect cross-device resume
                resume = _state.thread_ux.detect_cross_device_thread_resume(ctx)
                # Get ambient label
                label = _state.thread_ux.get_ambient_thread_label(ctx)
                self._json_response({"ok": True, "data": {
                    "resume": resume,
                    "ambient_label": label,
                }})
            else:
                self._json_response({"ok": True, "data": {"resume": None, "ambient_label": None}})

        # Phase K GET endpoints
        elif path == "/api/deep_context":
            if _state.deep_context_engine:
                card = _state.deep_context_engine.build_context_card()
                self._json_response({"ok": True, "data": card})
            else:
                self._json_response({"ok": True, "data": {"deep_context_available": False}})

        elif path == "/api/resource_state":
            if _state.resource_monitor_k:
                stats = _state.resource_monitor_k.snapshot()
                pressure = _state.resource_monitor_k.detect_pressure()
                top = _state.resource_monitor_k.top_processes(5)
                policies = _state.policy_tracker.list_active() if _state.policy_tracker else []
                self._json_response({"ok": True, "data": {
                    "stats": stats,
                    "pressure": pressure,
                    "top_processes": top,
                    "active_policies": policies,
                }})
            else:
                self._json_response({"ok": True, "data": {}})

        elif path == "/api/snapshots":
            if _state.time_travel_engine:
                snapshots = _state.time_travel_engine.list_snapshots()
                self._json_response({"ok": True, "data": {"snapshots": snapshots}})
            else:
                self._json_response({"ok": True, "data": {"snapshots": []}})

        elif path == "/api/triage_status":
            resp = daemon_call("triage_status")
            self._json_response(resp if resp.get("ok") else {"ok": True, "data": {}})

        elif path == "/api/brain_state":
            brain = _state.get_brain_state()
            self._json_response({"ok": True, "data": brain})

        # Phase UX-K+++ Brain Health endpoints
        elif path == "/api/brain/snapshot":
            if HAS_BRAIN_HEALTH:
                snapshot = _brain_snapshot()
                self._json_response({"ok": True, "data": snapshot})
            else:
                # Fallback to legacy brain state
                brain = _state.get_brain_state()
                self._json_response({"ok": True, "data": brain})

        elif path == "/api/brain/nodes":
            if HAS_BRAIN_HEALTH:
                nodes = _brain_nodes()
                self._json_response({"ok": True, "data": {"nodes": [n.to_dict() for n in nodes]}})
            else:
                self._json_response({"ok": True, "data": {"nodes": []}})

        elif path == "/api/brain/events":
            if HAS_BRAIN_HEALTH:
                events = _brain_events(15)
                self._json_response({"ok": True, "data": {"events": [e.to_dict() for e in events]}})
            else:
                self._json_response({"ok": True, "data": {"events": []}})

        elif path.startswith("/api/brain/subsystem/"):
            sub_id = path.split("/api/brain/subsystem/")[1].split("?")[0]
            if HAS_BRAIN_HEALTH and sub_id:
                info = _brain_check(sub_id)
                if info:
                    self._json_response({"ok": True, "data": info})
                else:
                    self._json_response({"ok": False, "error": f"subsystem '{sub_id}' not found"}, 404)
            else:
                self._json_response({"ok": False, "error": "brain health module not available"})

        elif path == "/api/models/available":
            try:
                from model_hub import ModelHub
                hub = ModelHub()
                hub.fetch_installed_models()
                hub.refresh_library(force=False)
                models = hub.get_available_models()
                roles = hub.get_roles()
                hw = hub.get_hardware_info()
                role_defs = hub.get_role_definitions()
                self._json_response({
                    "ok": True, 
                    "data": {
                        "models": models,
                        "roles": roles,
                        "hw": hw,
                        "role_defs": role_defs
                    }
                })
            except Exception as e:
                import traceback
                traceback.print_exc()
                self._json_response({"ok": False, "error": str(e)})

        elif path == "/api/system/awareness":
            try:
                import anion_vision
                vision_context = anion_vision.ask_vision_api("Describe what the user is doing on the screen in one short sentence.")
                self._json_response({
                    "ok": True,
                    "data": {
                        "situation_bulletin": vision_context or "System state normal.",
                        "active_window_context": "Desktop"
                    }
                })
            except Exception as e:
                import traceback
                traceback.print_exc()
                self._json_response({"ok": False, "error": str(e)})

        # ═══════════════════════════════════════════════════════
        # Phase JΩ — Live Companion Endpoints
        # ═══════════════════════════════════════════════════════

        elif path == "/api/companion/state":
            if HAS_PHASE_J and hasattr(_state, 'companion'):
                ctx = _state.get_context()
                data = _state.companion.get_companion_state(ctx)
                self._json_response({"ok": True, "data": data})
            else:
                self._json_response({"ok": True, "data": {
                    "mode": "ambient", "conversation": [], "suggestions": [],
                    "voice_state": {"mode": "idle", "voice_available": False},
                    "model_info": {}, "privacy_settings": {},
                }})

        elif path == "/api/companion/voice":
            if HAS_PHASE_J and hasattr(_state, 'companion'):
                data = _state.companion.voice.get_state()
                self._json_response({"ok": True, "data": data})
            else:
                self._json_response({"ok": True, "data": {"mode": "idle", "voice_available": False}})

        elif path == "/api/companion/model_info":
            if HAS_PHASE_J and hasattr(_state, 'companion'):
                data = _state.companion.model_router.get_model_info()
                self._json_response({"ok": True, "data": data})
            else:
                self._json_response({"ok": True, "data": {}})

        elif path == "/api/companion/cloud_health":
            if HAS_PHASE_J and hasattr(_state, 'companion'):
                data = _state.companion.get_cloud_health()
                self._json_response({"ok": True, "data": data})
            else:
                self._json_response({"ok": True, "data": {"reachable": False}})

        elif path == "/api/companion/privacy":
            if HAS_PHASE_J and hasattr(_state, 'companion'):
                data = _state.companion.privacy.settings.to_dict()
                self._json_response({"ok": True, "data": data})
            else:
                self._json_response({"ok": True, "data": {}})

        else:
            self._json_response({"ok": False, "error": "not found"}, 404)

    def do_POST(self):
        """Handle POST requests."""
        path = self.path.split("?")[0]
        content_length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_length) if content_length > 0 else b"{}"

        try:
            payload = json.loads(body.decode("utf-8"))
        except Exception:
            payload = {}

        if path == "/api/chat_stream":
            self._handle_chat_stream(payload)

        elif path == "/api/chat":
            self._handle_chat(payload)

        elif path == "/api/plan/approve":
            plan_id = payload.get("plan_id", "")
            resp = daemon_call("preflight", {"plan_id": plan_id, "approve": True})
            self._json_response(resp)

        elif path == "/api/plan/reject":
            plan_id = payload.get("plan_id", "")
            resp = daemon_call("preflight", {"plan_id": plan_id, "approve": False})
            self._json_response(resp)

        elif path == "/api/intent":
            text = payload.get("text", "")
            resp = daemon_call("intent_v1", {"text": text, "client": "tauri"})
            self._json_response(resp)

        elif path == "/api/rpc":
            # Generic RPC passthrough
            op = payload.get("op", "")
            rpc_payload = payload.get("payload", {})
            resp = daemon_call(op, rpc_payload)
            self._json_response(resp)

        elif path == "/api/suggestion/dismiss":
            label = payload.get("label", "")
            if _state.suggestion_engine:
                _state.suggestion_engine.dismiss(label)
            self._json_response({"ok": True})

        elif path == "/api/nudge/dismiss":
            if _state.nudge_engine:
                _state.nudge_engine.dismiss_nudge()
            self._json_response({"ok": True})

        elif path == "/api/presence/transition":
            state = payload.get("state", "idle")
            trigger = payload.get("trigger", "ui")
            if _state.presence_engine:
                _state.presence_engine.transition(state, trigger)
            self._json_response({"ok": True})

        # Phase H++ POST endpoints
        elif path == "/api/feedback/record":
            if _state.feedback_engine:
                action = payload.get("action", "")  # shown, clicked, ignored, executed
                event_id = payload.get("event_id", "")
                content_type = payload.get("content_type", "suggestion")
                label = payload.get("label", "")
                source = payload.get("source", "")
                if action == "shown":
                    eid = _state.feedback_engine.record_shown(content_type, label, source)
                    self._json_response({"ok": True, "data": {"event_id": eid}})
                elif action == "clicked" and event_id:
                    _state.feedback_engine.record_clicked(event_id)
                    self._json_response({"ok": True})
                elif action == "ignored" and event_id:
                    _state.feedback_engine.record_ignored(event_id)
                    self._json_response({"ok": True})
                elif action == "executed" and event_id:
                    _state.feedback_engine.record_executed(event_id)
                    self._json_response({"ok": True})
                else:
                    self._json_response({"ok": False, "error": "invalid action"}, 400)
            else:
                self._json_response({"ok": False, "error": "not available"})

        elif path == "/api/policy":
            if _state.policy_engine:
                confidence = payload.get("confidence", 0.5)
                content_type = payload.get("content_type", "suggestion")
                decision = _state.policy_engine.decide(
                    confidence=confidence,
                    content_type=content_type,
                    user_activity=payload.get("user_activity", "active"),
                    is_typing=payload.get("is_typing", False),
                    is_streaming=payload.get("is_streaming", False),
                    flow_state=payload.get("flow_state", "active"),
                )
                self._json_response({"ok": True, "data": decision.to_dict()})
            else:
                self._json_response({"ok": False, "error": "not available"})

        elif path == "/api/suggestion_v2/dismiss":
            label = payload.get("label", "")
            if _state.suggestion_v2:
                _state.suggestion_v2.dismiss(label)
            self._json_response({"ok": True})

        # Phase R POST endpoints
        elif path == "/api/validation/record":
            if _state.validation_engine:
                action = payload.get("action", "")
                label = payload.get("label", "")
                event_id = payload.get("event_id", "")
                if action == "suggestion_shown":
                    eid = _state.validation_engine.record_suggestion_shown(label)
                    self._json_response({"ok": True, "data": {"event_id": eid}})
                elif action == "suggestion_clicked":
                    _state.validation_engine.record_suggestion_clicked(event_id)
                    self._json_response({"ok": True})
                elif action == "suggestion_ignored":
                    _state.validation_engine.record_suggestion_ignored(event_id)
                    self._json_response({"ok": True})
                elif action == "nudge_shown":
                    eid = _state.validation_engine.record_nudge_shown(label)
                    self._json_response({"ok": True, "data": {"event_id": eid}})
                elif action == "nudge_useful":
                    _state.validation_engine.record_nudge_useful(event_id)
                    self._json_response({"ok": True})
                elif action == "activation_useful":
                    _state.validation_engine.record_activation_useful(event_id)
                    self._json_response({"ok": True})
                elif action == "trust_break":
                    _state.validation_engine.record_trust_break(label)
                    self._json_response({"ok": True})
                elif action == "wow":
                    _state.validation_engine.record_wow_moment()
                    self._json_response({"ok": True})
                else:
                    self._json_response({"ok": False, "error": "invalid action"}, 400)
            else:
                self._json_response({"ok": False, "error": "not available"})

        elif path == "/api/refinement/run":
            if _state.refinement_engine and _state.validation_engine:
                metrics = _state.validation_engine.get_metrics_dict()
                fb_stats = _state.feedback_engine.get_stats() if _state.feedback_engine else None
                actions = _state.refinement_engine.refine(metrics, fb_stats)
                self._json_response({"ok": True, "data": {
                    "actions": [a.to_dict() for a in actions],
                    "state": _state.refinement_engine.get_state(),
                }})
            else:
                self._json_response({"ok": False, "error": "not available"})

        elif path == "/api/debug/context":
            # Inject mock context for testing (overrides cache)
            _state._context_cache = payload
            _state._context_ts = time.time() + 3600  # Valid for 1 hour
            self._json_response({"ok": True, "message": "Mock context injected"})

        # Phase K POST endpoints
        elif path == "/api/snapshot/create":
            if _state.time_travel_engine:
                scope = payload.get("scope", {})
                label = payload.get("label", "")
                result = _state.time_travel_engine.create_snapshot(scope, label)
                self._json_response({"ok": result.get("ok", False), "data": result})
            else:
                self._json_response({"ok": False, "error": "not available"})

        elif path == "/api/snapshot/diff":
            if _state.time_travel_engine:
                snap_id = payload.get("snapshot_id", "")
                result = _state.time_travel_engine.diff_snapshot(snap_id)
                self._json_response({"ok": result.get("ok", False), "data": result})
            else:
                self._json_response({"ok": False, "error": "not available"})

        elif path == "/api/snapshot/restore":
            if _state.time_travel_engine:
                snap_id = payload.get("snapshot_id", "")
                targets = payload.get("targets", None)
                result = _state.time_travel_engine.restore_snapshot(snap_id, targets)
                self._json_response({"ok": result.get("ok", False), "data": result})
            else:
                self._json_response({"ok": False, "error": "not available"})

        elif path == "/api/resource/policy":
            if _state.resource_policy_engine and _state.policy_tracker:
                ctx = _state.get_context()
                suggestion = _state.resource_policy_engine.suggest_policy(ctx)
                if suggestion:
                    import uuid as _uuid
                    policy_id = str(_uuid.uuid4())[:8]
                    duration = payload.get("duration_minutes", 30)
                    record = _state.policy_tracker.activate_policy(policy_id, suggestion, duration)
                    # Apply actions
                    for action in suggestion.get("actions", []):
                        if action.get("kind") == "renice":
                            _state.cgroup_controller.apply_renice(
                                action["pid"], action["process"], action.get("value", 10))
                        elif action.get("kind") == "ionice":
                            _state.cgroup_controller.apply_ionice(
                                action["pid"], action["process"])
                    self._json_response({"ok": True, "data": record})
                else:
                    self._json_response({"ok": True, "data": None, "message": "No policy needed"})
            else:
                self._json_response({"ok": False, "error": "not available"})

        elif path == "/api/resource/reset":
            if _state.policy_tracker and _state.cgroup_controller:
                policies = _state.policy_tracker.list_active()
                for p in policies:
                    _state.policy_tracker.deactivate_policy(
                        p["policy_id"], _state.cgroup_controller)
                self._json_response({"ok": True, "data": {"reset_count": len(policies)}})
            else:
                self._json_response({"ok": False, "error": "not available"})

        elif path == "/api/deep_context/settings":
            if _state.deep_context_engine:
                _state.deep_context_engine.update_settings(payload)
                self._json_response({"ok": True})
            else:
                self._json_response({"ok": False, "error": "not available"})

        # ═══════════════════════════════════════════════════════
        # Phase JΩ — Live Companion POST Endpoints
        # ═══════════════════════════════════════════════════════

        elif path == "/api/companion/chat":
            if HAS_PHASE_J and hasattr(_state, 'companion'):
                text = (payload.get("input") or payload.get("text") or "").strip()
                if not text:
                    self._json_response({"ok": False, "error": "empty input"}, 400)
                    return
                ctx = dict(_state.get_context())
                try:
                    cp_resp = daemon_call("context_pack", {"max_terminal": 10, "max_summaries": 5})
                    if cp_resp and cp_resp.get("ok"):
                        ctx["db_context_pack"] = cp_resp.get("data", {}).get("text", "")
                except Exception:
                    pass
                result = _state.companion.process_input(text, ctx)
                self._json_response({"ok": True, "data": result})
            else:
                self._json_response({"ok": False, "error": "companion not available"})

        elif path == "/api/companion/chat_stream":
            if HAS_PHASE_J and hasattr(_state, 'companion'):
                text = (payload.get("input") or payload.get("text") or "").strip()
                if not text:
                    self._json_response({"ok": False, "error": "empty input"}, 400)
                    return
                ctx = dict(_state.get_context())
                try:
                    cp_resp = daemon_call("context_pack", {"max_terminal": 10, "max_summaries": 5})
                    if cp_resp and cp_resp.get("ok"):
                        ctx["db_context_pack"] = cp_resp.get("data", {}).get("text", "")
                except Exception:
                    pass
                self._sse_headers()
                try:
                    for chunk in _state.companion.stream_input(text, ctx):
                        event = f"data: {json.dumps({'text': chunk})}\n\n"
                        self.wfile.write(event.encode("utf-8"))
                        self.wfile.flush()
                    self.wfile.write(b"data: [DONE]\n\n")
                    self.wfile.flush()
                except Exception as e:
                    self.wfile.write(f"data: {json.dumps({'error': str(e)})}\n\n".encode())
                    self.wfile.flush()
            else:
                self._json_response({"ok": False, "error": "companion not available"})

        elif path == "/api/companion/interrupt":
            if HAS_PHASE_J and hasattr(_state, 'companion'):
                data = _state.companion.voice.interrupt()
                self._json_response({"ok": True, "data": data})
            else:
                self._json_response({"ok": True})

        elif path == "/api/companion/speak":
            if HAS_PHASE_J and hasattr(_state, 'companion'):
                text = payload.get("text", "")
                ctx = _state.get_context()
                result = _state.companion.voice.speak_response(text, ctx)
                self._json_response({"ok": True, "data": result})
            else:
                self._json_response({"ok": False, "error": "voice not available"})

        elif path == "/api/companion/privacy":
            if HAS_PHASE_J and hasattr(_state, 'companion'):
                data = _state.companion.update_privacy_settings(payload)
                self._json_response({"ok": True, "data": data})
            else:
                self._json_response({"ok": False, "error": "not available"})

        elif path == "/api/companion/history":
            if HAS_PHASE_J and hasattr(_state, 'companion'):
                conversations = _state.companion.list_conversations()
                current_id = _state.companion._conversation_id
                self._json_response({"ok": True, "data": {
                    "conversations": conversations,
                    "current_id": current_id,
                }})
            else:
                self._json_response({"ok": False, "error": "not available"})

        elif path == "/api/companion/history/load":
            if HAS_PHASE_J and hasattr(_state, 'companion'):
                conv_id = payload.get("id", "")
                ok = _state.companion.load_conversation(conv_id)
                self._json_response({"ok": ok, "data": {
                    "messages": [m.to_dict() for m in _state.companion._conversation],
                    "title": _state.companion._conversation_title,
                    "id": _state.companion._conversation_id,
                }})
            else:
                self._json_response({"ok": False, "error": "not available"})

        elif path == "/api/companion/history/new":
            if HAS_PHASE_J and hasattr(_state, 'companion'):
                title = payload.get("title", "")
                conv_id = _state.companion.new_conversation(title)
                self._json_response({"ok": True, "data": {"id": conv_id}})
            else:
                self._json_response({"ok": False, "error": "not available"})

        else:
            self._json_response({"ok": False, "error": "not found"}, 404)

    def _handle_chat_stream(self, payload: Dict):
        """Handle streaming chat via SSE to Ollama."""
        user_input = (payload.get("input") or payload.get("text") or "").strip()
        model = payload.get("model") or DEFAULT_MODEL

        if not user_input:
            self._json_response({"ok": False, "error": "empty input"}, 400)
            return

        # Notify presence engine
        if _state.presence_engine:
            _state.presence_engine.on_llm_processing()

        # Build enriched prompt
        ctx = _state.get_context()
        memory = {}
        
        # Inject recent activity and summaries into context for grounding
        try:
            lq = user_input.lower()
            needs_logs = any(kw in lq for kw in ["log", "summary", "activit", "change", "file"])
            
            # Fetch events
            ev_resp = daemon_call("events_tail", {"n": 50 if needs_logs else 15})
            if ev_resp.get("ok"):
                ev_data = ev_resp.get("data", [])
                if isinstance(ev_data, dict) and "rows" in ev_data:
                    ev_data = ev_data["rows"]
                ctx["events"] = ev_data
                
            # Fetch summary
            if needs_logs:
                sum_resp = daemon_call("summarize_recent", {"limit": 20})
                if sum_resp.get("ok") and sum_resp.get("data", {}).get("summary"):
                    memory["last_session_summary"] = sum_resp["data"]["summary"]
        except Exception:
            pass
            
        # Retrieve Memory
        try:
            mem_resp = daemon_call("memory_facts_list", {"limit": 5})
            if mem_resp.get("ok"):
                memory["relevant_facts"] = mem_resp.get("data", [])
        except Exception:
            pass

        system_prompt = ANION_SYSTEM_PROMPT if HAS_ASSISTANT else "You are Anion, a helpful AI assistant."

        if HAS_ASSISTANT:
            try:
                parts = build_enriched_prompt(user_input, context=ctx, memory=memory, mode="chat")
                system_prompt = parts.get("system_prompt", system_prompt)
                prompt = parts.get("user_prompt", user_input)
            except Exception:
                prompt = user_input
        else:
            prompt = user_input

        # Stream from Ollama
        self._sse_headers()

        body = json.dumps({
            "model": model,
            "prompt": prompt,
            "system": system_prompt,
            "stream": True,
            "options": {"temperature": 0.4, "num_predict": 1024},
        }).encode("utf-8")

        accumulated = ""

        try:
            req = urllib.request.Request(
                f"{OLLAMA_BASE_URL}/api/generate",
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )

            # Send stream_start
            self._sse_event("stream_start", {"model": model})

            with urllib.request.urlopen(req, timeout=300) as resp:
                for raw_line in resp:
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line:
                        continue
                    try:
                        chunk = json.loads(line)
                    except json.JSONDecodeError:
                        continue

                    token = chunk.get("response", "")
                    if token:
                        accumulated += token
                        self._sse_event("stream_token", {
                            "token": token,
                            "accumulated": accumulated,
                        })

                    if chunk.get("done", False):
                        break

            # Stream end
            self._sse_event("stream_end", {
                "accumulated": accumulated,
                "done": True,
            })

            # Log to daemon
            try:
                daemon_call("log_event", {
                    "source": "ai",
                    "event": "chat_stream",
                    "meta": {
                        "model": model,
                        "input_length": len(user_input),
                        "output_length": len(accumulated),
                        "client": "tauri",
                    }
                })
            except Exception:
                pass

        except Exception as e:
            self._sse_event("stream_error", {
                "error": f"{type(e).__name__}: {e}",
                "accumulated": accumulated,
            })

        finally:
            if _state.presence_engine:
                _state.presence_engine.on_execution_completed()

    def _handle_chat(self, payload: Dict):
        """Handle non-streaming chat (single response)."""
        user_input = (payload.get("input") or payload.get("text") or "").strip()
        model = payload.get("model") or DEFAULT_MODEL

        if not user_input:
            self._json_response({"ok": False, "error": "empty input"}, 400)
            return

        ctx = _state.get_context()
        memory = {}
        
        # Inject recent activity and summaries into context for grounding
        try:
            lq = user_input.lower()
            needs_logs = any(kw in lq for kw in ["log", "summary", "activit", "change", "file"])
            
            # Fetch events
            ev_resp = daemon_call("events_tail", {"n": 50 if needs_logs else 15})
            if ev_resp.get("ok"):
                ev_data = ev_resp.get("data", [])
                if isinstance(ev_data, dict) and "rows" in ev_data:
                    ev_data = ev_data["rows"]
                ctx["events"] = ev_data
                
            # Fetch summary
            if needs_logs:
                sum_resp = daemon_call("summarize_recent", {"limit": 20})
                if sum_resp.get("ok") and sum_resp.get("data", {}).get("summary"):
                    memory["last_session_summary"] = sum_resp["data"]["summary"]
        except Exception:
            pass
            
        try:
            mem_resp = daemon_call("memory_facts_list", {"limit": 5})
            if mem_resp.get("ok"):
                memory["relevant_facts"] = mem_resp.get("data", [])
        except Exception:
            pass

        system_prompt = ANION_SYSTEM_PROMPT if HAS_ASSISTANT else "You are Anion, a helpful AI assistant."

        if HAS_ASSISTANT:
            try:
                parts = build_enriched_prompt(user_input, context=ctx, memory=memory, mode="chat")
                system_prompt = parts.get("system_prompt", system_prompt)
                prompt = parts.get("user_prompt", user_input)
            except Exception:
                prompt = user_input
        else:
            prompt = user_input

        body = json.dumps({
            "model": model,
            "prompt": prompt,
            "system": system_prompt,
            "stream": False,
            "options": {"temperature": 0.4, "num_predict": 1024},
        }).encode("utf-8")

        try:
            req = urllib.request.Request(
                f"{OLLAMA_BASE_URL}/api/generate",
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=300) as resp:
                result = json.loads(resp.read().decode("utf-8"))
                response_text = result.get("response", "")
                self._json_response({"ok": True, "data": {"response": response_text, "model": model}})
        except Exception as e:
            self._json_response({"ok": False, "error": str(e)}, 500)

    def _sse_event(self, event_type: str, data: Any):
        """Send a single SSE event."""
        try:
            payload = json.dumps({"type": event_type, **data}, ensure_ascii=False)
            self.wfile.write(f"event: {event_type}\ndata: {payload}\n\n".encode("utf-8"))
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass


class ThreadedHTTPServer(HTTPServer):
    """HTTP server that handles each request in a new thread."""
    def process_request(self, request, client_address):
        thread = threading.Thread(target=self.process_request_thread, args=(request, client_address))
        thread.daemon = True
        thread.start()

    def process_request_thread(self, request, client_address):
        try:
            self.finish_request(request, client_address)
        except Exception:
            self.handle_error(request, client_address)
        finally:
            self.shutdown_request(request)


def main():
    port = HTTP_PORT
    print(f"[anion-http-bridge] Starting on http://127.0.0.1:{port}", file=sys.stderr)
    print(f"[anion-http-bridge] Daemon socket: {DEFAULT_SOCK}", file=sys.stderr)

    server = ThreadedHTTPServer(("127.0.0.1", port), BridgeHandler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[anion-http-bridge] Shutting down.", file=sys.stderr)
        server.shutdown()


if __name__ == "__main__":
    main()
