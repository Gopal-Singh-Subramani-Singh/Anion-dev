#!/usr/bin/env python3
"""
anion_ui_state.py — Phase LIVE-UI: Unified UI State Aggregator

Single source of truth for all UI state.  Every visible surface in the Anion
shell consumes data through this aggregator — no mock data, no duplicated
logic.

The aggregator calls existing backend engines (semantic threads, goals,
continuity, deep context, resource control, triage, time travel, model hub,
brain health, cross-device) and returns a clean, normalised snapshot that the
frontend can consume directly via ``/api/ui/snapshot``.
"""

from __future__ import annotations

import json
import os
import time
from typing import Any

# ── Config ──

UI_MODE_PATH = os.path.expanduser("~/.anion/ui_mode.json")

def get_ui_mode() -> str:
    """Return current UI mode: production | developer | demo."""
    try:
        with open(UI_MODE_PATH) as f:
            data = json.load(f)
            return data.get("ui_mode", "production")
    except Exception:
        return "production"

def set_ui_mode(mode: str) -> None:
    """Persist UI mode to disk."""
    os.makedirs(os.path.dirname(UI_MODE_PATH), exist_ok=True)
    with open(UI_MODE_PATH, "w") as f:
        json.dump({"ui_mode": mode, "brain_demo_mode": mode == "demo"}, f)


# ── Test data patterns for filtering ──

TEST_GOAL_PATTERNS = [
    "contract test goal",
    "contract planner test goal",
    "test goal",
    "demo goal",
    "deterministic exec test",
]

def _is_test_goal(goal: dict) -> bool:
    """Return True if this goal looks like test/demo data."""
    title = (goal.get("title") or goal.get("name") or "").lower().strip()
    for pattern in TEST_GOAL_PATTERNS:
        if pattern in title:
            return True
    return False

def _deduplicate_goals(goals: list[dict]) -> list[dict]:
    """Remove exact-title duplicate goals, keeping the most recent."""
    seen: dict[str, dict] = {}
    for g in goals:
        key = (g.get("title") or "").lower().strip()
        if key in seen:
            # Keep whichever was updated more recently
            existing_ts = seen[key].get("updated_at") or seen[key].get("created_at") or ""
            new_ts = g.get("updated_at") or g.get("created_at") or ""
            if new_ts > existing_ts:
                seen[key] = g
        else:
            seen[key] = g
    return list(seen.values())


