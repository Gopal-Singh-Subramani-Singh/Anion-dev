#!/usr/bin/env python3
"""
assistant/activation.py — Phase R: Feature Activation Engine

PURPOSE: Make features actually show up at the right moment.

Activation Types:
  - debug_flow  — user is stuck debugging (repeated file + errors)
  - stuck       — long session with no progress
  - resume      — returning to a workspace with unfinished work
  - terminal    — editing code but tests haven't run
  - cross_device — same file on another device
  - workspace_switch — user typically switches workspace at this point
  - memory_inline — user hit this problem before

RULE: Only activate when something meaningful is happening.
"""

import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

logger = logging.getLogger("anion-activation")


@dataclass
class Activation:
    """A feature activation decision."""
    feature: str
    confidence: float
    trigger: str
    payload: Dict[str, Any] = field(default_factory=dict)
    timestamp: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "active_feature": self.feature,
            "confidence": self.confidence,
            "trigger": self.trigger,
            "payload": self.payload,
            "timestamp": self.timestamp,
        }


MIN_ACTIVATION_CONFIDENCE = 0.5
ACTIVATION_COOLDOWN_SEC = 60.0
DEBUG_FILE_REPEAT_COUNT = 3
STUCK_MIN_SESSION_MINUTES = 30
STUCK_MIN_SWITCHES = 6
TERMINAL_CODE_EXTENSIONS = frozenset({
    ".py", ".rs", ".js", ".ts", ".c", ".cpp", ".go", ".java", ".rb",
})


