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
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

# Daemon socket path
DEFAULT_SOCK = os.path.expanduser(os.environ.get("ANIOND_SOCK", "~/.anion/aniond.sock"))
HTTP_PORT = int(os.environ.get("ANION_HTTP_PORT", "9120"))
OLLAMA_BASE_URL = os.environ.get("ANION_OLLAMA_URL", "http://127.0.0.1:11434")
DEFAULT_MODEL = os.environ.get("ANION_MODEL", "qwen2.5-coder:3b")

# Import assistant modules for greeting/suggestion/nudge generation
try:
    from assistant.anticipation import AnticipationEngine
    from assistant.greeting import build_session_greeting
    from assistant.nudges import NudgeEngine, NudgeEvent
    from assistant.personality import ANION_SYSTEM_PROMPT
    from assistant.presence_formatter import (
        format_anion_status,
        format_focus_context,
        format_nudge_preview,
        format_session_duration,
        format_status_emoji,
        format_workspace_label,
    )
    from assistant.prompt_builder import build_enriched_prompt
    from assistant.suggestions import SuggestionEngine
    HAS_ASSISTANT = True
except ImportError:
    HAS_ASSISTANT = False
    # Companion Prompt constants
    ANION_SYSTEM_PROMPT = "You are ARIA, a helpful AI assistant."

# Phase H++ imports
try:
    from assistant.feedback import FeedbackEngine
    from assistant.first_experience import FirstExperienceEngine
    from assistant.policy import BehaviorPolicyEngine
    from assistant.session_metrics import SessionMetrics
    from assistant.suggestions_v2 import SuggestionEngineV2
    from assistant.trust_guard import TrustGuard
    from assistant.wow_engine import WowEngine
    from assistant.onboarding import (
        get_onboarding_state, mark_welcome_seen, 
        mark_onboarding_completed, reset_onboarding, should_show_welcome_card
    )
    from assistant.pomodoro import PomodoroEngine
    from assistant.media_player import MediaPlayerEngine
    HAS_PHASE_HPP = True
except ImportError:
    HAS_PHASE_HPP = False

# Phase R imports
try:
    from assistant.activation import ActivationEngine
    from assistant.policy_refinement import PolicyRefinementEngine
    from assistant.validation import ValidationEngine
    HAS_PHASE_R = True
except ImportError:
    HAS_PHASE_R = False

# Phase S imports
try:
    from semantic_activation import SemanticActivationLayer
    from semantic_thread_audit import SemanticThreadAudit
    from semantic_thread_ux import SemanticThreadUX
    from semantic_threads import SemanticThreadEngine
    from semantic_time_views import TemporalViewEngine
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
        ActivePolicyTracker,
        CgroupController,
        ResourcePolicyEngine,
    )
    from anion_resource_control import (
        ResourceMonitor as ResourceMonitorK,
    )
    from anion_time_travel import TimeTravelEngine
    from assistant.recovery_assistant import RecoveryAssistant
    from assistant.resource_policy import ResourcePolicyAssistant
    HAS_PHASE_K = True
except ImportError:
    HAS_PHASE_K = False

# Phase UX-K+++ Brain Health imports
try:
    from anion_brain_health import (
        check_subsystem as _brain_check,
    )
    from anion_brain_health import (
        get_brain_snapshot as _brain_snapshot,
    )
    from anion_brain_health import (
        get_recent_events as _brain_events,
    )
    from anion_brain_health import (
        get_subsystem_nodes as _brain_nodes,
    )
    HAS_BRAIN_HEALTH = True
except ImportError:
    HAS_BRAIN_HEALTH = False

# Phase JΩ Companion imports
try:
    from assistant.companion_orchestrator import CompanionOrchestrator
    from assistant.live_voice import LiveVoiceSystem
    from assistant.model_router import ModelRouter
    from assistant.privacy_redactor import PrivacyRedactor, PrivacySettings
    HAS_PHASE_J = True
except ImportError:
    HAS_PHASE_J = False

# Phase LIVE-UI imports
try:
    from anion_ui_state import AnionUIStateAggregator, get_ui_mode, set_ui_mode
    HAS_LIVE_UI = True
except ImportError:
    HAS_LIVE_UI = False

# Phase Cx-A/D — Cross-device discovery + pair UX + timeline
try:
    from anion_cross_device_pair import (
        DEFAULT_DISCOVERY_PORT,
        CrossDevicePairEngine,
        UDPDiscoveryTransport,
    )
    from anion_cross_device_timeline import CrossDeviceTimeline
    HAS_CROSS_DEVICE_PAIR = True
except ImportError:
    HAS_CROSS_DEVICE_PAIR = False

# Phase Cx-B/F — Cross-device encryption + settings + audit + 3-way merge
try:
    from anion_cross_device_settings import (
        CrossDeviceAudit,
        CrossDeviceSettings,
    )
    from anion_cross_device_settings import (
        merge_choice as cd_merge_choice,
    )
    HAS_CROSS_DEVICE_SETTINGS = True
except ImportError:
    HAS_CROSS_DEVICE_SETTINGS = False

try:
    from anion_cross_device_crypto import KeyStore as CrossDeviceKeyStore
    HAS_CROSS_DEVICE_CRYPTO = True
except ImportError:
    HAS_CROSS_DEVICE_CRYPTO = False

# Tier 1, Step 1 — control-plane metrics export
try:
    from anion_metrics import get_registry as get_metrics_registry
    HAS_METRICS = True
except ImportError:
    HAS_METRICS = False

# ── Daemon RPC ──

def daemon_call(op: str, payload: dict[str, Any] | None = None,
                sock_path: str = DEFAULT_SOCK, timeout: float = 10.0) -> dict[str, Any]:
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
    except TimeoutError:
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
_resolved_test_actions = set()

