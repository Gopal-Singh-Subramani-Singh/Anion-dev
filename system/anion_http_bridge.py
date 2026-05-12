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

# Import presence engine
try:
    from anion_presence import PresenceEngine, PresenceState
    HAS_PRESENCE = True
except ImportError:
    HAS_PRESENCE = False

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

        elif path == "/api/debug/context":
            # Inject mock context for testing (overrides cache)
            _state._context_cache = payload
            _state._context_ts = time.time() + 3600  # Valid for 1 hour
            self._json_response({"ok": True, "message": "Mock context injected"})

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
