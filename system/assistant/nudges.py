#!/usr/bin/env python3
"""
assistant/nudges.py — Phase C: Proactive Nudge Engine

Phase A nudge types (4):
1. Long session
2. Repeated file access
3. Time-of-day workspace pattern
4. Idle too long

Phase B nudge types (3, real system signals):
5. High CPU spike
6. Long idle recovery
7. Rapid window switching

Phase C nudge types (2, cross-session memory):
8. Stuck file — returning to a file that had errors last session
9. Similar work — detecting you're doing similar work to a past session

Cooldown: minimum 30 minutes between same nudge type.
Only one nudge active at a time.
"""

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger("anion-nudge")


@dataclass
class NudgeEvent:
    """Structured nudge event for the assistant surface."""
    nudge_type: str      # long_session, repeated_file, workspace_pattern, idle_timeout,
                         # cpu_spike, idle_recovery, rapid_switching
    text: str
    confidence: float = 0.7
    timestamp: float = 0.0
    context_ref: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)


# Cooldown settings (seconds)
NUDGE_COOLDOWN_SAME = 1800   # 30 minutes between same type
NUDGE_COOLDOWN_ANY = 300     # 5 minutes between any nudge

# Thresholds
LONG_SESSION_MINUTES = 120
REPEATED_FILE_COUNT = 5
IDLE_TIMEOUT_MINUTES = 20

# Phase B thresholds
CPU_SPIKE_THRESHOLD = 85.0
IDLE_RECOVERY_MINUTES = 10   # welcome back after 10+ min idle
RAPID_SWITCH_COUNT = 6       # 6+ window switches in 30 seconds