class ActivationEngine:
    """Feature Activation Engine — makes features surface at the right moment."""

    def __init__(self):
        self._last_activations: Dict[str, float] = {}
        self._active: List[Activation] = []

    @property
    def active_features(self) -> List[Activation]:
        return list(self._active)

    def activate(
        self,
        context: Dict[str, Any],
        memory: Dict[str, Any],
        insight: Any = None,
        anticipation: Optional[Dict] = None,
        continuity: Optional[Dict] = None,
    ) -> List[Activation]:
        now = time.time()
        candidates: List[Activation] = []

        for check_fn in [
            self._check_debug_flow,
            self._check_stuck,
            self._check_resume,
            self._check_terminal,
            self._check_cross_device,
            self._check_workspace_switch,
            self._check_memory_inline,
        ]:
            try:
                act = check_fn(context, memory, insight, anticipation, continuity, now)
                if act and act.confidence >= MIN_ACTIVATION_CONFIDENCE:
                    candidates.append(act)
            except Exception as e:
                logger.debug("Activation check failed: %s", e)

        active = []
        for a in candidates:
            last_time = self._last_activations.get(a.feature, 0)
            if (now - last_time) >= ACTIVATION_COOLDOWN_SEC:
                a.timestamp = now
                active.append(a)
                self._last_activations[a.feature] = now

        active.sort(key=lambda a: a.confidence, reverse=True)
        self._active = active

        if active:
            logger.info("ACTIVATION active=%s",
                ", ".join(f"{a.feature}({a.confidence:.2f})" for a in active))
        return active

    def get_top_activation(self) -> Optional[Activation]:
        return self._active[0] if self._active else None

    def _check_debug_flow(self, ctx, mem, insight, antic, cont, now):
        signals, confidence = [], 0.0
        most_returned = ctx.get("most_returned_file", "")
        file_counts = ctx.get("file_access_counts", {})
        if not file_counts:
            recent = ctx.get("recent_files") or []
            counts = {}
            for f in recent:
                path = f.get("path", f) if isinstance(f, dict) else str(f)
                if path:
                    counts[path] = counts.get(path, 0) + 1
            file_counts = counts

        top_file = most_returned
        if file_counts:
            top_file_path = max(file_counts, key=file_counts.get)
            if file_counts[top_file_path] >= DEBUG_FILE_REPEAT_COUNT:
                top_file = top_file_path
                signals.append("repeated_file")
                confidence += 0.35

        has_errors = False
        if cont:
            summary = cont.get("last_session_summary", "")
            if any(w in summary.lower() for w in ["error", "failing", "traceback"]):
                has_errors = True
                signals.append("errors_detected")
                confidence += 0.30

        if insight and hasattr(insight, "kind") and insight.kind == "stuck_debugging":
            signals.append("insight_stuck")
            confidence += 0.20

        if confidence < MIN_ACTIVATION_CONFIDENCE or not signals:
            return None

        short = os.path.basename(top_file) if top_file else "unknown"
        return Activation("debug_flow", min(1.0, confidence),
            " + ".join(signals),
            {"file": top_file, "file_short": short, "error_detected": has_errors})

    def _check_stuck(self, ctx, mem, insight, antic, cont, now):
        signals, confidence = [], 0.0
        session_min = ctx.get("session_duration_minutes", 0)
        if session_min < STUCK_MIN_SESSION_MINUTES:
            return None
        signals.append("long_session")
        confidence += 0.25
        if not ctx.get("most_returned_file", ""):
            signals.append("no_focus_target")
            confidence += 0.15
        switch_count = ctx.get("window_switch_count", 0)
        if switch_count >= STUCK_MIN_SWITCHES:
            signals.append("high_switching")
            confidence += 0.20
        if insight and hasattr(insight, "kind") and insight.kind in ("stuck_debugging", "context_switching"):
            signals.append("insight_confirms")
            confidence += 0.15
        if confidence < MIN_ACTIVATION_CONFIDENCE:
            return None
        return Activation("stuck", min(1.0, confidence), " + ".join(signals),
            {"session_minutes": session_min, "switch_count": switch_count})

    def _check_resume(self, ctx, mem, insight, antic, cont, now):
        if not cont:
            return None
        signals, confidence = [], 0.0
        session_min = ctx.get("session_duration_minutes", 0)
        if session_min > 10:
            return None
        last_summary = cont.get("last_session_summary", "")
        if not last_summary:
            return None
        signals.append("has_continuity")
        confidence += 0.20
        workspace = ctx.get("workspace", "")
        if workspace and workspace.lower() in last_summary.lower():
            signals.append("workspace_match")
            confidence += 0.25
        most_returned = ctx.get("most_returned_file", "")
        if most_returned:
            short = os.path.basename(most_returned)
            if short.lower() in last_summary.lower():
                signals.append("file_repeat")
                confidence += 0.25
        if any(w in last_summary.lower() for w in ["unfinish", "error", "failing", "stuck"]):
            signals.append("unfinished_work")
            confidence += 0.15
        if confidence < MIN_ACTIVATION_CONFIDENCE:
            return None
        return Activation("resume", min(1.0, confidence), " + ".join(signals),
            {"workspace": workspace, "last_summary": last_summary[:200]})

    def _check_terminal(self, ctx, mem, insight, antic, cont, now):
        signals, confidence = [], 0.0
        recent_files = ctx.get("recent_files") or []
        code_files = []
        for f in recent_files:
            path = f.get("path", f) if isinstance(f, dict) else str(f)
            if path:
                ext = os.path.splitext(path)[1].lower()
                if ext in TERMINAL_CODE_EXTENSIONS:
                    code_files.append(path)
        if not code_files:
            return None
        signals.append("editing_code")
        confidence += 0.30
        active_window = (ctx.get("active_window") or "").lower()
        terminal_apps = {"terminal", "konsole", "gnome-terminal", "alacritty", "kitty"}
        if not any(app in active_window for app in terminal_apps):
            signals.append("tests_not_run")
            confidence += 0.25
        if ctx.get("session_duration_minutes", 0) >= 10:
            signals.append("mature_session")
            confidence += 0.10
        if confidence < MIN_ACTIVATION_CONFIDENCE:
            return None
        short_files = [os.path.basename(f) for f in code_files[:3]]
        return Activation("terminal", min(1.0, confidence), " + ".join(signals),
            {"code_files": short_files})

    def _check_cross_device(self, ctx, mem, insight, antic, cont, now):
        """Phase Cx: Cross-device continuity activation.

        Covers all four triggers:
          1. Resume Same Thread
          2. Device Switch Resume
          3. Cross-Device Drift/Conflict
          4. Idle Recovery
        """
        # Legacy check: mem.active_devices (Phase 9 device registry)
        devices = mem.get("active_devices") or []
        if len(devices) >= 2:
            current_file = ctx.get("most_returned_file", "")
            if current_file:
                short = os.path.basename(current_file)
                for device in devices:
                    if device.get("is_current"):
                        continue
                    for df in (device.get("open_files") or []):
                        if os.path.basename(df) == short:
                            return Activation("cross_device", 0.75, "same_file_other_device",
                                {"file": short, "other_device": device.get("name", "other device")})

        # Phase Cx: CrossDeviceEngine based detection
        try:
            from assistant.cross_device import CrossDeviceEngine
            # Get connection from continuity or context if available
            conn = None
            if cont and hasattr(cont, '_conn'):
                conn = cont._conn
            # Try mem for conn reference
            if not conn and isinstance(mem, dict) and mem.get("_conn"):
                conn = mem["_conn"]
            if not conn:
                return None

            cd = CrossDeviceEngine(conn)

            # Try thread-based resume (Triggers 1+2)
            thread_id = ctx.get("thread_id", "")
            if thread_id:
                resume = cd.detect_cross_device_resume({
                    "thread_id": thread_id,
                    "confidence": ctx.get("thread_confidence", 0.5),
                    "workspace": ctx.get("workspace", ""),
                })
                if resume:
                    return Activation(
                        "cross_device", resume["confidence"],
                        "cross_device_resume",
                        {
                            "thread_id": thread_id,
                            "device": resume["device"],
                            "time_ago": resume["time_ago"],
                            "files": resume.get("files", []),
                            "message": resume.get("message", ""),
                        }
                    )

                # Try conflict detection (Trigger 3)
                conflict = cd.detect_cross_device_conflict(thread_id)
                if conflict:
                    return Activation(
                        "cross_device", 0.70,
                        "cross_device_conflict",
                        conflict
                    )

            # Try idle recovery (Trigger 4)
            session_min = ctx.get("session_duration_minutes", 0)
            if session_min < 10:
                recovery = cd.detect_idle_recovery(ctx)
                if recovery:
                    return Activation(
                        "cross_device", recovery["confidence"],
                        "idle_recovery",
                        {
                            "thread_id": recovery["thread_id"],
                            "device": recovery["device"],
                            "time_ago": recovery["time_ago"],
                            "message": recovery.get("message", ""),
                        }
                    )
        except Exception as e:
            logger.debug("Cross-device activation check failed: %s", e)

        return None

    def _check_workspace_switch(self, ctx, mem, insight, antic, cont, now):
        if not cont:
            return None
        patterns = cont.get("patterns", [])
        workspace = ctx.get("workspace", "")
        for pattern in patterns:
            if not isinstance(pattern, str):
                continue
            if "often works in" in pattern.lower() and workspace:
                if workspace.lower() not in pattern.lower():
                    return Activation("workspace_switch", 0.60, "workspace_time_pattern",
                        {"pattern": pattern, "current_workspace": workspace})
        return None

    def _check_memory_inline(self, ctx, mem, insight, antic, cont, now):
        if not cont:
            return None
        most_returned = ctx.get("most_returned_file", "")
        if not most_returned:
            return None
        short = os.path.basename(most_returned)
        last_summary = cont.get("last_session_summary", "")
        if short.lower() in last_summary.lower():
            has_error = any(w in last_summary.lower() for w in ["error", "failing", "stuck"])
            if has_error:
                return Activation("memory_inline", 0.70, "file_match + past_error",
                    {"file": short,
                     "message": f"You hit this yesterday too — `{short}` had issues last session."})
        return None