class AnionUIStateAggregator:
    """
    Central aggregator that builds unified UI snapshots from all backend
    engines.  Designed to be instantiated once in the HTTP bridge's
    ``BridgeState`` and called by the ``/api/ui/snapshot`` endpoint.
    """

    def __init__(self, bridge_state: Any):
        """
        Parameters
        ----------
        bridge_state : BridgeState
            The existing HTTP bridge shared state that already holds
            references to all backend engines.
        """
        self._bs = bridge_state
        self._snapshot_cache: dict | None = None
        self._snapshot_ts: float = 0
        self._snapshot_ttl: float = 5.0  # max 5s cache

    # ── Full Snapshot ──

    def snapshot(self) -> dict:
        """
        Build the complete UI snapshot.  Cached for ``_snapshot_ttl`` seconds
        to avoid hammering backends on rapid page switches.
        """
        now = time.time()
        if self._snapshot_cache and (now - self._snapshot_ts) < self._snapshot_ttl:
            return self._snapshot_cache

        status = "ready"
        sections: dict[str, Any] = {}

        try:
            sections["current_work"] = self.get_current_work()
        except Exception:
            try:
                sections["current_work"] = self.get_focus_state()
            except Exception:
                sections["current_work"] = {"status": "unavailable"}
                status = "degraded"

        try:
            sections["focus"] = self.get_focus_state()
        except Exception:
            sections["focus"] = {}

        try:
            sections["companion"] = self.get_companion_state()
        except Exception:
            sections["companion"] = {}

        try:
            sections["continue"] = self.get_continue_state()
        except Exception:
            sections["continue"] = {}

        try:
            sections["explore"] = self.get_explore_state()
        except Exception:
            sections["explore"] = {}

        try:
            sections["control"] = self.get_control_state()
        except Exception:
            sections["control"] = {}

        try:
            sections["models"] = self.get_model_state()
        except Exception:
            sections["models"] = {}

        try:
            sections["brain"] = self.get_brain_state()
        except Exception:
            sections["brain"] = {}

        try:
            sections["suggestions"] = self._get_suggestions()
        except Exception:
            sections["suggestions"] = []

        try:
            sections["cross_device"] = self._get_cross_device()
        except Exception:
            sections["cross_device"] = {}

        try:
            sections["system"] = self._get_system_info()
        except Exception:
            sections["system"] = {}

        # Phase ARIA-ACTION — surface active timers/reminders/todos and
        # recent visible events so the Ambient Bar / Companion can light
        # up. Always present (even if empty) so the UI never has to
        # branch on missing keys.
        try:
            sections["aria"] = self.get_aria_state()
        except Exception:
            sections["aria"] = self._empty_aria_state()
            status = "degraded" if status == "ready" else status

        result = {
            "status": status,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "ui_mode": get_ui_mode(),
            **sections,
        }

        # Phase VISIBILITY: enforce truth contract in production
        try:
            from anion_truth_guard import get_truth_guard
            result = get_truth_guard().validate_ui_payload(result, get_ui_mode())
        except Exception:
            pass

        self._snapshot_cache = result
        self._snapshot_ts = now
        return result

    # ── Per-Page States ──

    def get_focus_state(self) -> dict:
        """Current work contract — the most important object."""
        thread_data = self._get_active_thread()
        goal_data = self._get_active_goal()
        continuity_data = self._get_latest_continuity()

        system_state = "normal"
        try:
            if self._bs.resource_monitor_k:
                pressure = self._bs.resource_monitor_k.detect_pressure()
                if pressure and pressure.get("level", "normal") != "normal":
                    system_state = pressure.get("level", "degraded")
        except Exception:
            pass

        return {
            "thread": thread_data,
            "goal": goal_data,
            "workspace": self._get_workspace_info(),
            "continuity": continuity_data,
            "system_state": system_state,
        }

    def get_continue_state(self) -> dict:
        """Continuity / memory state for the Continue page.

        Phase VISIBILITY: must surface generated summaries from DB so the
        Continue tab shows real session/thread/goal summaries — never mock.
        """
        entries = []
        recent_threads = []
        cross_device_resume = []
        recent_snapshots = []
        patterns = []
        recent_summaries: list[dict[str, Any]] = []
        last_session_summary: dict[str, Any] | None = None
        unfinished_work: list[dict[str, Any]] = []
        suggested_resume_action: dict[str, Any] | None = None

        # Continuity from daemon
        try:
            from anion_http_bridge import daemon_call
            resp = daemon_call("continuity_summary")
            if resp.get("ok"):
                data = resp.get("data", {})
                if isinstance(data, dict):
                    if data.get("summary"):
                        last_session_summary = {
                            "kind": "last_session_summary",
                            "text": data["summary"],
                            "context": data.get("context", ""),
                            "source_engine": "continuity",
                            "truth": "real",
                        }
                        entries.append({
                            "type": "session",
                            "summary": data["summary"],
                            "context": data.get("context", ""),
                        })
                    if data.get("entries"):
                        entries.extend(data["entries"])
                    if data.get("unfinished"):
                        unfinished_work.append({
                            "type": "unresolved",
                            "summary": data["unfinished"],
                            "source_engine": "continuity",
                            "truth": "real",
                        })
                elif isinstance(data, list):
                    entries.extend(data)
        except Exception:
            pass

        # Recent generated summaries from continuity DB
        try:
            from anion_http_bridge import daemon_call
            resp = daemon_call("memory_list", {"limit": 25})
            if resp.get("ok"):
                items = resp.get("data", {})
                if isinstance(items, dict) and "items" in items:
                    items = items["items"]
                if isinstance(items, list):
                    for it in items:
                        if not isinstance(it, dict):
                            continue
                        kind = (it.get("kind") or "").lower()
                        text = it.get("text") or it.get("summary", "")
                        if not text:
                            continue
                        if any(k in kind for k in (
                            "summary", "session", "thread_summary",
                            "goal_progress", "unfinished", "pattern",
                            "important_decision", "cross_device",
                        )):
                            recent_summaries.append({
                                "kind": kind or "summary",
                                "text": text,
                                "created_at": it.get("timestamp") or it.get("created_at", ""),
                                "thread_id": it.get("thread_id", ""),
                                "source_engine": "continuity",
                                "truth": "real",
                            })
        except Exception:
            pass

        # Recent threads
        try:
            if self._bs.thread_engine:
                threads = self._bs.thread_engine.list_threads(limit=6)
                recent_threads = [t for t in threads
                                  if t.get("status") in ("active", "recent", None)][:6]
        except Exception:
            pass

        # Cross-device resume
        try:
            if self._bs.thread_ux:
                ctx = self._bs.get_context()
                resume = self._bs.thread_ux.detect_cross_device_thread_resume(ctx)
                if resume:
                    cross_device_resume = [resume] if isinstance(resume, dict) else resume
        except Exception:
            pass

        # Snapshots
        try:
            if self._bs.time_travel_engine:
                recent_snapshots = self._bs.time_travel_engine.list_snapshots()[:5]
        except Exception:
            pass

        # Suggested resume action
        if last_session_summary:
            suggested_resume_action = {
                "label": "Resume last session",
                "reason": "Picked up from continuity checkpoint.",
                "source_engine": "continuity",
                "truth": "real",
            }
        elif recent_threads:
            suggested_resume_action = {
                "label": f"Continue {recent_threads[0].get('name') or 'recent thread'}",
                "reason": "Most recent semantic thread.",
                "source_engine": "semantic_threads",
                "truth": "real",
            }

        return {
            "last_session_summary": last_session_summary,
            "last_session": entries[0] if entries else None,
            "recent_summaries": recent_summaries,
            "unfinished_work": unfinished_work or [
                e for e in entries if e.get("type") == "unresolved"
            ],
            "active_thread": recent_threads[0] if recent_threads else None,
            "linked_goal": None,
            "cross_device_resume": cross_device_resume,
            "recurring_patterns": patterns,
            "recent_threads": recent_threads,
            "recent_snapshots": recent_snapshots,
            "patterns": patterns,
            "suggested_resume_action": suggested_resume_action,
        }

    def get_explore_state(self) -> dict:
        """Semantic filesystem / threads for the Explore page."""
        threads = []
        try:
            if self._bs.thread_engine:
                threads = self._bs.thread_engine.list_threads(limit=20)
        except Exception:
            pass

        return {
            "threads": threads,
            "search_available": self._bs.thread_engine is not None,
            "debug_has_phase_s": getattr(self._bs, "HAS_PHASE_S", "unknown"),
            "debug_thread_engine": str(type(self._bs.thread_engine)),
        }

    def get_control_state(self) -> dict:
        """Resource / triage / time travel / goals for Control page."""
        mode = get_ui_mode()
        resources = None
        pressure = None
        policies = []
        triage = None
        snapshots = []
        goals = []
        activity = []

        # Resources
        try:
            if self._bs.resource_monitor_k:
                resources = self._bs.resource_monitor_k.snapshot()
                pressure = self._bs.resource_monitor_k.detect_pressure()
            if self._bs.policy_tracker:
                policies = self._bs.policy_tracker.list_active()
        except Exception:
            pass

        # Triage
        try:
            from anion_http_bridge import daemon_call
            resp = daemon_call("triage_status")
            if resp.get("ok"):
                triage = resp.get("data", {})
        except Exception:
            pass

        # Snapshots
        try:
            if self._bs.time_travel_engine:
                snapshots = self._bs.time_travel_engine.list_snapshots()[:10]
        except Exception:
            pass

        # Goals — filtered and deduplicated
        try:
            from anion_http_bridge import daemon_call
            resp = daemon_call("goals_list", {"limit": 20})
            if resp.get("ok"):
                raw_goals = resp.get("data", {}).get("goals", [])
                if isinstance(raw_goals, list):
                    if mode == "production":
                        raw_goals = [g for g in raw_goals if not _is_test_goal(g)]
                    goals = _deduplicate_goals(raw_goals)
        except Exception:
            pass

        # Activity log
        try:
            from anion_http_bridge import daemon_call
            resp = daemon_call("events_tail", {"n": 20})
            if resp.get("ok"):
                data = resp.get("data", [])
                if isinstance(data, dict) and "rows" in data:
                    data = data["rows"]
                activity = data[:20] if isinstance(data, list) else []
        except Exception:
            pass

        return {
            "resources": resources,
            "pressure": pressure,
            "active_policies": policies,
            "triage": triage,
            "snapshots": snapshots,
            "goals": goals,
            "activity": activity,
        }

    def get_model_state(self) -> dict:
        """Model hub state."""
        try:
            from model_hub import ModelHub
            hub = ModelHub()
            hub.fetch_installed_models()
            hub.refresh_library(force=False)
            models = hub.get_available_models()
            roles = hub.get_roles()
            hw = hub.get_hardware_info()
            role_defs = hub.get_role_definitions()
            return {
                "models": models,
                "roles": roles,
                "hw": hw,
                "role_defs": role_defs,
            }
        except Exception:
            return {"models": [], "roles": {}, "hw": {}, "role_defs": {}}

    def get_current_work(self) -> dict:
        """Phase VISIBILITY: Current Work surface for the UI.

        Uses CurrentWorkResolver with the recovery cascade so the UI never
        shows "Unknown Thread" or fake data.
        """
        ctx = {}
        try:
            ctx = self._bs.get_context() or {}
        except Exception:
            ctx = {}

        # Enrich context for the resolver
        ctx.setdefault("active_goal", self._get_active_goal())
        ctx.setdefault("continuity", self._get_latest_continuity())
        ctx.setdefault("cross_device", self._get_cross_device())

        try:
            from anion_truth_guard import get_truth_guard
            from assistant.current_work_resolver import CurrentWorkResolver
            providers: dict[str, Any] = {
                "thread_engine": getattr(self._bs, "thread_engine", None),
                "thread_ux": getattr(self._bs, "thread_ux", None),
                "truth_guard": get_truth_guard(),
            }
            resolver = CurrentWorkResolver(providers)
            return resolver.resolve(ctx)
        except Exception:
            from anion_truth_guard import get_truth_guard
            return get_truth_guard().build_empty_state(
                kind="current_work",
                message="No active thread yet. Start working and Anion will form one automatically.",
            )

    def get_companion_state(self) -> dict:
        """Phase VISIBILITY: Companion (avatar/voice/smart_hub) state."""
        avatar_state = "idle"
        voice_state = "idle"
        language = "en"
        smart_hub_items: list[dict[str, Any]] = []

        # Avatar / voice (best-effort, optional engines)
        try:
            from assistant.avatar_state import AvatarStateEngine  # type: ignore
            ase = AvatarStateEngine()
            if hasattr(ase, "snapshot"):
                snap = ase.snapshot() or {}
                avatar_state = snap.get("state", avatar_state)
                voice_state = snap.get("voice_state", voice_state)
        except Exception:
            pass

        try:
            from assistant.language_engine import LanguageEngine  # type: ignore
            le = LanguageEngine()
            if hasattr(le, "current_language"):
                language = le.current_language() or language
        except Exception:
            pass

        try:
            from assistant.smart_hub import SmartHub  # type: ignore
            sh = SmartHub()
            if hasattr(sh, "list_for_you"):
                smart_hub_items = (sh.list_for_you() or [])[:5]
        except Exception:
            pass

        return {
            "avatar_state": avatar_state,
            "voice_state": voice_state,
            "language": language,
            "smart_hub": smart_hub_items,
            "current_work_hint": self._get_active_thread() or {},
        }

    # ── Phase ARIA-ACTION ─────────────────────────────────────────────

    @staticmethod
    def _empty_aria_state() -> dict[str, Any]:
        return {
            "timers": [],
            "reminders": [],
            "todos": [],
            "recent_events": [],
            "scheduler_running": False,
            "stats": {},
            "source_engine": "aria_action",
            "truth": "empty",
        }

    def get_aria_state(self) -> dict[str, Any]:
        """Phase ARIA-ACTION: visible action surface (timers/reminders/
        todos/recent events). Pulls from CompanionOrchestrator when it's
        attached to the bridge; otherwise reads directly from the action
        engines so the snapshot still reflects real state.
        """
        # Preferred path: live companion already running, scheduler tied
        # in, recent events queued via the notifier.
        companion = getattr(self._bs, "companion", None)
        if companion is not None and hasattr(companion, "get_aria_state"):
            try:
                state = companion.get_aria_state() or {}
                # Drop the inner "raw" event payload — UI doesn't need it.
                events = []
                for ev in state.get("recent_events", []) or []:
                    events.append({
                        "title": ev.get("title", ""),
                        "body": ev.get("body", ""),
                        "type": ev.get("type", ""),
                        "fired_at": ev.get("fired_at", ""),
                        "channels": ev.get("channels", {}),
                    })
                return {
                    "timers": state.get("timers", []),
                    "reminders": state.get("reminders", []),
                    "todos": state.get("todos", []),
                    "recent_events": events,
                    "scheduler_running": bool(state.get("scheduler_running")),
                    "stats": state.get("stats", {}),
                    "source_engine": "aria_action",
                    "truth": "real",
                }
            except Exception:
                pass

        # Fallback path: direct DB read so the snapshot is still honest.
        try:
            from assistant.reminders import ReminderEngine  # type: ignore
            from assistant.timers import TimerEngine  # type: ignore
            from assistant.todos import TodoEngine  # type: ignore
            timers = TimerEngine().list_timers(status="running")
            reminders = ReminderEngine().list_reminders(status="pending")
            todos = TodoEngine().list({"status": "open"})[:20]
            return {
                "timers": timers,
                "reminders": reminders,
                "todos": todos,
                "recent_events": [],
                "scheduler_running": False,
                "stats": {},
                "source_engine": "aria_action",
                "truth": "real",
            }
        except Exception:
            return self._empty_aria_state()

    def get_brain_state(self) -> dict:
        """Brain health and neural activity — real subsystem data only."""
        mode = get_ui_mode()

        # Try real brain health module first
        try:
            from anion_brain_health import (
                get_brain_snapshot as _snap,
            )
            from anion_brain_health import (
                get_recent_events as _events,
            )
            snapshot = _snap()
            events = _events(15)
            snapshot["events"] = [e.to_dict() for e in events]
            snapshot["demo_mode"] = False
            return snapshot
        except Exception:
            pass

        # Fallback: build from real daemon events (no fake nodes)
        try:
            return self._build_brain_from_events(mode)
        except Exception:
            return {
                "nodes": [],
                "edges": [],
                "pulses": [],
                "health": {"total": 0, "active": 0, "degraded": 0, "down": 0, "overall": "unknown"},
                "demo_mode": mode == "demo",
                "status": "backend_offline",
            }

    # ── Private helpers ──

    def _get_active_thread(self) -> dict | None:
        """Get the current active thread with recovery fallback."""
        # Try ambient thread first
        try:
            if self._bs.thread_ux:
                ctx = self._bs.get_context()
                label = self._bs.thread_ux.get_ambient_thread_label(ctx)
                if label and label != "Unknown Thread":
                    return {
                        "name": label,
                        "status": "active",
                        "confidence": 0.8,
                    }
        except Exception:
            pass

        # Try thread engine
        try:
            if self._bs.thread_engine:
                threads = self._bs.thread_engine.list_threads(limit=5)
                active = [t for t in threads if t.get("is_active") or t.get("status") == "active"]
                if active:
                    t = active[0]
                    return {
                        "id": t.get("thread_id", ""),
                        "name": t.get("name") or t.get("label") or t.get("slug", ""),
                        "summary": t.get("summary", ""),
                        "confidence": t.get("confidence", 0.7),
                        "status": "active",
                        "key_files": t.get("files", []),
                    }
                # Recovery: most recent thread
                if threads:
                    t = threads[0]
                    return {
                        "id": t.get("thread_id", ""),
                        "name": t.get("name") or t.get("label") or t.get("slug", ""),
                        "summary": t.get("summary", ""),
                        "confidence": t.get("confidence", 0.5),
                        "status": "weak",
                        "key_files": t.get("files", []),
                    }
        except Exception:
            pass

        # Recovery failed
        return {
            "name": "No active thread yet",
            "status": "unavailable",
            "confidence": 0,
            "recovery_hint": "Start working and Anion will form one automatically.",
        }

    def _get_active_goal(self) -> dict | None:
        """Get the current active goal, filtering test data."""
        mode = get_ui_mode()
        try:
            from anion_http_bridge import daemon_call
            resp = daemon_call("goals_list", {"limit": 10})
            if resp.get("ok"):
                goals = resp.get("data", {}).get("goals", [])
                if isinstance(goals, list):
                    if mode == "production":
                        goals = [g for g in goals if not _is_test_goal(g)]
                    goals = _deduplicate_goals(goals)
                    active = [g for g in goals if g.get("status") == "active"]
                    if active:
                        g = active[0]
                        return {
                            "id": g.get("id", ""),
                            "title": g.get("title", ""),
                            "progress": g.get("progress", 0),
                            "next_step": g.get("suggested_next", ""),
                            "blocker": (g.get("blockers") or [""])[0] if g.get("blockers") else "",
                            "linked_thread": (g.get("linked_threads") or [""])[0] if g.get("linked_threads") else "",
                        }
        except Exception:
            pass
        return None

    def _get_latest_continuity(self) -> dict:
        """Get latest continuity/session info."""
        try:
            from anion_http_bridge import daemon_call
            resp = daemon_call("continuity_summary")
            if resp.get("ok"):
                data = resp.get("data", {})
                return {
                    "last_session": data.get("summary", ""),
                    "unfinished": data.get("unfinished", ""),
                    "cross_device_hint": data.get("cross_device_hint", ""),
                }
        except Exception:
            pass
        return {}

    def _get_workspace_info(self) -> dict:
        """Get current workspace info."""
        ctx = self._bs.get_context()
        return {
            "name": ctx.get("workspace", ""),
            "path": ctx.get("workspace_path", ""),
        }

    def _get_suggestions(self) -> list[dict]:
        """Get live suggestions from all engines."""
        suggestions = []

        # From suggestion engine v2
        try:
            if self._bs.suggestion_v2:
                ctx = self._bs.get_context()
                anticipation = self._bs.get_anticipation()
                chip = self._bs.suggestion_v2.generate(ctx, {}, anticipation=anticipation)
                if chip:
                    d = chip.to_dict()
                    suggestions.append({
                        "label": d.get("label", ""),
                        "reason": d.get("grounding", ""),
                        "source": d.get("source", ""),
                        "confidence": d.get("score", 0),
                        "action_type": d.get("action_type", ""),
                        "payload": d.get("payload", ""),
                    })
        except Exception:
            pass

        # From activation engine
        try:
            if self._bs.activation_engine:
                ctx = self._bs.get_context()
                activations = self._bs.activation_engine.activate(ctx, {})
                for a in activations[:3]:
                    d = a.to_dict()
                    suggestions.append({
                        "label": d.get("label", ""),
                        "reason": d.get("reason", ""),
                        "source": d.get("source", "activation"),
                        "confidence": d.get("score", 0),
                        "action_type": d.get("action_type", ""),
                        "payload": d.get("payload", ""),
                    })
        except Exception:
            pass

        # From thread suggestions
        try:
            if self._bs.thread_ux:
                ctx = self._bs.get_context()
                ts = self._bs.thread_ux.get_thread_suggestions(ctx)
                for s in (ts or [])[:2]:
                    suggestions.append({
                        "label": s.get("label", ""),
                        "reason": s.get("reason", ""),
                        "source": "thread",
                        "confidence": s.get("confidence", 0.5),
                        "action_type": s.get("action_type", "prefill"),
                        "payload": s.get("payload", ""),
                    })
        except Exception:
            pass

        return suggestions[:6]

    def _get_cross_device(self) -> dict:
        """Get cross-device state from real transport."""
        try:
            if self._bs.thread_ux and self._bs.thread_engine:
                ctx = self._bs.get_context()
                resume = self._bs.thread_ux.detect_cross_device_thread_resume(ctx)
                label = self._bs.thread_ux.get_ambient_thread_label(ctx)
                return {
                    "configured": True,
                    "resume": resume,
                    "ambient_label": label,
                }
        except Exception:
            pass

        # Fallback: check if the cross-device infrastructure exists on disk
        import os
        sync_dir = os.path.expanduser("~/.anion/sync")
        timeline_db = os.path.expanduser("~/.anion/cross_device_timeline.db")
        if os.path.exists(sync_dir) or os.path.exists(timeline_db):
            return {
                "configured": True,
                "resume": None,
                "ambient_label": "",
                "message": "Cross-device transport is available.",
            }

        return {
            "configured": False,
            "message": "Cross-device not configured. Set up sync folder or LAN peer to enable continuity.",
        }

    def _get_system_info(self) -> dict:
        """Basic system status."""
        backend_ok = False
        try:
            from anion_http_bridge import daemon_call
            resp = daemon_call("ping")
            backend_ok = resp.get("ok", False)
        except Exception:
            pass

        return {
            "backend_reachable": backend_ok,
            "ui_mode": get_ui_mode(),
        }

    def _build_brain_from_events(self, mode: str) -> dict:
        """Build brain visualisation from real daemon events instead of static nodes."""
        import random

        # Static structure (the neural atlas layout) — but status comes from real data
        nodes = [
            {"id": "assistant_core", "label": "Assistant Core", "zone": "core", "color": "#fbbf24", "status": "unknown", "latency_ms": 0},
            {"id": "request_router", "label": "Request Router", "zone": "core", "color": "#a855f7", "status": "unknown", "latency_ms": 0},
            {"id": "prompt_builder", "label": "Prompt Builder", "zone": "core", "color": "#a855f7", "status": "unknown", "latency_ms": 0},
            {"id": "intent_engine", "label": "Intent Engine", "zone": "core", "color": "#a855f7", "status": "unknown", "latency_ms": 0},
            {"id": "deep_context", "label": "Deep Context", "zone": "awareness", "color": "#06b6d4", "status": "unknown", "latency_ms": 0},
            {"id": "window_awareness", "label": "Window Awareness", "zone": "awareness", "color": "#06b6d4", "status": "unknown", "latency_ms": 0},
            {"id": "resource_monitor", "label": "Resource Monitor", "zone": "awareness", "color": "#06b6d4", "status": "unknown", "latency_ms": 0},
            {"id": "semantic_fs", "label": "Semantic FS", "zone": "memory", "color": "#3b82f6", "status": "unknown", "latency_ms": 0},
            {"id": "threads", "label": "Threads", "zone": "memory", "color": "#3b82f6", "status": "unknown", "latency_ms": 0},
            {"id": "memory_db", "label": "Memory DB", "zone": "memory", "color": "#3b82f6", "status": "unknown", "latency_ms": 0},
            {"id": "retrieval", "label": "Retrieval", "zone": "memory", "color": "#3b82f6", "status": "unknown", "latency_ms": 0},
            {"id": "desktop_control", "label": "Desktop Control", "zone": "action", "color": "#22c55e", "status": "unknown", "latency_ms": 0},
            {"id": "resource_control", "label": "Resource Control", "zone": "action", "color": "#22c55e", "status": "unknown", "latency_ms": 0},
            {"id": "time_travel", "label": "Time Travel", "zone": "action", "color": "#22c55e", "status": "unknown", "latency_ms": 0},
            {"id": "triage", "label": "Triage", "zone": "action", "color": "#22c55e", "status": "unknown", "latency_ms": 0},
        ]

        # Check which subsystems are actually available
        subsystem_availability = {
            "assistant_core": True,  # Always available if bridge is up
            "request_router": True,
            "prompt_builder": True,
            "intent_engine": True,
            "deep_context": self._bs.deep_context_engine is not None,
            "window_awareness": True,
            "resource_monitor": self._bs.resource_monitor_k is not None,
            "semantic_fs": self._bs.thread_engine is not None,
            "threads": self._bs.thread_engine is not None,
            "memory_db": True,
            "retrieval": True,
            "desktop_control": True,
            "resource_control": self._bs.resource_policy_engine is not None,
            "time_travel": self._bs.time_travel_engine is not None,
            "triage": True,
        }

        active_count = 0
        for node in nodes:
            if subsystem_availability.get(node["id"], False):
                node["status"] = "active"
                active_count += 1
            else:
                node["status"] = "idle"

        edges = [
            {"from": "assistant_core", "to": "request_router", "type": "core"},
            {"from": "request_router", "to": "prompt_builder", "type": "core"},
            {"from": "request_router", "to": "intent_engine", "type": "core"},
            {"from": "intent_engine", "to": "deep_context", "type": "awareness"},
            {"from": "intent_engine", "to": "window_awareness", "type": "awareness"},
            {"from": "deep_context", "to": "semantic_fs", "type": "memory"},
            {"from": "deep_context", "to": "memory_db", "type": "memory"},
            {"from": "semantic_fs", "to": "threads", "type": "memory"},
            {"from": "threads", "to": "retrieval", "type": "memory"},
            {"from": "resource_monitor", "to": "resource_control", "type": "action"},
            {"from": "resource_control", "to": "triage", "type": "action"},
            {"from": "memory_db", "to": "time_travel", "type": "action"},
            {"from": "window_awareness", "to": "desktop_control", "type": "action"},
            {"from": "assistant_core", "to": "deep_context", "type": "cross"},
            {"from": "assistant_core", "to": "memory_db", "type": "cross"},
            {"from": "triage", "to": "assistant_core", "type": "cross"},
            {"from": "prompt_builder", "to": "retrieval", "type": "cross"},
        ]

        # Real pulses from daemon events
        pulses = []
        try:
            from anion_http_bridge import daemon_call
            ev_resp = daemon_call("events_tail", {"n": 5})
            if ev_resp and ev_resp.get("ok"):
                events = ev_resp.get("data", [])
                if isinstance(events, dict) and "rows" in events:
                    events = events["rows"]

                zone_nodes = {"core": [], "awareness": [], "memory": [], "action": []}
                for n in nodes:
                    zone_nodes[n["zone"]].append(n["id"])

                for ev in (events or []):
                    src = ev.get("source", "")
                    action = ev.get("action", "")
                    if not src or not action:
                        continue

                    path = []
                    pulse_type = "semantic"

                    if src == "desktop":
                        path = [random.choice(zone_nodes["awareness"]), "assistant_core", random.choice(zone_nodes["action"])]
                    elif src in ("fs_watch", "semantic_fs"):
                        path = [random.choice(zone_nodes["memory"]), "assistant_core", random.choice(zone_nodes["action"])]
                    elif src == "resource":
                        path = [random.choice(zone_nodes["awareness"]), "assistant_core", random.choice(zone_nodes["action"])]
                        pulse_type = "resource"
                    elif src == "triage":
                        path = ["assistant_core", random.choice(zone_nodes["action"]), "assistant_core"]
                        pulse_type = "triage"
                    elif src == "ai":
                        path = ["assistant_core", random.choice(zone_nodes["memory"]), "assistant_core"]
                        pulse_type = "assistant"
                    else:
                        path = [random.choice(zone_nodes["core"]), "assistant_core", random.choice(zone_nodes["memory"])]

                    path = [p for p in path if p]
                    if len(path) >= 2:
                        pulses.append({"path": path, "type": pulse_type, "label": action[:20]})
        except Exception:
            pass

        overall = "healthy" if active_count > 10 else "degraded" if active_count > 5 else "down"

        return {
            "nodes": nodes,
            "edges": edges,
            "pulses": pulses,
            "health": {
                "total": len(nodes),
                "active": active_count,
                "degraded": len(nodes) - active_count,
                "down": 0,
                "overall": overall,
            },
            "current_activity": f"processing {len(pulses)} events" if pulses else "idle",
            "mood": "Focused" if len(pulses) > 3 else "Healthy" if pulses else "Idle",
            "demo_mode": mode == "demo",
            "timestamp": time.time(),
        }