class NudgeEngine:
    """Evaluates nudge triggers and emits structured nudge events.

    Uses existing event/context data — does not create a second telemetry system.

    Usage:
        engine = NudgeEngine(on_nudge=callback)
        engine.evaluate(context)  # Call periodically or on context changes
    """

    def __init__(
        self,
        on_nudge: Optional[Callable[[NudgeEvent], None]] = None,
        event_logger=None,
    ):
        self._on_nudge = on_nudge
        self._event_logger = event_logger

        # Cooldown tracking: nudge_type → last_fired_timestamp
        self._last_fired: Dict[str, float] = {}
        self._last_any_nudge: float = 0.0

        # Suppression: don't nudge during active typing
        self._last_user_input_time: float = 0.0

        # Active nudge tracking
        self._active_nudge: Optional[NudgeEvent] = None

        # Phase B: State tracking for signal-based nudges
        self._was_idle: bool = False
        self._idle_start_time: float = 0.0

    def on_user_input(self) -> None:
        """Signal that the user is actively typing/interacting."""
        self._last_user_input_time = time.time()

    def evaluate(self, context: Dict[str, Any]) -> Optional[NudgeEvent]:
        """Evaluate all nudge triggers against current context.

        Returns the nudge event if one fires, None otherwise.
        Only one nudge per evaluation cycle.
        """
        now = time.time()

        # Don't interrupt active typing (within last 30 seconds)
        if (now - self._last_user_input_time) < 30:
            return None

        # Global cooldown
        if (now - self._last_any_nudge) < NUDGE_COOLDOWN_ANY:
            return None

        # Evaluate triggers in priority order
        # Phase B triggers take priority as they use real signals
        nudge = (
            self._check_cpu_spike(context, now) or
            self._check_idle_recovery(context, now) or
            self._check_rapid_switching(context, now) or
            self._check_stuck_file(context, now) or
            self._check_similar_work(context, now) or
            self._check_idle_timeout(context, now) or
            self._check_long_session(context, now) or
            self._check_repeated_file(context, now) or
            self._check_workspace_pattern(context, now)
        )

        if nudge:
            self._fire_nudge(nudge, now)

        return nudge

    # ── Phase A nudge checks ──

    def _check_long_session(self, ctx: Dict, now: float) -> Optional[NudgeEvent]:
        """Trigger when session exceeds 2 hours."""
        if not self._can_fire("long_session", now):
            return None

        duration = ctx.get("session_duration_minutes", 0)
        if duration < LONG_SESSION_MINUTES:
            return None

        hours = duration / 60
        workspace = ctx.get("workspace") or ctx.get("workspace_name", "")
        ws_text = f" in the {workspace} workspace" if workspace else ""

        return NudgeEvent(
            nudge_type="long_session",
            text=f"You've been working for {hours:.0f}+ hours{ws_text}. Consider taking a break or saving your progress.",
            confidence=0.75,
            timestamp=now,
            context_ref=workspace,
            metadata={"duration_minutes": duration},
        )

    def _check_repeated_file(self, ctx: Dict, now: float) -> Optional[NudgeEvent]:
        """Trigger when same file accessed 5+ times recently."""
        if not self._can_fire("repeated_file", now):
            return None

        file_counts = ctx.get("file_access_counts", {})
        if not file_counts:
            # Try to derive from recent_files
            recent = ctx.get("recent_files") or ctx.get("files", [])
            if recent:
                counts: Dict[str, int] = {}
                for f in recent:
                    path = f.get("path") if isinstance(f, dict) else str(f)
                    if path:
                        counts[path] = counts.get(path, 0) + 1
                file_counts = counts

        if not file_counts:
            return None

        # Find most-accessed file
        top_file = max(file_counts, key=file_counts.get)
        count = file_counts[top_file]

        if count < REPEATED_FILE_COUNT:
            return None

        short_name = top_file.rsplit("/", 1)[-1] if "/" in top_file else top_file

        return NudgeEvent(
            nudge_type="repeated_file",
            text=f"You keep returning to `{short_name}` ({count} times). Want to pin it or investigate something there?",
            confidence=0.7,
            timestamp=now,
            context_ref=top_file,
            metadata={"file": top_file, "count": count},
        )

    def _check_workspace_pattern(self, ctx: Dict, now: float) -> Optional[NudgeEvent]:
        """Trigger if user often uses a workspace around the current time."""
        if not self._can_fire("workspace_pattern", now):
            return None

        workspace_patterns = ctx.get("workspace_time_patterns", {})
        if not workspace_patterns:
            return None

        import datetime
        current_hour = datetime.datetime.now().hour

        for ws_name, hours in workspace_patterns.items():
            if isinstance(hours, list) and current_hour in hours:
                current_ws = ctx.get("workspace") or ctx.get("workspace_name", "")
                if current_ws and current_ws.lower() == ws_name.lower():
                    continue  # Already in this workspace

                return NudgeEvent(
                    nudge_type="workspace_pattern",
                    text=f"You usually work in the {ws_name} workspace around this time. Want to switch?",
                    confidence=0.65,
                    timestamp=now,
                    context_ref=ws_name,
                    metadata={"workspace": ws_name, "hour": current_hour},
                )

        return None

    def _check_idle_timeout(self, ctx: Dict, now: float) -> Optional[NudgeEvent]:
        """Trigger if idle > 20 minutes during an active session."""
        if not self._can_fire("idle_timeout", now):
            return None

        idle_minutes = ctx.get("idle_minutes", 0)
        session_active = ctx.get("session_active", False)

        if not session_active or idle_minutes < IDLE_TIMEOUT_MINUTES:
            return None

        workspace = ctx.get("workspace") or ctx.get("workspace_name", "")
        most_recent = ctx.get("most_returned_file", "")
        if most_recent:
            short = most_recent.rsplit("/", 1)[-1] if "/" in most_recent else most_recent
            hint = f" You were last working on `{short}`."
        elif workspace:
            hint = f" You were in the {workspace} workspace."
        else:
            hint = ""

        return NudgeEvent(
            nudge_type="idle_timeout",
            text=f"You've been away for {int(idle_minutes)} minutes.{hint} Ready to continue?",
            confidence=0.6,
            timestamp=now,
            metadata={"idle_minutes": idle_minutes},
        )

    # ── Phase B nudge checks (real system signals) ──

    def _check_cpu_spike(self, ctx: Dict, now: float) -> Optional[NudgeEvent]:
        """Trigger on high CPU usage spike."""
        if not self._can_fire("cpu_spike", now):
            return None

        cpu = ctx.get("cpu_percent", 0)
        if cpu < CPU_SPIKE_THRESHOLD:
            return None

        active_window = ctx.get("active_window", "")
        active_title = ctx.get("active_window_title", "")

        # Phase F: Grounded explanation with context
        build_apps = ["terminal", "konsole", "gnome-terminal", "alacritty", "kitty",
                       "wezterm", "cargo", "make", "gcc", "npm", "node", "python"]
        is_build_context = any(app in active_window.lower() for app in build_apps) if active_window else False

        if is_build_context:
            hint = f" while your dev build is active in {active_window}"
            text = f"CPU is spiking{hint}. Want me to check what's consuming it?"
        elif active_window:
            text = f"CPU usage is at {cpu:.0f}% while you're in {active_window}. A heavy process may be running."
        else:
            text = f"CPU usage is at {cpu:.0f}%. A heavy process may be running."

        return NudgeEvent(
            nudge_type="cpu_spike",
            text=text,
            confidence=0.8,
            timestamp=now,
            metadata={"cpu": cpu, "active_window": active_window, "is_build_context": is_build_context},
        )

    def _check_idle_recovery(self, ctx: Dict, now: float) -> Optional[NudgeEvent]:
        """Trigger when user returns from a long idle period."""
        if not self._can_fire("idle_recovery", now):
            return None

        idle_state = ctx.get("idle_state", False)
        idle_seconds = ctx.get("idle_seconds", 0)
        idle_minutes = idle_seconds / 60.0

        # Track idle → active transition
        if idle_state:
            if not self._was_idle:
                self._was_idle = True
                self._idle_start_time = now
            return None

        # Transitioned from idle to active
        if self._was_idle and idle_minutes < 1:
            self._was_idle = False
            idle_duration = now - self._idle_start_time
            if idle_duration >= IDLE_RECOVERY_MINUTES * 60:
                workspace = ctx.get("workspace") or ""
                active_file = ctx.get("most_returned_file", "")
                hint = ""
                if active_file:
                    short = active_file.rsplit("/", 1)[-1] if "/" in active_file else active_file
                    hint = f" You were last working on `{short}`."
                elif workspace:
                    hint = f" You were in the {workspace} workspace."

                return NudgeEvent(
                    nudge_type="idle_recovery",
                    text=f"You were paused for {int(idle_duration / 60)} minutes.{hint} Ready to pick up?",
                    confidence=0.7,
                    timestamp=now,
                    metadata={"idle_duration_minutes": round(idle_duration / 60, 1)},
                )

        return None

    def _check_rapid_switching(self, ctx: Dict, now: float) -> Optional[NudgeEvent]:
        """Trigger when user is rapidly switching between windows."""
        if not self._can_fire("rapid_switching", now):
            return None

        switch_count = ctx.get("window_switch_count", 0)
        if switch_count < RAPID_SWITCH_COUNT:
            return None

        return NudgeEvent(
            nudge_type="rapid_switching",
            text=f"Noticed you're switching between windows quickly ({switch_count} times). Need help finding something?",
            confidence=0.65,
            timestamp=now,
            metadata={"switch_count": switch_count},
        )

    # ── Phase C nudge checks (cross-session memory) ──

    def _check_stuck_file(self, ctx: Dict, now: float) -> Optional[NudgeEvent]:
        """Trigger when user is working on a file that had errors last session."""
        if not self._can_fire("stuck_file", now):
            return None

        continuity = ctx.get("continuity_context") or {}
        last_summary = continuity.get("last_session_summary", "")
        if not last_summary:
            return None

        # Check if last session had errors
        has_errors = any(
            w in last_summary.lower()
            for w in ["error", "failing", "unfinish", "stuck"]
        )
        if not has_errors:
            return None

        # Check if user is returning to the same file
        most_returned = ctx.get("most_returned_file", "")
        if not most_returned:
            return None

        short = most_returned.rsplit("/", 1)[-1] if "/" in most_returned else most_returned
        if short.lower() in last_summary.lower():
            return NudgeEvent(
                nudge_type="stuck_file",
                text=f"You were stuck on `{short}` yesterday. Want a fresh look or different approach?",
                confidence=0.72,
                timestamp=now,
                context_ref=most_returned,
                metadata={"file": most_returned},
            )
        return None

    def _check_similar_work(self, ctx: Dict, now: float) -> Optional[NudgeEvent]:
        """Trigger when current work looks similar to a past session."""
        if not self._can_fire("similar_work", now):
            return None

        continuity = ctx.get("continuity_context") or {}
        memories = continuity.get("relevant_memories", [])
        if not memories:
            return None

        # Check for high-similarity retrieved memories
        for m in memories[:3]:
            sim = m.get("similarity", 0)
            text = m.get("text", "")
            kind = m.get("kind", "")
            if sim > 0.8 and kind == "session_summary" and text:
                first_line = text.split("\n")[0].strip().lstrip("•- ").strip()
                if first_line:
                    return NudgeEvent(
                        nudge_type="similar_work",
                        text=f"This looks similar to what you worked on earlier: {first_line.rstrip('.')}.",
                        confidence=0.6,
                        timestamp=now,
                        metadata={"similarity": sim},
                    )
        return None

    # ── Internals ──

    def _can_fire(self, nudge_type: str, now: float) -> bool:
        """Check if a nudge type is allowed (cooldown not active)."""
        last = self._last_fired.get(nudge_type, 0)
        return (now - last) >= NUDGE_COOLDOWN_SAME

    def _fire_nudge(self, nudge: NudgeEvent, now: float) -> None:
        """Record and emit a nudge."""
        self._last_fired[nudge.nudge_type] = now
        self._last_any_nudge = now
        self._active_nudge = nudge

        if self._on_nudge:
            try:
                self._on_nudge(nudge)
            except Exception as e:
                logger.error(f"Nudge callback error: {e}")

        if self._event_logger:
            try:
                self._event_logger.log_event("system", "assistant_nudge", {
                    "type": nudge.nudge_type,
                    "text": nudge.text,
                    "confidence": nudge.confidence,
                    "context_ref": nudge.context_ref,
                })
            except Exception:
                pass

    def dismiss_nudge(self) -> None:
        """Dismiss the current active nudge."""
        self._active_nudge = None

    @property
    def active_nudge(self) -> Optional[NudgeEvent]:
        return self._active_nudge

    def get_cooldown_state(self) -> Dict[str, float]:
        """Return remaining cooldown seconds per nudge type."""
        now = time.time()
        return {
            ntype: max(0, NUDGE_COOLDOWN_SAME - (now - last))
            for ntype, last in self._last_fired.items()
        }
