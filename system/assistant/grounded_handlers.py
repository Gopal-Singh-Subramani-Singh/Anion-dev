#!/usr/bin/env python3
"""
assistant/grounded_handlers.py — Phase F: Deterministic Grounded Handlers

Handles system-state questions by pulling real data from awareness,
continuity, event log, and memory — never generating speculative answers.

Handlers:
  1. Recent changed files
  2. Current active context
  3. Resource state
  4. Continuity / past work
  5. Repeated errors / problems

Each handler returns a structured dict with:
  - text: the composed response
  - refs: source references
  - confidence: how much data was available
  - has_offer: whether the response includes a follow-up offer

If data is insufficient, returns a grounded unavailability statement
instead of None — per Phase F fallback policy.
"""

import json
import logging
import os
from typing import Any, Dict, List, Optional

logger = logging.getLogger("anion-grounded")


class GroundedHandlers:
    """Deterministic handlers for system-state queries.

    All handlers follow the same contract:
      Input:  context dict, memory dict, continuity dict
      Output: {"text": str, "refs": list, "confidence": float, "has_offer": bool}
              or None only if the handler is not applicable
    """

    def __init__(self, event_logger=None, awareness=None, continuity_engine=None):
        self._event_logger = event_logger
        self._awareness = awareness
        self._continuity = continuity_engine

    # ── 1. Recent Changed Files ─────────────────────────────────────────────

    def handle_changed_files(
        self, context: Dict, memory: Dict,
        continuity: Optional[Dict] = None,
    ) -> Dict[str, Any]:
        """Answer questions about recently changed/edited files."""
        files = []
        refs = []

        # Source 1: Awareness recent files
        recent = context.get("recent_files") or []
        for f in recent:
            if isinstance(f, dict):
                path = f.get("path", "")
            else:
                path = str(f)
            if path and path not in files:
                files.append(path)
        if recent:
            refs.append("awareness_recent_files")

        # Source 2: Event log file events
        if self._event_logger:
            try:
                events = self._event_logger.events_tail(
                    n=50, source="system", contains="fs.", exclude_telemetry=True
                )
                for ev in events:
                    meta_raw = ev.get("metadata", "{}")
                    if isinstance(meta_raw, str):
                        try:
                            meta = json.loads(meta_raw)
                        except Exception:
                            continue
                    else:
                        meta = meta_raw or {}
                    path = meta.get("path", "")
                    if path and path not in files:
                        files.append(path)
                if events:
                    refs.append("event_log_fs_events")
            except Exception:
                pass

        # Source 3: Continuity recent files from patterns
        if continuity and continuity.get("patterns"):
            for p in continuity["patterns"]:
                if "edits" in p.lower() or "frequently" in p.lower():
                    refs.append("continuity_patterns")
                    break

        if not files:
            return {
                "text": "I don't have recent file-change data available from this session right now.",
                "refs": [],
                "confidence": 0.0,
                "has_offer": False,
            }

        # Build response
        basenames = [os.path.basename(f) for f in files[:8]]
        most_returned = context.get("most_returned_file", "")
        most_short = os.path.basename(most_returned) if most_returned else ""

        from assistant.response_composer import compose_grounded_response

        observation = f"Recently changed files in this session: {', '.join(f'`{b}`' for b in basenames)}"

        interpretation = None
        if most_short and most_short in basenames:
            interpretation = f"You've returned to `{most_short}` the most"

        offer = "Want a quick summary of what changed?"

        return {
            "text": compose_grounded_response(observation, interpretation, offer),
            "refs": refs,
            "confidence": min(1.0, len(files) * 0.15 + 0.3),
            "has_offer": True,
        }

    # ── 2. Current Active Context ───────────────────────────────────────────

    def handle_active_context(
        self, context: Dict, memory: Dict,
        continuity: Optional[Dict] = None,
    ) -> Dict[str, Any]:
        """Answer questions about current workspace, app, file."""
        parts = []
        refs = []

        workspace = context.get("workspace") or context.get("workspace_name", "")
        active_window = context.get("active_window") or context.get("active_app", "")
        active_title = context.get("active_window_title", "")
        session_min = context.get("session_duration_minutes", 0)

        if workspace:
            parts.append(f"workspace `{workspace}`")
            refs.append("workspace_state")

        if active_window:
            if active_title and active_title != active_window:
                parts.append(f"focused on {active_window} ({active_title[:60]})")
            else:
                parts.append(f"focused on {active_window}")
            refs.append("awareness_window")

        recent = context.get("recent_files") or []
        if recent:
            names = []
            for f in recent[:3]:
                path = f.get("path", f) if isinstance(f, dict) else str(f)
                if path:
                    names.append(os.path.basename(path))
            if names:
                parts.append(f"recent files: {', '.join(f'`{n}`' for n in names)}")
                refs.append("awareness_files")

        if not parts:
            return {
                "text": "I don't have active context data available right now.",
                "refs": [],
                "confidence": 0.0,
                "has_offer": False,
            }

        from assistant.response_composer import compose_grounded_response

        observation = "You're currently in " + ", ".join(parts) + "."
        interpretation = None
        if session_min and session_min > 60:
            hours = session_min / 60
            interpretation = f"You've been at it for {hours:.0f}+ hours"

        return {
            "text": compose_grounded_response(observation, interpretation),
            "refs": refs,
            "confidence": min(1.0, len(parts) * 0.25 + 0.2),
            "has_offer": False,
        }

    # ── 3. Resource State ───────────────────────────────────────────────────

    def handle_resource_state(
        self, context: Dict, memory: Dict,
        continuity: Optional[Dict] = None,
    ) -> Dict[str, Any]:
        """Answer questions about CPU, RAM, and resource usage."""
        cpu = context.get("cpu_percent")
        ram = context.get("ram_percent")
        active_window = context.get("active_window", "")
        refs = []

        if cpu is None and ram is None:
            # Try system_metrics fallback
            metrics = context.get("system_metrics", {})
            if metrics:
                cpu = metrics.get("cpu")
                ram = metrics.get("ram")

        if cpu is None and ram is None:
            return {
                "text": "I don't have system resource data available right now.",
                "refs": [],
                "confidence": 0.0,
                "has_offer": False,
            }

        refs.append("awareness_resources")
        from assistant.response_composer import compose_grounded_response

        parts = []
        if cpu is not None:
            parts.append(f"CPU is at {cpu:.0f}%" if isinstance(cpu, (int, float)) else f"CPU: {cpu}")
        if ram is not None:
            parts.append(f"RAM is at {ram:.0f}%" if isinstance(ram, (int, float)) else f"RAM: {ram}")

        observation = " and ".join(parts) + "."

        interpretation = None
        if isinstance(cpu, (int, float)) and cpu > 80:
            if active_window:
                interpretation = f"This spike is happening while you're in {active_window}"
            else:
                interpretation = "CPU is elevated — a heavy process may be running"

        offer = None
        if isinstance(cpu, (int, float)) and cpu > 70:
            offer = "Want me to check what's consuming resources?"

        return {
            "text": compose_grounded_response(observation, interpretation, offer),
            "refs": refs,
            "confidence": 0.9,
            "has_offer": offer is not None,
        }

    # ── 4. Continuity / Past Work ───────────────────────────────────────────

    def handle_continuity(
        self, sub_type: str, context: Dict, memory: Dict,
        continuity: Optional[Dict] = None,
    ) -> Optional[Dict[str, Any]]:
        """Answer questions about past work, unfinished items, session history."""
        refs = []

        last_summary = ""
        patterns = []
        memories = []

        if continuity:
            last_summary = continuity.get("last_session_summary", "")
            patterns = continuity.get("patterns", [])
            memories = continuity.get("relevant_memories", [])

        # Also check memory dict for continuity
        mem_continuity = memory.get("continuity_context") or {}
        if not last_summary:
            last_summary = mem_continuity.get("last_session_summary", "")
        if not patterns:
            patterns = mem_continuity.get("patterns", [])

        if not last_summary and not patterns and not memories:
            return {
                "text": "I don't have session history available right now. This might be your first session, or memory data hasn't been stored yet.",
                "refs": [],
                "confidence": 0.0,
                "has_offer": False,
            }

        from assistant.response_composer import compose_grounded_response

        if sub_type == "continuity_resume":
            return self._handle_resume(last_summary, patterns, memories, context, refs)
        else:
            return self._handle_past_work(last_summary, patterns, memories, context, refs)

    def _handle_resume(
        self, summary: str, patterns: List, memories: List,
        context: Dict, refs: List,
    ) -> Dict[str, Any]:
        """Handle 'continue where I left off' style queries."""
        from assistant.response_composer import compose_grounded_response

        if summary:
            refs.append("continuity_summary")
            # Extract first 2 bullet points
            lines = [l.strip().lstrip("•- ").strip() for l in summary.split("\n") if l.strip()]
            unfinished = ""
            for line in lines:
                lower = line.lower()
                if any(w in lower for w in ["unfinish", "error", "not finish", "failing", "stuck"]):
                    unfinished = line
                    break

            if unfinished:
                observation = f"Last session had unfinished work: {unfinished.rstrip('.')}"
                offer = "Want to pick up there?"
            else:
                work = lines[0] if lines else "your previous session"
                observation = f"Last session: {work.rstrip('.')}"
                offer = "Want to continue from here?"
        elif patterns:
            refs.append("behavioral_patterns")
            observation = patterns[0]
            offer = "Want to resume?"
        else:
            observation = "I have some session memory but no clear resume point"
            offer = None

        # Add current context match
        interpretation = None
        workspace = context.get("workspace", "")
        most_file = context.get("most_returned_file", "")
        if most_file:
            short = os.path.basename(most_file)
            interpretation = f"You're currently working around `{short}`"

        return {
            "text": compose_grounded_response(observation, interpretation, offer),
            "refs": refs,
            "confidence": 0.8 if summary else 0.5,
            "has_offer": True,
        }

    def _handle_past_work(
        self, summary: str, patterns: List, memories: List,
        context: Dict, refs: List,
    ) -> Dict[str, Any]:
        """Handle 'what was I doing' style queries."""
        from assistant.response_composer import compose_grounded_response

        if summary:
            refs.append("continuity_summary")
            lines = [l.strip().lstrip("•- ").strip() for l in summary.split("\n") if l.strip()]
            condensed = ". ".join(lines[:3])
            observation = f"Last session: {condensed}"
        elif patterns:
            refs.append("behavioral_patterns")
            observation = "Recent patterns: " + "; ".join(patterns[:3])
        elif memories:
            refs.append("retrieved_memories")
            texts = [m.get("text", "")[:80] for m in memories[:2] if m.get("text")]
            observation = "From memory: " + "; ".join(texts) if texts else "Limited memory available"
        else:
            observation = "I don't have detailed history for that period"

        return {
            "text": compose_grounded_response(observation),
            "refs": refs,
            "confidence": 0.7 if summary else 0.4,
            "has_offer": False,
        }

    # ── 5. Repeated Errors / Problems ───────────────────────────────────────

    def handle_repeated_errors(
        self, context: Dict, memory: Dict,
        continuity: Optional[Dict] = None,
    ) -> Dict[str, Any]:
        """Answer questions about recent errors and failures."""
        errors = []
        refs = []

        # Source 1: Event log error events
        if self._event_logger:
            try:
                events = self._event_logger.events_tail(
                    n=100, source="system", contains="error", exclude_telemetry=True
                )
                for ev in events:
                    meta_raw = ev.get("metadata", "{}")
                    if isinstance(meta_raw, str):
                        try:
                            meta = json.loads(meta_raw)
                        except Exception:
                            continue
                    else:
                        meta = meta_raw or {}
                    err = meta.get("error", "") or meta.get("stderr", "") or meta.get("message", "")
                    if err and str(err)[:80] not in [e[:80] for e in errors]:
                        errors.append(str(err)[:120])
                if events:
                    refs.append("event_log_errors")
            except Exception:
                pass

        # Source 2: Continuity summaries mentioning errors
        if continuity:
            summary = continuity.get("last_session_summary", "")
            if summary:
                for line in summary.split("\n"):
                    lower = line.lower()
                    if any(w in lower for w in ["error", "failing", "fail", "exception", "traceback"]):
                        clean = line.strip().lstrip("•- ").strip()
                        if clean and clean not in errors:
                            errors.append(clean)
                            refs.append("continuity_errors")

        if not errors:
            return {
                "text": "No recent errors or failures found in this session.",
                "refs": [],
                "confidence": 0.6,
                "has_offer": False,
            }

        from assistant.response_composer import compose_grounded_response

        if len(errors) == 1:
            observation = f"Found one recent error: {errors[0]}"
        else:
            error_list = "; ".join(errors[:4])
            observation = f"Found {len(errors)} recent error(s): {error_list}"

        offer = "Want me to look into any of these?"

        return {
            "text": compose_grounded_response(observation, offer=offer),
            "refs": refs,
            "confidence": min(1.0, len(errors) * 0.2 + 0.3),
            "has_offer": True,
        }

    # ── 6. Desktop State (Phase G) ──────────────────────────────────────────

    def handle_desktop_state(
        self, context: Dict, memory: Dict,
        continuity: Optional[Dict] = None,
    ) -> Dict[str, Any]:
        """Answer questions about open windows, workspaces, and desktop layout."""
        desktop = context.get("desktop", {})
        refs = []

        window_count = desktop.get("desktop_window_count", 0)
        workspace_count = desktop.get("desktop_workspace_count", 0)
        focused_ws = desktop.get("desktop_focused_workspace", "")
        focused_app = desktop.get("desktop_focused_window_app", "")
        active_apps = desktop.get("desktop_active_apps", [])
        ws_names = desktop.get("desktop_workspace_names", [])
        available = desktop.get("desktop_available", False)

        if not available or (window_count == 0 and not active_apps):
            return {
                "text": "I don't have desktop state data available right now.",
                "refs": [],
                "confidence": 0.0,
                "has_offer": False,
            }

        refs.append("desktop_state")

        from assistant.response_composer import compose_grounded_response

        parts = []
        if window_count:
            parts.append(f"{window_count} window(s) across {workspace_count} workspace(s)")
        if focused_ws:
            parts.append(f"focused on workspace {focused_ws}")
        if focused_app:
            parts.append(f"current app: {focused_app}")

        observation = "Desktop: " + ", ".join(parts) + "."

        interpretation = None
        if active_apps:
            app_list = ", ".join(active_apps[:5])
            interpretation = f"Open apps: {app_list}"

        offer = None
        if window_count > 5:
            offer = "Want me to organize your windows?"

        return {
            "text": compose_grounded_response(observation, interpretation, offer),
            "refs": refs,
            "confidence": 0.9,
            "has_offer": offer is not None,
        }