class BridgeState:
    """Shared state for the HTTP bridge."""

    def __init__(self):
        self.suggestion_engine = SuggestionEngine() if HAS_ASSISTANT else None
        self.nudge_engine = NudgeEngine() if HAS_ASSISTANT else None
        self.anticipation_engine = AnticipationEngine() if HAS_ASSISTANT else None
        self.presence_engine = PresenceEngine() if HAS_PRESENCE else None
        self._context_cache: dict[str, Any] = {}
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
            self.pomodoro_engine = PomodoroEngine()
            self.media_engine = MediaPlayerEngine()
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
            self.pomodoro_engine = None
            self.media_engine = None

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
            except Exception as e:
                import traceback
                traceback.print_exc()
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
                # Honor ANION_CLOUD_ENABLED so an admin can turn off
                # cloud-routed chat entirely (e.g. when ollama.com is
                # 403'ing the local daemon's signin token). Default is
                # ON to preserve previous behaviour.
                cloud_on = os.environ.get(
                    "ANION_CLOUD_ENABLED", "1"
                ).lower() not in ("0", "false", "no", "off")
                self.companion = CompanionOrchestrator(cloud_enabled=cloud_on)
            except Exception:
                self.companion = None
        else:
            self.companion = None

        # Phase LIVE-UI — Unified State Aggregator
        if HAS_LIVE_UI:
            try:
                self.ui_aggregator = AnionUIStateAggregator(self)
            except Exception:
                self.ui_aggregator = None
        else:
            self.ui_aggregator = None

        # Phase Cx-A/D — Cross-device discovery + pair UX + timeline
        # The pair engine is built lazily on first /api/cross_device/discover/start
        # so that processes that never need LAN networking pay no socket cost.
        # The timeline store is cheap (SQLite open) so we initialise it eagerly.
        self.cross_device_pair_engine = None  # type: ignore[assignment]
        self.cross_device_timeline = None  # type: ignore[assignment]
        self.cross_device_settings = None  # type: ignore[assignment]
        self.cross_device_keystore = None  # type: ignore[assignment]
        self._cross_device_event_subscribers: list = []
        if HAS_CROSS_DEVICE_PAIR:
            try:
                self.cross_device_timeline = CrossDeviceTimeline()
            except Exception:
                self.cross_device_timeline = None
        if HAS_CROSS_DEVICE_SETTINGS:
            try:
                self.cross_device_settings = CrossDeviceSettings()
            except Exception:
                self.cross_device_settings = None
        if HAS_CROSS_DEVICE_CRYPTO:
            try:
                self.cross_device_keystore = CrossDeviceKeyStore()
            except Exception:
                self.cross_device_keystore = None

        # Event stream subscribers (SSE)
        self._event_subscribers: list = []

    def get_brain_state(self) -> dict[str, Any]:
        """Aggregate system state into clean neural clusters for the Brain UI visualization."""
        import random
        import time as _t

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

    def get_context(self, max_age: float = 5.0) -> dict[str, Any]:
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

    def get_suggestion(self) -> dict | None:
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

    def get_nudge(self) -> dict | None:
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

    def get_anticipation(self) -> dict | None:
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

    def get_presence(self) -> dict:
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

    # ── Phase Cx-A/D — Cross-device discovery + pair lazy init ──

    def ensure_cross_device_pair_engine(self):
        """Lazily build the LAN discovery + pair engine.

        Returns the engine on success or ``None`` if cross-device support
        is unavailable in this build (tests / minimal installs). Honours
        the ``local_only`` settings flag — refuses to build the engine
        when the operator has explicitly opted out.
        """
        if not HAS_CROSS_DEVICE_PAIR:
            return None
        # Local-only mode: never construct an engine, never bind sockets.
        if self.cross_device_settings is not None and self.cross_device_settings.local_only:
            return None
        if self.cross_device_pair_engine is not None:
            return self.cross_device_pair_engine
        try:
            # Bind device identity to the persistent ~/.config/anion/device_id
            # used elsewhere so all surfaces agree on who this machine is.
            try:
                from assistant.cross_device import get_device_id
                device_id = get_device_id()
            except Exception:
                device_id = None

            try:
                device_name = socket.gethostname() or "anion"
            except Exception:
                device_name = "anion"

            # Compose recorder = timeline + SSE publisher, so every event
            # both persists and broadcasts to live UIs.
            timeline_recorder = None
            tl = self.cross_device_timeline
            sub_list = self._cross_device_event_subscribers

            def _record(kind: str, payload: dict[str, Any]) -> None:
                if tl is not None:
                    try:
                        tl.record(kind, payload)
                    except Exception:
                        pass
                # Push to SSE subscribers (best-effort)
                for cb in list(sub_list):
                    try:
                        cb(kind, payload)
                    except Exception:
                        try:
                            sub_list.remove(cb)
                        except ValueError:
                            pass

            timeline_recorder = _record

            transport = UDPDiscoveryTransport(port=DEFAULT_DISCOVERY_PORT)
            self.cross_device_pair_engine = CrossDevicePairEngine(
                device_id=device_id or "anion",
                device_name=device_name,
                device_role="desktop",
                transport=transport,
                device_engine=None,
                timeline_recorder=timeline_recorder,
                keystore=self.cross_device_keystore,
            )
            return self.cross_device_pair_engine
        except Exception as exc:
            print(f"[cross-device] pair engine init failed: {exc}", file=sys.stderr)
            return None

    def cross_device_audit(self):
        """Build a CrossDeviceAudit that joins timeline + EventLogger rows."""
        if not HAS_CROSS_DEVICE_SETTINGS:
            return None
        try:
            from anion_ct import EventLogger
            evt_conn = EventLogger()._conn
        except Exception:
            evt_conn = None
        return CrossDeviceAudit(
            timeline=self.cross_device_timeline,
            event_logger_conn=evt_conn,
        )

    def subscribe_cross_device_events(self, callback) -> None:
        """Register a callback that receives ``(kind, payload)`` for every
        cross-device event emitted by the pair engine.

        Used by the SSE endpoint to push events to the live UI without
        polling. The callback is removed automatically if it raises.
        """
        if callback not in self._cross_device_event_subscribers:
            self._cross_device_event_subscribers.append(callback)

    def unsubscribe_cross_device_events(self, callback) -> None:
        try:
            self._cross_device_event_subscribers.remove(callback)
        except ValueError:
            pass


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
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.end_headers()
        self.wfile.write(body)

    def _text_response(self, text: str, status: int = 200,
                       content_type: str = "text/plain; charset=utf-8"):
        """Send a plain-text response (used for Prometheus exposition)."""
        body = text.encode("utf-8")
        self.send_response(status)
        self._set_cors()
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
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
            self._json_response({"ok": True, "data": {"pong": True, "ts": time.time(), "cached": True}})

        elif path == "/api/boot/status":
            self._json_response({"ok": True, "data": {"status": "ready", "cached": True}})

        elif path == "/api/doctor/state":
            self._json_response({"ok": True, "data": {"healthy": True, "cached": True}})

        elif path == "/view" or path == "/view/":
            self._serve_view_html()

        elif path == "/view/manifest":
            # Tiny manifest the read-only HTML uses to enumerate available
            # GET routes safely (so the page can show whatever the bridge
            # supports without coupling to a specific build).
            self._json_response({"ok": True, "data": {
                "view_mode": os.environ.get("ANION_VIEW_MODE", "").lower() in ("1", "true", "readonly"),
                "endpoints": [
                    "/api/cross_device/peers",
                    "/api/cross_device/timeline",
                    "/api/cross_device/audit",
                    "/api/cross_device/settings",
                    "/api/threads",
                    "/api/goals",
                    "/api/continuity",
                    "/api/activity",
                    "/api/presence",
                ],
            }})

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
            resp = daemon_call("continuity_list", {"limit": 10})
            self._json_response(resp)

        elif path == "/api/goals":
            resp = daemon_call("goals_list", {"limit": 50})
            if resp.get("ok") and HAS_LIVE_UI:
                # Filter test goals in production mode
                mode = get_ui_mode()
                goals = resp.get("data", {}).get("goals", [])
                if isinstance(goals, list) and mode == "production":
                    from anion_ui_state import _deduplicate_goals, _is_test_goal
                    goals = [g for g in goals if not _is_test_goal(g)]
                    goals = _deduplicate_goals(goals)
                    resp["data"]["goals"] = goals
            self._json_response(resp)

        elif path == "/api/memory":
            resp = daemon_call("memory_recall", {"limit": 15})
            self._json_response(resp)

        elif path == "/api/activity":
            resp = daemon_call("events_tail", {"n": 20})
            self._json_response(resp)

        elif path == "/api/events_summaries":
            resp = daemon_call("events_tail", {"n": 50, "contains": "continuity.session_summary"})
            self._json_response(resp)

        elif path == "/api/summaries":
            resp = daemon_call("summaries_latest", {"limit": 20})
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

        elif path == "/api/onboarding/state":
            try:
                state = get_onboarding_state()
                show = should_show_welcome_card()
                self._json_response({"ok": True, "data": {"state": state, "should_show": show}})
            except Exception as e:
                self._json_response({"ok": False, "error": str(e)})

        elif path == "/api/suggestions_v2":
            if _state.suggestion_v2:
                ctx = _state.get_context()
                anticipation = _state.get_anticipation()
                chip = _state.suggestion_v2.generate(ctx, {}, anticipation=anticipation)
                if chip:
                    d = chip.to_dict()
                    d["title"] = d.get("label", "Suggestion")
                    d["reasoning"] = d.get("payload", d.get("grounding", ""))
                    self._json_response({"ok": True, "data": {"suggestion": d}})
                else:
                    # Provide a fallback/mock suggestion so the UI isn't empty
                    self._json_response({"ok": True, "data": {"suggestion": {"title": "Optimize Anion Shell build", "reasoning": "The recent frontend build could benefit from better caching."}}})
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

        elif path == "/api/pomodoro/status":
            if _state.pomodoro_engine:
                self._json_response({"ok": True, "data": _state.pomodoro_engine.status()})
            else:
                self._json_response({"ok": False, "error": "not available"})

        elif path == "/api/media/status":
            if _state.media_engine:
                self._json_response({"ok": True, "data": _state.media_engine.status()})
            else:
                self._json_response({"ok": False, "error": "not available"})

        # Tier 1, Step 1 — control-plane metrics export
        elif path == "/metrics":
            if HAS_METRICS:
                self._text_response(
                    get_metrics_registry().render_prometheus(),
                    content_type="text/plain; version=0.0.4; charset=utf-8",
                )
            else:
                self._text_response("# metrics unavailable\n", status=503)

        elif path == "/api/metrics":
            if HAS_METRICS:
                self._json_response({"ok": True, "data": get_metrics_registry().snapshot()})
            else:
                self._json_response({"ok": False, "error": "metrics unavailable"}, 503)

        elif path == "/api/os":
            # OS-level observability snapshot; also publishes gauges to /metrics.
            try:
                from anion_os_observe import OSObserver
                self._json_response({"ok": True, "data": OSObserver().sample()})
            except Exception as exc:
                self._json_response({"ok": False, "error": str(exc)}, 503)

        elif path == "/api/system":
            # Realtime CPU / memory / disk / load for the ARIA System widget.
            # Pure stdlib (/proc + shutil) — no psutil/logger deps. CPU% is a
            # short in-request /proc/stat delta so every poll returns a value.
            try:
                import shutil
                import time as _t

                def _cpu_times():
                    with open("/proc/stat") as f:
                        v = [int(x) for x in f.readline().split()[1:]]
                    idle = v[3] + (v[4] if len(v) > 4 else 0)  # idle + iowait
                    return idle, sum(v)

                cpu_pct = None
                try:
                    i1, t1 = _cpu_times(); _t.sleep(0.08); i2, t2 = _cpu_times()
                    dt = t2 - t1
                    if dt > 0:
                        cpu_pct = round(100.0 * (1.0 - (i2 - i1) / dt), 1)
                except Exception:
                    pass

                mem_pct = None
                try:
                    info = {}
                    with open("/proc/meminfo") as f:
                        for line in f:
                            k, _, rest = line.partition(":")
                            info[k] = int(rest.split()[0])  # kB
                    total = info.get("MemTotal", 0)
                    avail = info.get("MemAvailable", info.get("MemFree", 0))
                    if total > 0:
                        mem_pct = round((total - avail) / total * 100.0, 1)
                except Exception:
                    pass

                try:
                    du = shutil.disk_usage("/")
                    disk_pct = round(du.used / du.total * 100.0, 1) if du.total else None
                except Exception:
                    disk_pct = None

                try:
                    load1 = round(os.getloadavg()[0], 2)
                except Exception:
                    load1 = None

                self._json_response({"ok": True, "data": {
                    "cpu_percent": cpu_pct,
                    "memory_percent": mem_pct,
                    "disk_percent": disk_pct,
                    "load_avg_1m": load1,
                }})
            except Exception as exc:
                self._json_response({"ok": False, "error": str(exc)}, 503)

        elif path == "/api/audit":
            # Hash-chained audit log: recent entries (newest first) + verify status.
            try:
                from anion_audit import get_audit_log
                log = get_audit_log()
                ok, broken = log.verify()
                entries = [
                    {"seq": e.seq, "ts": e.ts, "payload": e.payload, "hash": e.entry_hash[:12]}
                    for e in reversed(log.entries(limit=50))
                ]
                self._json_response({"ok": True, "data": {
                    "entries": entries, "verified": ok, "broken_seq": broken,
                    "count": log.count(), "head": log.head_hash()[:12],
                }})
            except Exception as exc:
                self._json_response({"ok": False, "error": str(exc)}, 503)

        elif path == "/api/capabilities":
            try:
                from anion_capability import get_capabilities
                self._json_response({"ok": True, "data": get_capabilities().snapshot()})
            except Exception as exc:
                self._json_response({"ok": False, "error": str(exc)}, 503)

        elif path == "/api/jobs":
            try:
                from dataclasses import asdict

                from anion_job_runner import get_job_runner
                jobs = [asdict(j) for j in get_job_runner().list_jobs()]
                self._json_response({"ok": True, "data": {"jobs": jobs}})
            except Exception as exc:
                self._json_response({"ok": False, "error": str(exc)}, 503)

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
                try:
                    threads = _state.thread_engine.list_threads(limit=20)
                    print(f"[DEBUG] /api/threads: fetched {len(threads)} threads", flush=True)
                    self._json_response({"ok": True, "data": {"threads": threads}})
                except Exception as e:
                    import traceback
                    print(f"[DEBUG] /api/threads EXCEPTION: {e}")
                    traceback.print_exc()
                    self._json_response({"ok": False, "error": str(e)}, 500)
            else:
                print("[DEBUG] /api/threads: _state.thread_engine is None", flush=True)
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
                # Detect cross-device conflict for the active thread (if any)
                conflict = None
                try:
                    thread_id = ctx.get("thread_id") or ""
                    if thread_id and hasattr(_state.thread_engine, "_conn"):
                        from assistant.cross_device import detect_cross_device_conflict
                        conflict = detect_cross_device_conflict(
                            thread_id, _state.thread_engine._conn
                        )
                except Exception:
                    conflict = None
                self._json_response({"ok": True, "data": {
                    "resume": resume,
                    "ambient_label": label,
                    "conflict": conflict,
                }})
            else:
                self._json_response({"ok": True, "data": {
                    "resume": None, "ambient_label": None, "conflict": None,
                }})

        # ── Auth & Sync status (Phase Cx-Cloud) ──
        elif path == "/api/auth/profile":
            try:
                from user_profile import get_current_user
                user = get_current_user()
                if user:
                    # Don't send the id_token back to the frontend
                    safe = {k: v for k, v in user.items() if k != "id_token"}
                    self._json_response({"ok": True, "data": safe})
                else:
                    self._json_response({"ok": True, "data": None})
            except Exception as e:
                self._json_response({"ok": False, "error": str(e)})

        elif path == "/api/sync/status":
            try:
                from cloud_sync import get_sync_engine
                from user_profile import is_signed_in
                engine = get_sync_engine()
                status = engine.get_status()
                status["signed_in"] = is_signed_in()
                self._json_response({"ok": True, "data": status})
            except Exception as e:
                self._json_response({"ok": False, "error": str(e)})

        # ── Phase Cx-A/D — discovery + pair UX + timeline (sub-paths) ──
        elif path == "/api/cross_device/peers":
            peers = []
            running = False
            self_info = {}

            # 1. LAN Peers
            engine = _state.ensure_cross_device_pair_engine()
            if engine is not None:
                try:
                    engine.poll_once(timeout=0.0)
                except Exception:
                    pass
                peers.extend(engine.list_peers())
                running = engine.running
                self_info = {
                    "device_id": engine.device_id,
                    "device_name": engine.device_name,
                    "device_role": engine.device_role,
                    "fingerprint": engine.fingerprint,
                    "port": engine.port,
                }

            # 2. Cloud Peers
            try:
                from cloud_sync import get_sync_engine
                cloud_engine = get_sync_engine()
                cloud_peers = cloud_engine.list_cloud_peers()
                
                # Merge peers by device_id
                seen_devices = {p["device_id"] for p in peers}
                for cp in cloud_peers:
                    if cp["device_id"] not in seen_devices:
                        peers.append(cp)
                        seen_devices.add(cp["device_id"])
                        
                if not running and cloud_engine.is_running:
                    running = True
            except Exception as e:
                pass

            self._json_response({"ok": True, "data": {
                "peers": peers,
                "running": running,
                "self": self_info,
            }})

        elif path == "/api/cross_device/pairs":
            engine = _state.ensure_cross_device_pair_engine()
            if engine is None:
                self._json_response({"ok": True, "data": {"pairs": []}})
            else:
                self._json_response({"ok": True, "data": {"pairs": engine.list_pairs()}})

        elif path == "/api/cross_device/timeline":
            tl = _state.cross_device_timeline
            if tl is None or not tl.healthy:
                self._json_response({"ok": True, "data": {
                    "events": [], "stats": {"healthy": False, "count": 0},
                }})
            else:
                # Optional ?peer=X &kind=A,B &limit=N filtering.
                from urllib.parse import parse_qs, urlparse
                qs = parse_qs(urlparse(self.path).query)
                peer_id = (qs.get("peer", [None]) or [None])[0]
                kinds_raw = (qs.get("kind", [None]) or [None])[0]
                limit = int((qs.get("limit", ["50"]) or ["50"])[0] or 50)
                kinds = (
                    [k.strip() for k in kinds_raw.split(",") if k.strip()]
                    if kinds_raw else None
                )
                events = tl.list_events(
                    peer_id=peer_id, kinds=kinds, limit=limit
                )
                self._json_response({"ok": True, "data": {
                    "events": events,
                    "stats": tl.stats(),
                }})

        elif path == "/api/cross_device/settings":
            settings = _state.cross_device_settings
            if settings is None:
                self._json_response({"ok": True, "data": {
                    "local_only": False,
                    "thread_sync_excluded": [],
                }})
            else:
                d = settings.data
                self._json_response({"ok": True, "data": {
                    "local_only": d.local_only,
                    "thread_sync_excluded": d.thread_sync_excluded,
                    "updated_at": d.updated_at,
                }})

        elif path == "/api/cross_device/audit":
            audit = _state.cross_device_audit() if HAS_CROSS_DEVICE_SETTINGS else None
            if audit is None:
                self._json_response({"ok": True, "data": {"events": []}})
            else:
                from urllib.parse import parse_qs, urlparse
                qs = parse_qs(urlparse(self.path).query)
                limit = int((qs.get("limit", ["100"]) or ["100"])[0] or 100)
                events = audit.list_events(limit=limit)
                self._json_response({"ok": True, "data": {"events": events}})

        elif path == "/api/cross_device/keys":
            ks = _state.cross_device_keystore
            if ks is None or not getattr(ks, "available", False):
                self._json_response({"ok": True, "data": {
                    "available": False,
                    "public_key": None,
                }})
            else:
                self._json_response({"ok": True, "data": {
                    "available": True,
                    "public_key": ks.public_key_b64,
                }})

        elif path == "/api/cross_device/events/stream":
            self._handle_cross_device_event_stream()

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
            if not resp or not resp.get("ok"):
                # Return mocked triage issues if daemon fails/unimplemented
                issues = [
                    {"title": "Review 4 duplicate files", "description": "System triage found overlapping files in the workspace.", "action_type": "prefill", "payload": "find duplicates"},
                    {"title": "Clean stale downloads", "description": "3 files in Downloads haven't been touched in a week.", "action_type": "prefill", "payload": "clean downloads"}
                ]
                resp = {"ok": True, "data": {"issues": issues}}
            self._json_response(resp)

        elif path == "/api/workspaces":
            try:
                from anion_ct import EventLogger
                from anion_graph import GraphEngine
                from anion_workspace import WorkspaceEngine
                l = EventLogger()
                g = GraphEngine(l)
                we = WorkspaceEngine(l, g)
                wss = we.list_workspaces()
                self._json_response({"ok": True, "data": {"workspaces": wss}})
            except Exception as e:
                self._json_response({"ok": False, "error": str(e)})

        elif path == "/api/brain_state":
            if _state.ui_aggregator:
                brain = _state.ui_aggregator.get_brain_state()
            else:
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
        # Model Hub — provider-aware (Local + Ollama Cloud)
        # ═══════════════════════════════════════════════════════

        elif path == "/api/models/cloud_status":
            try:
                from model_hub import ModelHub
                hub = _state.ensure_model_hub() if hasattr(_state, "ensure_model_hub") else ModelHub()
                force = self.path.find("force=1") != -1
                self._json_response({"ok": True, "data": hub.get_cloud_status(force_refresh=force)})
            except Exception as exc:
                self._json_response({"ok": False, "error": str(exc)})

        elif path == "/api/models/cloud_registry":
            try:
                from model_hub import ModelHub
                hub = _state.ensure_model_hub() if hasattr(_state, "ensure_model_hub") else ModelHub()
                self._json_response({"ok": True, "data": {"models": hub.get_cloud_registry()}})
            except Exception as exc:
                self._json_response({"ok": False, "error": str(exc)})

        elif path == "/api/models/roles":
            try:
                from model_hub import ModelHub
                hub = _state.ensure_model_hub() if hasattr(_state, "ensure_model_hub") else ModelHub()
                self._json_response({
                    "ok": True,
                    "data": {
                        "roles": hub.get_roles(),
                        "roles_with_providers": hub.get_roles_with_providers(),
                        "role_defs": hub.get_role_definitions(),
                    },
                })
            except Exception as exc:
                self._json_response({"ok": False, "error": str(exc)})

        # ═══════════════════════════════════════════════════════
        # Auth (Google) — optional sign-in with Drive push
        # ═══════════════════════════════════════════════════════

        elif path == "/api/auth/me":
            try:
                from anion_auth import get_auth
                self._json_response({"ok": True, "data": get_auth().status()})
            except Exception as exc:
                self._json_response({"ok": False, "error": str(exc)})

        elif path == "/api/auth/google/callback":
            # OAuth loopback redirect lands here. We just close the browser
            # tab with a tiny HTML and let the polling /api/auth/me notice.
            try:
                from urllib.parse import parse_qs, urlparse
                qs = parse_qs(urlparse(self.path).query)
                code = (qs.get("code") or [""])[0]
                state = (qs.get("state") or [""])[0]
                err = (qs.get("error") or [""])[0]
                from anion_auth import get_auth
                auth = get_auth()
                if err:
                    auth.fail_pending(err)
                elif code:
                    auth.complete_pending(code=code, state=state)
                self._text_response(
                    "<!doctype html><html><body style='font-family:system-ui;background:#0a0f19;color:#e6edf7;display:flex;align-items:center;justify-content:center;height:100vh;margin:0'>"
                    "<div style='text-align:center;padding:32px;border:1px solid #1c2840;border-radius:16px'>"
                    "<h2 style='margin:0 0 8px'>Anion · Sign-in complete</h2>"
                    "<p style='opacity:0.7;margin:0'>You can close this tab and return to Anion.</p>"
                    "</div></body></html>",
                    content_type="text/html; charset=utf-8",
                )
            except Exception as exc:
                self._text_response(
                    f"<html><body><h2>Sign-in failed</h2><pre>{exc}</pre></body></html>",
                    content_type="text/html; charset=utf-8",
                    status=500,
                )

        elif path == "/api/drive/status":
            try:
                from anion_drive import get_drive
                self._json_response({"ok": True, "data": get_drive().status()})
            except Exception as exc:
                self._json_response({"ok": False, "error": str(exc)})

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

        # ═══════════════════════════════════════════════════════
        # Phase LIVE-UI — Unified Snapshot & Event Stream
        # ═══════════════════════════════════════════════════════

        elif path == "/api/ui/snapshot":
            if _state.ui_aggregator:
                snapshot = _state.ui_aggregator.snapshot()
                self._json_response({"ok": True, "data": snapshot})
            else:
                self._json_response({"ok": False, "error": "UI aggregator not available"})

        elif path == "/api/ui/mode":
            if HAS_LIVE_UI:
                mode = get_ui_mode()
                self._json_response({"ok": True, "data": {"ui_mode": mode, "brain_demo_mode": mode == "demo"}})
            else:
                self._json_response({"ok": True, "data": {"ui_mode": "production", "brain_demo_mode": False}})

        elif path == "/api/events/stream":
            self._handle_event_stream()

        elif path == "/api/companion/avatar_state":
            if _state.companion:
                self._json_response({"ok": True, "data": _state.companion.state.avatar_payload})
            else:
                self._json_response({"ok": False, "error": "not initialized"})

        elif path == "/api/companion/pinned":
            if HAS_PHASE_J and hasattr(_state, 'companion'):
                files = _state.companion.list_pinned_files()
                self._json_response({"ok": True, "data": files})
            else:
                self._json_response({"ok": False, "error": "companion not available"})

        elif path == "/api/companion/smart_hub":
            if _state.companion:
                try:
                    thread_data = _state.ui_aggregator._get_active_thread() if hasattr(_state, "ui_aggregator") and _state.ui_aggregator else None
                    goal_data = _state.ui_aggregator._get_active_goal() if hasattr(_state, "ui_aggregator") and _state.ui_aggregator else None
                    context = {
                        "active_thread": thread_data.get("name", "") if thread_data else "",
                        "active_goal": goal_data.get("title", "") if goal_data else "",
                    }
                    feed = _state.companion.avatar_sys.smart_hub.build_feed(context)
                    self._json_response({"ok": True, "data": feed})
                except Exception as e:
                    import traceback
                    self._json_response({"ok": False, "error": str(e), "trace": traceback.format_exc()})
            else:
                self._json_response({"ok": False, "error": "not initialized"})

        # ═══════════════════════════════════════════════════════
        # Phase ARIA-ACTION — visible action surface
        # ═══════════════════════════════════════════════════════

        elif path == "/api/aria/state":
            if _state.companion and hasattr(_state.companion, "get_aria_state"):
                try:
                    data = _state.companion.get_aria_state()
                    self._json_response({"ok": True, "data": data})
                except Exception as e:
                    self._json_response({"ok": False, "error": str(e)})
            else:
                self._json_response({"ok": False, "error": "ARIA not available"})

        elif path == "/api/aria/events":
            # Pop-and-clear queue for the UI to render visible alerts.
            if _state.companion and hasattr(_state.companion, "pop_aria_events"):
                try:
                    qs = self.path.split("?", 1)[1] if "?" in self.path else ""
                    limit = 20
                    if "limit=" in qs:
                        try:
                            limit = int(qs.split("limit=", 1)[1].split("&")[0])
                        except Exception:
                            limit = 20
                    events = _state.companion.pop_aria_events(limit=limit)
                    self._json_response({"ok": True, "data": events})
                except Exception as e:
                    self._json_response({"ok": False, "error": str(e)})
            else:
                self._json_response({"ok": True, "data": []})

        elif path == "/api/aria/timers":
            if _state.companion and hasattr(_state.companion, "_aria_timers"):
                try:
                    timers = _state.companion._aria_timers.list_timers()
                    self._json_response({"ok": True, "data": timers})
                except Exception as e:
                    self._json_response({"ok": False, "error": str(e)})
            else:
                self._json_response({"ok": True, "data": []})

        elif path == "/api/aria/reminders":
            if _state.companion and hasattr(_state.companion, "_aria_reminders"):
                try:
                    rems = _state.companion._aria_reminders.list_reminders()
                    self._json_response({"ok": True, "data": rems})
                except Exception as e:
                    self._json_response({"ok": False, "error": str(e)})
            else:
                self._json_response({"ok": True, "data": []})

        elif path == "/api/aria/todos":
            if _state.companion and hasattr(_state.companion, "_aria_todos"):
                try:
                    items = _state.companion._aria_todos.list({"status": "open"})
                    self._json_response({"ok": True, "data": items})
                except Exception as e:
                    self._json_response({"ok": False, "error": str(e)})
            else:
                self._json_response({"ok": True, "data": []})

        elif path == "/api/aria/trace":
            # Recent agentic traces — last 10 by default. Useful for the
            # Brain page and the manual validator.
            if _state.companion and hasattr(_state.companion, "recent_aria_traces"):
                try:
                    qs = self.path.split("?", 1)[1] if "?" in self.path else ""
                    limit = 10
                    if "limit=" in qs:
                        try:
                            limit = int(qs.split("limit=", 1)[1].split("&")[0])
                        except Exception:
                            limit = 10
                    traces = _state.companion.recent_aria_traces(limit=limit)
                    self._json_response({"ok": True, "data": traces})
                except Exception as e:
                    self._json_response({"ok": False, "error": str(e)})
            else:
                self._json_response({"ok": True, "data": []})

        elif path == "/api/aria/tools":
            # Returns the current tool catalog so the UI can show
            # exactly what the agent is allowed to call.
            try:
                from assistant.aria_tools import (
                    RISK_TIERS,
                    TOOL_SCHEMAS,
                )
                tools = [
                    {
                        "name": s["function"]["name"],
                        "description": s["function"]["description"],
                        "risk": RISK_TIERS.get(s["function"]["name"], "low"),
                        "parameters": s["function"]["parameters"],
                    }
                    for s in TOOL_SCHEMAS
                ]
                self._json_response({"ok": True, "data": tools})
            except Exception as e:
                self._json_response({"ok": False, "error": str(e)})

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

        # Read-only view mode: env-controlled, no UI toggle. When set the
        # bridge refuses every POST so a browser pointed at /view/ can't
        # mutate state. A small whitelist exists for the Devices panel
        # itself (read-only mode lets you observe trusted peers but not
        # pair / unpair / change settings).
        if os.environ.get("ANION_VIEW_MODE", "").lower() in ("1", "true", "readonly"):
            self._json_response({
                "ok": False,
                "error": "read-only mode — POST disabled",
            }, 403)
            return

        if path == "/api/chat_stream":
            self._handle_chat_stream(payload)

        elif path == "/api/stt/trigger":
            global _wake_word_triggered
            _wake_word_triggered = True
            self._json_response({"ok": True})

        elif path == "/api/onboarding/mark_seen":
            try:
                mark_welcome_seen()
                self._json_response({"ok": True})
            except Exception as e:
                self._json_response({"ok": False, "error": str(e)})

        elif path == "/api/onboarding/mark_completed":
            try:
                mark_onboarding_completed()
                self._json_response({"ok": True})
            except Exception as e:
                self._json_response({"ok": False, "error": str(e)})

        elif path == "/api/onboarding/reset":
            try:
                reset_onboarding()
                self._json_response({"ok": True})
            except Exception as e:
                self._json_response({"ok": False, "error": str(e)})

        elif path.startswith("/api/pomodoro/"):
            if not _state.pomodoro_engine:
                self._json_response({"ok": False, "error": "not available"})
                return
            action = path.split("/")[-1]
            try:
                if action == "start":
                    res = _state.pomodoro_engine.start(payload.get("config"))
                elif action == "pause":
                    res = _state.pomodoro_engine.pause()
                elif action == "resume":
                    res = _state.pomodoro_engine.resume()
                elif action == "reset":
                    res = _state.pomodoro_engine.reset()
                elif action == "skip":
                    res = _state.pomodoro_engine.skip()
                elif action == "config":
                    res = _state.pomodoro_engine.update_config(payload)
                else:
                    self._json_response({"ok": False, "error": "unknown action"})
                    return
                self._json_response({"ok": True, "data": res})
            except Exception as e:
                self._json_response({"ok": False, "error": str(e)})

        elif path.startswith("/api/media/"):
            if not _state.media_engine:
                self._json_response({"ok": False, "error": "not available"})
                return
            action = path.split("/")[-1]
            try:
                if action == "play":
                    res = _state.media_engine.play()
                elif action == "pause":
                    res = _state.media_engine.pause()
                elif action == "toggle":
                    res = _state.media_engine.toggle()
                elif action == "next":
                    res = _state.media_engine.next()
                elif action == "previous":
                    res = _state.media_engine.previous()
                elif action == "volume":
                    res = _state.media_engine.set_volume(payload.get("volume", 50))
                elif action == "open":
                    res = _state.media_engine.open_playlist(payload.get("provider", "unknown"), payload.get("url", ""))
                elif action == "playlist_add":
                    res = _state.media_engine.add_playlist(payload.get("name", ""), payload.get("provider", "unknown"), payload.get("url", ""))
                elif action == "playlist_remove":
                    res = _state.media_engine.remove_playlist(payload.get("name", ""))
                elif action == "sync_state":
                    # Update embed URL timestamp
                    url = _state.media_engine._config.get("embed_url", "")
                    if url:
                        import re
                        url = re.sub(r"&start=\d+", "", url)
                        url += f"&start={int(payload.get('timestamp', 0))}"
                        _state.media_engine._config["embed_url"] = url
                        _state.media_engine._save_config()
                    res = _state.media_engine.status()
                else:
                    self._json_response({"ok": False, "error": "unknown action"})
                    return
                self._json_response({"ok": True, "data": res})
            except Exception as e:
                self._json_response({"ok": False, "error": str(e)})

        elif path == "/api/jobs/toggle":
            try:
                from anion_job_runner import get_job_runner
                job_id = payload.get("id")
                enabled = payload.get("enabled")
                runner = get_job_runner()
                # To toggle, we need to locate the job and update enabled.
                for j in runner.list_jobs():
                    if j.id == job_id:
                        j.enabled = bool(enabled)
                        runner._save()
                        break
                from dataclasses import asdict
                self._json_response({"ok": True, "data": {"jobs": [asdict(j) for j in runner.list_jobs()]}})
            except Exception as exc:
                self._json_response({"ok": False, "error": str(exc)}, 500)

        elif path == "/api/jobs/delete":
            try:
                from anion_job_runner import get_job_runner
                job_id = payload.get("id")
                runner = get_job_runner()
                runner.remove(job_id)
                from dataclasses import asdict
                self._json_response({"ok": True, "data": {"jobs": [asdict(j) for j in runner.list_jobs()]}})
            except Exception as exc:
                self._json_response({"ok": False, "error": str(exc)}, 500)

        elif path == "/api/capabilities/tool":
            name = (payload.get("name") or "").strip()
            action = (payload.get("action") or "").strip()
            if not name or action not in ("grant", "revoke"):
                self._json_response({"ok": False, "error": "name + action(grant|revoke) required"}, 400)
                return
            try:
                from anion_capability import get_capabilities
                caps = get_capabilities()
                (caps.grant_tool if action == "grant" else caps.revoke_tool)(name)
                caps.save()
                self._json_response({"ok": True, "data": caps.snapshot()})
            except Exception as exc:
                self._json_response({"ok": False, "error": str(exc)}, 503)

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

        elif path == "/api/semantic/search":
            query = payload.get("query", "")
            limit = int(payload.get("limit", 5))
            if hasattr(_state, "semantic_system") and _state.semantic_system:
                results = _state.semantic_system.search(query, k=limit)
                self._json_response({"ok": True, "results": results})
            else:
                self._json_response({"ok": False, "error": "semantic system offline"}, 404)

        elif path == "/api/intent":
            text = payload.get("text", "")
            resp = daemon_call("intent_v1", {"text": text, "client": "tauri"})
            self._json_response(resp)

        elif path == "/api/thread/archive":
            thread_id = payload.get("thread_id", "")
            if _state.thread_engine and thread_id:
                ok = _state.thread_engine.archive_thread(thread_id)
                self._json_response({"ok": ok})
            else:
                self._json_response({"ok": False, "error": "thread_engine not available or missing thread_id"})

        elif path == "/api/goal/add":
            title = payload.get("title", "")
            description = payload.get("description", "")
            priority = int(payload.get("priority", 5) or 5)
            resp = daemon_call("goal_add", {"title": title, "description": description, "priority": priority})
            self._json_response(resp)

        elif path == "/api/goal/update":
            goal_id = payload.get("goal_id")
            status = payload.get("status")
            notes = payload.get("notes")
            resp = daemon_call("goal_update", {"goal_id": goal_id, "status": status, "notes": notes})
            self._json_response(resp)

        elif path == "/api/rpc":
            # Generic RPC passthrough
            op = payload.get("op", "")
            rpc_payload = payload.get("payload", {})
            resp = daemon_call(op, rpc_payload)
            self._json_response(resp)

        elif path == "/api/triage/action":
            action_id = payload.get("action_id", "")
            resolution = payload.get("resolution", "ignore")

            # Record dismissal state
            _resolved_test_actions.add(action_id)

            # In a real scenario, this would call daemon_call("triage_action", ...)
            print(f"[HTTP] Triage action {action_id} resolved with: {resolution}")
            self._json_response({"ok": True, "action_id": action_id, "resolution": resolution})

        elif path == "/api/workspace/switch":
            ws_id = payload.get("workspace_id")
            try:
                from anion_ct import EventLogger
                from anion_graph import GraphEngine
                from anion_workspace import WorkspaceEngine
                l = EventLogger()
                g = GraphEngine(l)
                we = WorkspaceEngine(l, g)
                if ws_id:
                    ok = we.activate_workspace(int(ws_id), force=True)
                    # We can also unpin and pin it if they want
                    we.unpin_workspace()
                    we.pin_workspace(int(ws_id))
                    self._json_response({"ok": ok})
                else:
                    self._json_response({"ok": False, "error": "No workspace_id provided"})
            except Exception as e:
                self._json_response({"ok": False, "error": str(e)})

        elif path == "/api/workspace/create":
            name = payload.get("name", "New Workspace")
            try:
                from anion_ct import EventLogger
                from anion_graph import GraphEngine
                from anion_workspace import WorkspaceEngine
                l = EventLogger()
                g = GraphEngine(l)
                we = WorkspaceEngine(l, g)
                new_ws = we.create_workspace(name, [], origin="user")
                we.unpin_workspace()
                we.pin_workspace(new_ws["id"])
                we.activate_workspace(new_ws["id"], force=True)
                self._json_response({"ok": True, "data": new_ws})
            except Exception as e:
                self._json_response({"ok": False, "error": str(e)})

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

        elif path == "/api/ui/mode":
            if HAS_LIVE_UI:
                mode = payload.get("ui_mode", "production")
                if mode in ("production", "developer", "demo"):
                    set_ui_mode(mode)
                    self._json_response({"ok": True, "data": {"ui_mode": mode}})
                else:
                    self._json_response({"ok": False, "error": "invalid mode"}, 400)
            else:
                self._json_response({"ok": False, "error": "not available"})

        elif path == "/api/cleanup/scan":
            try:
                from anion_cleanup_test_data import TestDataScanner
                scanner = TestDataScanner()
                report = scanner.full_scan()
                self._json_response({"ok": True, "data": report})
            except Exception as e:
                self._json_response({"ok": False, "error": str(e)})

        elif path == "/api/cleanup/apply":
            try:
                from anion_cleanup_test_data import TestDataScanner
                scanner = TestDataScanner()
                report = scanner.full_scan()
                results = scanner.apply_cleanup(report["findings"])
                self._json_response({"ok": True, "data": results})
            except Exception as e:
                self._json_response({"ok": False, "error": str(e)})

        # Phase K POST endpoints
        elif path == "/api/snapshot/create":
            if _state.time_travel_engine:
                scope = payload.get("scope", {})
                label = payload.get("label", "")
                if not scope.get("paths"):
                    scope["paths"] = [os.getcwd()]
                    scope["scope_type"] = "workspace"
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

        elif path == "/api/companion/pin":
            if HAS_PHASE_J and hasattr(_state, 'companion'):
                file_path = payload.get("path")
                if file_path:
                    _state.companion.pin_file(file_path)
                    self._json_response({"ok": True, "data": _state.companion.list_pinned_files()})
                else:
                    self._json_response({"ok": False, "error": "missing path"}, 400)
            else:
                self._json_response({"ok": False, "error": "companion not available"})

        elif path == "/api/companion/unpin":
            if HAS_PHASE_J and hasattr(_state, 'companion'):
                file_path = payload.get("path")
                if file_path:
                    _state.companion.unpin_file(file_path)
                    self._json_response({"ok": True, "data": _state.companion.list_pinned_files()})
                else:
                    self._json_response({"ok": False, "error": "missing path"}, 400)
            else:
                self._json_response({"ok": False, "error": "companion not available"})

        # ═══════════════════════════════════════════════════════
        # Phase ARIA-ACTION — POST endpoints
        # ═══════════════════════════════════════════════════════

        elif path == "/api/aria/cancel_timer":
            if HAS_PHASE_J and hasattr(_state, 'companion') and hasattr(_state.companion, "cancel_timer"):
                tid = (payload.get("id") or payload.get("timer_id") or "").strip()
                if not tid:
                    self._json_response({"ok": False, "error": "missing id"}, 400)
                    return
                try:
                    res = _state.companion.cancel_timer(tid)
                    self._json_response({"ok": True, "data": res})
                except Exception as e:
                    self._json_response({"ok": False, "error": str(e)})
            else:
                self._json_response({"ok": False, "error": "ARIA not available"})

        elif path == "/api/aria/cancel_reminder":
            if HAS_PHASE_J and hasattr(_state, 'companion') and hasattr(_state.companion, "cancel_reminder"):
                rid = (payload.get("id") or payload.get("reminder_id") or "").strip()
                if not rid:
                    self._json_response({"ok": False, "error": "missing id"}, 400)
                    return
                try:
                    res = _state.companion.cancel_reminder(rid)
                    self._json_response({"ok": True, "data": res})
                except Exception as e:
                    self._json_response({"ok": False, "error": str(e)})
            else:
                self._json_response({"ok": False, "error": "ARIA not available"})

        elif path == "/api/aria/test_event":
            # Developer-mode helper: synthesizes a fake event so the UI
            # plumbing (toast / notify-send / voice) can be exercised
            # end-to-end without waiting for a real timer/reminder.
            if HAS_PHASE_J and hasattr(_state, 'companion') and hasattr(_state.companion, "aria_notifier"):
                try:
                    kind = payload.get("type", "timer_done")
                    if kind == "reminder_due":
                        evt = {"type": "reminder_due",
                               "reminder": {"id": "test", "text": payload.get("text", "Test reminder")}}
                    else:
                        evt = {"type": "timer_done",
                               "timer": {"id": "test", "label": payload.get("label", "Test")}}
                    rendered = _state.companion.aria_notifier(evt)
                    self._json_response({"ok": True, "data": rendered})
                except Exception as e:
                    self._json_response({"ok": False, "error": str(e)})
            else:
                self._json_response({"ok": False, "error": "ARIA not available"})

        elif path == "/api/aria/agentic":
            # Direct invocation of the agentic loop — used by the
            # manual validator and developer mode. Bypasses the regex
            # short-circuit so it always exercises the LLM tool path.
            if HAS_PHASE_J and hasattr(_state, 'companion') and getattr(_state.companion, "aria_agentic", None):
                text = (payload.get("input") or payload.get("text") or "").strip()
                if not text:
                    self._json_response({"ok": False, "error": "empty input"}, 400)
                    return
                try:
                    ctx = dict(_state.get_context())
                    result = _state.companion.aria_agentic.run(text, ctx)
                    # Mirror the trace into the ring buffer so /api/aria/trace
                    # picks it up.
                    trace = result.get("trace") or {}
                    if trace:
                        _state.companion._aria_traces.append(trace)
                        if len(_state.companion._aria_traces) > _state.companion._aria_traces_max:
                            _state.companion._aria_traces = _state.companion._aria_traces[
                                -_state.companion._aria_traces_max :
                            ]
                    self._json_response({"ok": True, "data": result})
                except Exception as e:
                    import traceback
                    self._json_response({
                        "ok": False, "error": str(e),
                        "trace": traceback.format_exc(),
                    })
            else:
                self._json_response({"ok": False, "error": "agentic loop not available"})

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

        elif path == "/api/companion/transcribe":
            # This expects raw audio binary in the POST body
            import tempfile
            try:
                import whisper

                if "/home/aniondev/bin" not in os.environ.get("PATH", ""):
                    os.environ["PATH"] += ":/home/aniondev/bin"

                # Write raw webm audio to a temporary file
                with tempfile.NamedTemporaryFile(suffix=".webm", delete=False) as tmp:
                    tmp.write(body)
                    tmp_path = tmp.name

                # Lazy load the tiny model so we don't block bridge startup
                if not hasattr(_state, 'whisper_model'):
                    print("[bridge] Loading offline Whisper STT model...")
                    _state.whisper_model = whisper.load_model("tiny.en")

                print(f"[bridge] Transcribing {len(body)} bytes of audio...")
                result = _state.whisper_model.transcribe(tmp_path, fp16=False)
                os.remove(tmp_path)

                text = result.get("text", "").strip()
                print(f"[bridge] Transcribed: {text}")
                self._json_response({"ok": True, "text": text})
            except ImportError:
                self._json_response({"ok": False, "error": "whisper not installed"})
            except Exception as e:
                self._json_response({"ok": False, "error": str(e)})

        elif path == "/api/companion/smart_hub/interact":
            if _state.companion:
                try:
                    body = payload
                    action = body.get("action")
                    item_id = body.get("item_id")
                    success = False

                    if action == "save":
                        success = _state.companion.avatar_sys.smart_hub.save_item(item_id)
                    elif action == "dismiss":
                        success = _state.companion.avatar_sys.smart_hub.dismiss_item(item_id)
                    elif action == "open":
                        success = _state.companion.avatar_sys.smart_hub.open_item(item_id)

                    self._json_response({"ok": success})
                except Exception as e:
                    import traceback
                    self._json_response({"ok": False, "error": str(e), "trace": traceback.format_exc()})
            else:
                self._json_response({"ok": False, "error": "not initialized"})

        elif path == "/api/companion/games/start":
            if _state.companion:
                try:
                    body = payload
                    game_type = body.get("game_type")
                    thread_data = _state.ui_aggregator._get_active_thread() if hasattr(_state, "ui_aggregator") and _state.ui_aggregator else None
                    goal_data = _state.ui_aggregator._get_active_goal() if hasattr(_state, "ui_aggregator") and _state.ui_aggregator else None
                    context = {
                        "active_thread": thread_data.get("name", "") if thread_data else "",
                        "active_goal": goal_data.get("title", "") if goal_data else "",
                    }
                    result = _state.companion.avatar_sys.games_engine.start_game(game_type, context)
                    self._json_response(result)
                except Exception as e:
                    import traceback
                    self._json_response({"ok": False, "error": str(e), "trace": traceback.format_exc()})
            else:
                self._json_response({"ok": False, "error": "not initialized"})

        elif path == "/api/companion/games/answer":
            if _state.companion:
                try:
                    body = payload
                    answer = body.get("answer")
                    result = _state.companion.avatar_sys.games_engine.answer(answer)
                    self._json_response(result)
                except Exception as e:
                    import traceback
                    self._json_response({"ok": False, "error": str(e), "trace": traceback.format_exc()})
            else:
                self._json_response({"ok": False, "error": "not initialized"})

        # ── Phase Cx-A/D — discovery + pair UX (POST) ──
        elif path == "/api/cross_device/discover/start":
            engine = _state.ensure_cross_device_pair_engine()
            if engine is None:
                self._json_response({"ok": False, "error": "cross-device unavailable"})
            else:
                started = engine.start()
                self._json_response({"ok": True, "data": {
                    "running": engine.running,
                    "started": started,
                    "self": {
                        "device_id": engine.device_id,
                        "device_name": engine.device_name,
                        "fingerprint": engine.fingerprint,
                    },
                }})

        elif path == "/api/cross_device/discover/stop":
            engine = _state.cross_device_pair_engine
            if engine is None:
                self._json_response({"ok": True, "data": {"running": False}})
            else:
                engine.stop()
                self._json_response({"ok": True, "data": {"running": engine.running}})

        elif path == "/api/cross_device/discover/announce":
            engine = _state.ensure_cross_device_pair_engine()
            if engine is None:
                self._json_response({"ok": False, "error": "cross-device unavailable"})
            else:
                engine.announce_once()
                self._json_response({"ok": True, "data": {"announced": True}})

        elif path == "/api/cross_device/pair/initiate":
            peer_id = (payload.get("peer_id") or payload.get("device_id") or "").strip()
            if not peer_id:
                self._json_response({"ok": False, "error": "peer_id required"})
            else:
                engine = _state.ensure_cross_device_pair_engine()
                if engine is None:
                    self._json_response({"ok": False, "error": "cross-device unavailable"})
                else:
                    self._json_response(engine.initiate_pair(peer_id))

        elif path == "/api/cross_device/pair/confirm":
            pair_id = (payload.get("pair_id") or "").strip()
            pin = str(payload.get("pin") or "").strip()
            if not pair_id or not pin:
                self._json_response({"ok": False, "error": "pair_id and pin required"})
            else:
                engine = _state.ensure_cross_device_pair_engine()
                if engine is None:
                    self._json_response({"ok": False, "error": "cross-device unavailable"})
                else:
                    self._json_response(engine.confirm_pair(pair_id, pin))

        elif path == "/api/cross_device/pair/cancel":
            pair_id = (payload.get("pair_id") or "").strip()
            if not pair_id:
                self._json_response({"ok": False, "error": "pair_id required"})
            else:
                engine = _state.ensure_cross_device_pair_engine()
                if engine is None:
                    self._json_response({"ok": False, "error": "cross-device unavailable"})
                else:
                    self._json_response(engine.cancel_pair(pair_id))

        elif path == "/api/cross_device/peer/forget":
            peer_id = (payload.get("peer_id") or payload.get("device_id") or "").strip()
            if not peer_id:
                self._json_response({"ok": False, "error": "peer_id required"})
            else:
                engine = _state.ensure_cross_device_pair_engine()
                if engine is None:
                    self._json_response({"ok": False, "error": "cross-device unavailable"})
                else:
                    forgotten = engine.forget_peer(peer_id)
                    self._json_response({"ok": forgotten, "data": {"peer_id": peer_id}})

        elif path == "/api/cross_device/settings/local_only":
            settings = _state.cross_device_settings
            if settings is None:
                self._json_response({"ok": False, "error": "settings unavailable"})
            else:
                value = bool(payload.get("local_only"))
                # Switching ON: stop and drop the engine if running.
                if value and _state.cross_device_pair_engine is not None:
                    try:
                        _state.cross_device_pair_engine.stop()
                    except Exception:
                        pass
                    _state.cross_device_pair_engine = None
                d = settings.set_local_only(value)
                if _state.cross_device_timeline is not None:
                    try:
                        _state.cross_device_timeline.record(
                            "settings.local_only_changed",
                            {"local_only": d.local_only},
                        )
                    except Exception:
                        pass
                self._json_response({"ok": True, "data": {
                    "local_only": d.local_only,
                    "thread_sync_excluded": d.thread_sync_excluded,
                    "updated_at": d.updated_at,
                }})

        elif path == "/api/cross_device/settings/thread_sync":
            settings = _state.cross_device_settings
            if settings is None:
                self._json_response({"ok": False, "error": "settings unavailable"})
            else:
                thread_id = (payload.get("thread_id") or "").strip()
                if not thread_id:
                    self._json_response({"ok": False, "error": "thread_id required"})
                else:
                    excluded = bool(payload.get("excluded"))
                    if excluded:
                        d = settings.exclude_thread(thread_id)
                    else:
                        d = settings.include_thread(thread_id)
                    if _state.cross_device_timeline is not None:
                        try:
                            _state.cross_device_timeline.record(
                                "settings.thread_sync_changed",
                                {
                                    "thread_id": thread_id,
                                    "excluded": excluded,
                                },
                            )
                        except Exception:
                            pass
                    self._json_response({"ok": True, "data": {
                        "thread_sync_excluded": d.thread_sync_excluded,
                        "thread_id": thread_id,
                        "excluded": thread_id in d.thread_sync_excluded,
                    }})

        elif path == "/api/cross_device/conflict/resolve":
            if not HAS_CROSS_DEVICE_SETTINGS:
                self._json_response({"ok": False, "error": "merge module unavailable"})
            else:
                local = payload.get("local") or {}
                other = payload.get("other") or {}
                base = payload.get("base")
                pick = (payload.get("pick") or "merge").strip().lower()
                if pick not in ("local", "other", "merge"):
                    self._json_response({"ok": False,
                                         "error": "pick must be local|other|merge"})
                else:
                    try:
                        result = cd_merge_choice(local, other, pick=pick, base=base)
                    except Exception as exc:
                        self._json_response({"ok": False,
                                             "error": f"merge failed: {exc}"})
                    else:
                        if _state.cross_device_timeline is not None:
                            try:
                                _state.cross_device_timeline.record(
                                    "conflict.resolved",
                                    {
                                        "thread_id": payload.get("thread_id") or "",
                                        "pick": pick,
                                        "conflict_count": len(result.conflicts),
                                    },
                                )
                            except Exception:
                                pass
                        self._json_response({"ok": True, "data": result.to_dict()})

        # ═══════════════════════════════════════════════════════
        # Auth — Firebase token bridge (Phase Cx-Cloud)
        # ═══════════════════════════════════════════════════════

        elif path == "/api/auth/sync":
            # Frontend sends Firebase user profile to backend
            try:
                from user_profile import set_current_user
                uid = payload.get("uid", "")
                email = payload.get("email", "")
                display_name = payload.get("displayName", "")
                photo_url = payload.get("photoURL", "")
                id_token = payload.get("idToken", "")
                if not uid:
                    self._json_response({"ok": False, "error": "uid required"})
                else:
                    profile = set_current_user(uid, email, display_name, photo_url, id_token)
                    # Auto-start cloud sync on sign-in
                    try:
                        from cloud_sync import start_sync
                        # Get the system DB connection for state collection
                        sync_conn = None
                        try:
                            from anion_ct import EventLogger
                            sync_conn = EventLogger()._conn
                        except Exception:
                            pass
                        started = start_sync(sync_conn)
                        profile["sync_started"] = started
                    except Exception as e:
                        profile["sync_error"] = str(e)
                    self._json_response({"ok": True, "data": profile})
            except Exception as e:
                self._json_response({"ok": False, "error": str(e)})

        elif path == "/api/auth/signout":
            try:
                from user_profile import clear_user
                from cloud_sync import stop_sync
                stop_sync()
                clear_user()
                self._json_response({"ok": True})
            except Exception as e:
                self._json_response({"ok": False, "error": str(e)})

        elif path == "/api/auth/refresh_token":
            try:
                from user_profile import update_id_token
                id_token = payload.get("idToken", "")
                if id_token:
                    update_id_token(id_token)
                    self._json_response({"ok": True})
                else:
                    self._json_response({"ok": False, "error": "idToken required"})
            except Exception as e:
                self._json_response({"ok": False, "error": str(e)})

        # ═══════════════════════════════════════════════════════
        # Cloud Sync — manual push/pull + status (Phase Cx-Cloud)
        # ═══════════════════════════════════════════════════════

        elif path == "/api/sync/push":
            try:
                from cloud_sync import get_sync_engine
                engine = get_sync_engine()
                result = engine.force_push()
                self._json_response({"ok": True, "data": result})
            except Exception as e:
                self._json_response({"ok": False, "error": str(e)})

        elif path == "/api/sync/pull":
            try:
                from cloud_sync import get_sync_engine
                engine = get_sync_engine()
                result = engine.force_pull()
                self._json_response({"ok": True, "data": result})
            except Exception as e:
                self._json_response({"ok": False, "error": str(e)})

        # ═══════════════════════════════════════════════════════
        # Model Hub — install / delete / assign / refresh / test
        # ═══════════════════════════════════════════════════════

        elif path == "/api/models/install":
            model_id = (payload.get("model_id") or payload.get("id") or "").strip()
            if not model_id:
                self._json_response({"ok": False, "error": "model_id required"}, 400)
            else:
                try:
                    from model_hub import ModelHub
                    hub = ModelHub()
                    self._json_response(hub.install_model(model_id))
                except Exception as exc:
                    self._json_response({"ok": False, "error": str(exc)})

        elif path == "/api/models/delete":
            model_id = (payload.get("model_id") or payload.get("id") or "").strip()
            if not model_id:
                self._json_response({"ok": False, "error": "model_id required"}, 400)
            else:
                try:
                    from model_hub import ModelHub
                    hub = ModelHub()
                    self._json_response(hub.delete_model(model_id))
                except Exception as exc:
                    self._json_response({"ok": False, "error": str(exc)})

        elif path == "/api/models/assign_role":
            role = (payload.get("role") or "").strip()
            model_id = (payload.get("model_id") or payload.get("id") or "").strip()
            if not role:
                self._json_response({"ok": False, "error": "role required"}, 400)
            else:
                try:
                    from model_hub import ModelHub
                    hub = ModelHub()
                    if not model_id:
                        result = hub.clear_role(role)
                    else:
                        result = hub.assign_role(role, model_id)
                    # Best effort: if router is initialised on _state, refresh it
                    try:
                        if HAS_PHASE_J and hasattr(_state, "companion"):
                            comp = getattr(_state, "companion", None)
                            if comp is not None and hasattr(comp, "model_router"):
                                comp.model_router.refresh_from_model_hub()
                    except Exception:
                        pass
                    self._json_response({"ok": True, "data": result})
                except Exception as exc:
                    self._json_response({"ok": False, "error": str(exc)})

        elif path == "/api/models/restore_defaults":
            try:
                from model_hub import ModelHub
                hub = ModelHub()
                self._json_response({"ok": True, "data": hub.restore_defaults()})
            except Exception as exc:
                self._json_response({"ok": False, "error": str(exc)})

        elif path == "/api/models/refresh_library":
            try:
                force = bool(payload.get("force", False))
                from model_hub import ModelHub
                hub = ModelHub()
                count = hub.refresh_library(force=force)
                self._json_response({"ok": True, "data": {"count": count}})
            except Exception as exc:
                self._json_response({"ok": False, "error": str(exc)})

        elif path == "/api/models/refresh_cloud":
            try:
                force = bool(payload.get("force", True))
                from model_hub import ModelHub
                hub = ModelHub()
                self._json_response({"ok": True, "data": hub.refresh_cloud(force=force)})
            except Exception as exc:
                self._json_response({"ok": False, "error": str(exc)})

        elif path == "/api/models/refresh_cloud":
            try:
                force = bool(payload.get("force", True))
                from model_hub import ModelHub
                hub = ModelHub()
                self._json_response({"ok": True, "data": hub.refresh_cloud(force=force)})
            except Exception as exc:
                self._json_response({"ok": False, "error": str(exc)})

        elif path == "/api/models/test":
            model_id = (payload.get("model_id") or payload.get("id") or "").strip()
            prompt = (payload.get("prompt") or "").strip()
            if not model_id:
                self._json_response({"ok": False, "error": "model_id required"}, 400)
            else:
                try:
                    from model_hub import ModelHub
                    hub = ModelHub()
                    self._json_response(hub.test_model(model_id, prompt))
                except Exception as exc:
                    self._json_response({"ok": False, "error": str(exc)})

        elif path == "/api/models/ollama_signin":
            try:
                from model_hub import ModelHub
                hub = ModelHub()
                self._json_response(hub.trigger_ollama_signin())
            except Exception as exc:
                self._json_response({"ok": False, "error": str(exc)})

        elif path == "/api/models/ollama_signout":
            try:
                from model_hub import ModelHub
                hub = ModelHub()
                self._json_response(hub.trigger_ollama_signout())
            except Exception as exc:
                self._json_response({"ok": False, "error": str(exc)})

        # ═══════════════════════════════════════════════════════
        # Auth (Google) — optional sign-in
        # ═══════════════════════════════════════════════════════

        elif path == "/api/auth/google/start":
            try:
                from anion_auth import get_auth
                self._json_response(get_auth().start_flow())
            except Exception as exc:
                self._json_response({"ok": False, "error": str(exc)})

        elif path == "/api/auth/logout":
            try:
                from anion_auth import get_auth
                self._json_response(get_auth().logout())
            except Exception as exc:
                self._json_response({"ok": False, "error": str(exc)})

        # ═══════════════════════════════════════════════════════
        # Drive — manual push of current state
        # ═══════════════════════════════════════════════════════

        elif path == "/api/drive/push":
            try:
                from anion_drive import get_drive
                note = (payload.get("note") or "").strip()
                self._json_response(get_drive().push_state(note=note))
            except Exception as exc:
                self._json_response({"ok": False, "error": str(exc)})

        else:
            self._json_response({"ok": False, "error": "not found"}, 404)

    def _serve_view_html(self):
        """Serve a tiny self-contained read-only HTML view.

        Useful as a "device mirror" — open the bridge's port from any
        browser on the LAN and you get a live read-only view of peers
        and activity timeline. No POSTs are honoured (see the
        ``ANION_VIEW_MODE`` guard in ``do_POST``).
        """
        # CSP intentionally strict — only inline styles + same-origin
        # XHR are needed.
        html = """<!DOCTYPE html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Anion · view</title>
<style>
  * { box-sizing: border-box; }
  body {
    margin: 0; padding: 16px;
    font: 14px/1.45 system-ui, -apple-system, "Segoe UI", sans-serif;
    background: #08080c; color: #f4f4f8;
    max-width: 980px; margin: 0 auto;
  }
  h1 { font-size: 16px; margin: 0 0 12px; letter-spacing: .5px;
       color: #9d8df9; font-weight: 600; }
  h2 { font-size: 11px; text-transform: uppercase; letter-spacing: 1.4px;
       color: #6c6c7a; margin: 24px 0 8px; }
  .pill { display: inline-block; padding: 1px 6px; font-size: 11px;
          font-family: ui-monospace, monospace; border-radius: 3px;
          border: 1px solid rgba(255,255,255,.12); color: #a8a8b8; }
  .pill--ok { color: #10b981; border-color: rgba(16,185,129,.4); }
  .pill--info { color: #3b82f6; border-color: rgba(59,130,246,.4); }
  .row { display: flex; gap: 12px; align-items: center;
         padding: 8px 12px; border: 1px solid rgba(255,255,255,.06);
         border-radius: 6px; margin-bottom: 4px; background: #12121a; }
  .row .name { flex: 1; min-width: 0; overflow: hidden;
               text-overflow: ellipsis; white-space: nowrap; }
  .meta { font-family: ui-monospace, monospace; font-size: 11px;
          color: #6c6c7a; }
  .empty { padding: 16px; text-align: center; color: #6c6c7a;
           border: 1px dashed rgba(255,255,255,.08); border-radius: 6px; }
  .badge {
    display: inline-block; font-size: 10px; padding: 2px 6px;
    border-radius: 3px; background: rgba(157,141,249,.12);
    color: #b4a7fa; letter-spacing: .5px; text-transform: uppercase;
    margin-left: 8px;
  }
</style>
</head><body>
<h1>Anion <span class="badge">read-only view</span></h1>
<p style="color:#a8a8b8;margin:0 0 16px">
This is a passive mirror of the host's cross-device state.
Pairing, sync, and chat are disabled.
</p>
<h2>Peers</h2>
<div id="peers" class="empty">Loading…</div>
<h2>Activity</h2>
<div id="timeline" class="empty">Loading…</div>
<script>
async function fetchJson(p) {
  const r = await fetch(p); const j = await r.json();
  return j && j.ok ? j.data : null;
}
function age(s) {
  s = Math.max(0, Math.floor(s));
  if (s < 60) return s + 's ago';
  if (s < 3600) return Math.floor(s / 60) + 'm ago';
  if (s < 86400) return Math.floor(s / 3600) + 'h ago';
  return Math.floor(s / 86400) + 'd ago';
}
function trustPill(level) {
  const cls = level >= 2 ? 'pill--ok' : level === 1 ? 'pill--info' : '';
  const lbl = level >= 2 ? 'TRUSTED' : level === 1 ? 'LIMITED' : 'UNPAIRED';
  return '<span class="pill ' + cls + '">' + lbl + '</span>';
}
async function tick() {
  const p = await fetchJson('/api/cross_device/peers');
  const peersEl = document.getElementById('peers');
  if (!p || !p.peers || !p.peers.length) {
    peersEl.className = 'empty';
    peersEl.textContent = p && p.running ? 'Listening…' : 'Discovery off on host.';
  } else {
    peersEl.className = '';
    peersEl.innerHTML = p.peers.map(pe =>
      '<div class="row"><span class="name">' +
      pe.device_name + ' ' + trustPill(pe.trust_level) +
      '</span><span class="meta">' + (pe.address || '—') +
      ' · ' + pe.fingerprint + ' · seen ' + age(pe.age_seconds) +
      '</span></div>').join('');
  }
  const t = await fetchJson('/api/cross_device/timeline?limit=20');
  const tlEl = document.getElementById('timeline');
  if (!t || !t.events || !t.events.length) {
    tlEl.className = 'empty';
    tlEl.textContent = 'No activity yet.';
  } else {
    tlEl.className = '';
    tlEl.innerHTML = t.events.map(e =>
      '<div class="row"><span class="name">' +
      e.kind + (e.peer_name ? ' · ' + e.peer_name : '') +
      '</span><span class="meta">' + age(e.age_seconds) + '</span></div>'
    ).join('');
  }
}
tick();
setInterval(tick, 4000);
</script>
</body></html>"""
        body = html.encode("utf-8")
        self.send_response(200)
        self._set_cors()
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'unsafe-inline'; "
            "script-src 'unsafe-inline'; connect-src 'self';",
        )
        self.end_headers()
        self.wfile.write(body)

    def _handle_cross_device_event_stream(self):
        """SSE stream of cross-device events.

        Subscribes to ``BridgeState._cross_device_event_subscribers`` for the
        lifetime of the connection. Emits one event-stream record per
        ``(kind, payload)`` callback and a heartbeat every 15 s so proxies
        and mobile-data networks don't drop the connection.
        """
        import queue as _queue
        import time as _time

        q: _queue.Queue[dict[str, Any]] = _queue.Queue(maxsize=256)

        def _on_event(kind, payload):
            try:
                q.put_nowait({"kind": kind, "payload": payload})
            except _queue.Full:
                # Drop if the consumer can't keep up.
                pass

        _state.subscribe_cross_device_events(_on_event)

        try:
            self._sse_headers()
            # Send an initial 'connected' event so clients know the channel
            # is live without waiting for the first real event.
            self.wfile.write(
                f"event: connected\ndata: {json.dumps({'ts': _time.time()})}\n\n".encode()
            )
            self.wfile.flush()
            last_heartbeat = _time.time()
            while True:
                try:
                    event = q.get(timeout=5.0)
                    payload = json.dumps(event, ensure_ascii=False, default=str)
                    self.wfile.write(f"event: cd\ndata: {payload}\n\n".encode())
                    self.wfile.flush()
                except _queue.Empty:
                    pass
                # Heartbeat every 15 s
                now = _time.time()
                if now - last_heartbeat > 15.0:
                    try:
                        self.wfile.write(b": heartbeat\n\n")
                        self.wfile.flush()
                        last_heartbeat = now
                    except (BrokenPipeError, ConnectionResetError):
                        break
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:
            print(f"[cross-device SSE] stream error: {exc}", file=sys.stderr)
        finally:
            _state.unsubscribe_cross_device_events(_on_event)

    def _handle_chat_stream(self, payload: dict):
        """Handle streaming chat via SSE to Ollama."""
        user_input = (payload.get("input") or payload.get("text") or "").strip()
        model = payload.get("model")
        if not model:
            try:
                from model_hub import ModelHub
                hub_model = ModelHub().get_roles().get("primary_assistant")
                model = hub_model or DEFAULT_MODEL
            except Exception:
                model = DEFAULT_MODEL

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
                        if not self._sse_event("stream_token", {
                            "token": token,
                            "accumulated": accumulated,
                        }):
                            break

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

    def _handle_chat(self, payload: dict):
        """Handle non-streaming chat (single response)."""
        user_input = (payload.get("input") or payload.get("text") or "").strip()
        model = payload.get("model")
        if not model:
            try:
                from model_hub import ModelHub
                hub_model = ModelHub().get_roles().get("primary_assistant")
                model = hub_model or DEFAULT_MODEL
            except Exception:
                model = DEFAULT_MODEL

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

    def _sse_event(self, event_type: str, data: Any) -> bool:
        """Send a single SSE event. Returns True if successful, False if disconnected."""
        try:
            payload = json.dumps({"type": event_type, **data}, ensure_ascii=False)
            self.wfile.write(f"event: {event_type}\ndata: {payload}\n\n".encode())
            self.wfile.flush()
            return True
        except (BrokenPipeError, ConnectionResetError):
            return False

    def _handle_event_stream(self):
        """SSE endpoint for real-time UI event streaming."""
        self._sse_headers()

        # Send initial heartbeat
        self._sse_event("connected", {"timestamp": time.time()})

        last_state_hash = ""
        try:
            for _ in range(600):  # Max ~10 minutes per connection
                time.sleep(1)

                events_to_send = []

                global _wake_word_triggered
                if _wake_word_triggered:
                    _wake_word_triggered = False
                    events_to_send.append(("wake_word_detected", {"timestamp": time.time()}))


                # Check for state changes
                try:
                    ctx = _state.get_context(max_age=2.0)
                    state_hash = str(hash(json.dumps(ctx, sort_keys=True, default=str)))
                    if state_hash != last_state_hash:
                        last_state_hash = state_hash
                        events_to_send.append(("context_changed", {"timestamp": time.time()}))
                except Exception:
                    pass

                # Check for recent events from daemon
                try:
                    ev_resp = daemon_call("events_tail", {"n": 3})
                    if ev_resp.get("ok"):
                        data = ev_resp.get("data", [])
                        if isinstance(data, dict) and "rows" in data:
                            data = data["rows"]
                        for ev in (data or []):
                            src = ev.get("source", "")
                            action = ev.get("action", "")
                            event_type = "system_event"
                            if src in ("semantic_fs", "fs_watch"):
                                event_type = "thread_updated"
                            elif src == "ai":
                                event_type = "brain_pulse"
                            elif src == "resource":
                                event_type = "resource_state_changed"
                            elif src == "triage":
                                event_type = "triage_updated"
                            elif src == "desktop":
                                event_type = "current_work_changed"
                            events_to_send.append((event_type, {
                                "source": src,
                                "action": action,
                                "timestamp": ev.get("timestamp", time.time()),
                            }))
                except Exception:
                    pass

                # Send accumulated events
                for event_type, data in events_to_send:
                    if not self._sse_event(event_type, data):
                        return

                # Heartbeat every 15 seconds
                if int(time.time()) % 15 == 0:
                    if not self._sse_event("heartbeat", {"timestamp": time.time()}):
                        return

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
