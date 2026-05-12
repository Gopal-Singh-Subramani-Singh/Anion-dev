#!/usr/bin/env python3
"""
assistant/insights.py — Phase F: Cross-Signal Insight Synthesis

Lightweight intelligence layer that turns multiple system signals into
a small number of meaningful interpretations.

This is the key "alive" unlock — combining CPU + repeated files + errors +
session length + app switching into insights like:
  "You've been bouncing between files and hit errors earlier — looks like
   something is stuck."

Insight patterns:
  1. Stuck debugging — repeated file + errors + long session
  2. Compile/build pressure — CPU spike + terminal active + code files
  3. Context switching overload — rapid switching + many files/apps
  4. Strong focus / flow — one dominant file + low switching + steady session
  5. Resume-ready — workspace match + continuity summary + repeated file

Rules:
  - At most one insight at a time
  - Evidence-based only
  - Feeds greetings, nudges, suggestions, and ambient presence
"""

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

logger = logging.getLogger("anion-insights")


@dataclass
class Insight:
    """A synthesized cross-signal insight."""
    kind: str                  # stuck_debugging, build_pressure, context_switching, flow, resume_ready
    text: str                  # human-readable insight message
    confidence: float          # 0.0-1.0
    signals: List[str] = field(default_factory=list)  # what signals contributed
    timestamp: float = 0.0
    suppress_nudges: bool = False  # if True, suppress weak nudges

    def to_dict(self) -> Dict[str, Any]:
        return {
            "kind": self.kind,
            "text": self.text,
            "confidence": self.confidence,
            "signals": self.signals,
            "timestamp": self.timestamp,
            "suppress_nudges": self.suppress_nudges,
        }


# ── Insight Thresholds ──────────────────────────────────────────────────────

STUCK_REPEATED_FILE_COUNT = 4       # file accessed 4+ times
STUCK_MIN_SESSION_MINUTES = 30      # 30+ minute session
BUILD_CPU_THRESHOLD = 70.0          # CPU above 70% during build-like activity
CONTEXT_SWITCH_THRESHOLD = 5        # 5+ window switches in rapid period
FLOW_MIN_SESSION_MINUTES = 15       # 15+ minutes for flow detection
FLOW_MAX_SWITCHES = 2               # max 2 switches for flow state
RESUME_SIMILARITY_THRESHOLD = 0.6   # memory similarity threshold for resume

# Insight cooldown: don't produce same insight type within this window
INSIGHT_COOLDOWN_SEC = 600  # 10 minutes


class InsightEngine:
    """Cross-signal insight synthesis engine.

    Consumes awareness snapshot, continuity context, memory,
    and recent signals to produce at most one meaningful insight.
    """

    def __init__(self, event_logger=None):
        self._event_logger = event_logger
        self._last_insight: Optional[Insight] = None
        self._last_insight_times: Dict[str, float] = {}

    @property
    def last_insight(self) -> Optional[Insight]:
        return self._last_insight

    def synthesize(
        self,
        context: Dict[str, Any],
        continuity: Optional[Dict[str, Any]] = None,
        memory: Optional[Dict[str, Any]] = None,
    ) -> Optional[Insight]:
        """Synthesize at most one insight from combined signals.

        Returns the highest-confidence applicable insight, or None.
        """
        now = time.time()
        candidates = []

        # Gather all candidate insights
        for check_fn in [
            self._check_stuck_debugging,
            self._check_build_pressure,
            self._check_context_switching,
            self._check_flow_state,
            self._check_resume_ready,
            self._check_layout_pressure,  # Phase G
        ]:
            try:
                insight = check_fn(context, continuity, memory, now)
                if insight:
                    candidates.append(insight)
            except Exception as e:
                logger.debug("Insight check failed: %s", e)

        if not candidates:
            return None

        # Pick highest confidence
        best = max(candidates, key=lambda i: i.confidence)

        # Check cooldown
        last_time = self._last_insight_times.get(best.kind, 0)
        if (now - last_time) < INSIGHT_COOLDOWN_SEC:
            return None

        # Record and log
        best.timestamp = now
        self._last_insight = best
        self._last_insight_times[best.kind] = now

        self._log_insight(best)
        return best

    # ── Pattern Checks ──────────────────────────────────────────────────────

    def _check_stuck_debugging(
        self, ctx: Dict, cont: Optional[Dict], mem: Optional[Dict], now: float
    ) -> Optional[Insight]:
        """Detect: repeated same file + recent errors + long session."""
        signals = []
        confidence = 0.0

        # Signal 1: Repeated file access
        most_returned = ctx.get("most_returned_file", "")
        file_counts = ctx.get("file_access_counts", {})

        # Derive from recent files if counts not directly available
        if not file_counts:
            recent = ctx.get("recent_files") or []
            counts: Dict[str, int] = {}
            for f in recent:
                path = f.get("path", f) if isinstance(f, dict) else str(f)
                if path:
                    counts[path] = counts.get(path, 0) + 1
            file_counts = counts

        top_count = 0
        top_file = most_returned
        if file_counts:
            top_file_path = max(file_counts, key=file_counts.get)
            top_count = file_counts[top_file_path]
            if top_count >= STUCK_REPEATED_FILE_COUNT:
                top_file = top_file_path
                signals.append("repeated_file")
                confidence += 0.3
        elif most_returned:
            signals.append("most_returned_file")
            confidence += 0.15

        # Signal 2: Recent errors
        has_errors = False
        if cont:
            summary = cont.get("last_session_summary", "")
            if any(w in summary.lower() for w in ["error", "failing", "traceback", "exception"]):
                has_errors = True
                signals.append("session_errors")
                confidence += 0.3

        # Signal 3: Long session
        session_min = ctx.get("session_duration_minutes", 0)
        if session_min >= STUCK_MIN_SESSION_MINUTES:
            signals.append("long_session")
            confidence += 0.2

        if confidence < 0.5 or len(signals) < 2:
            return None

        short = top_file.rsplit("/", 1)[-1] if "/" in top_file and top_file else "the same file"
        text = f"You've been circling `{short}`"
        if has_errors:
            text += " and hit errors earlier. Looks like debugging is still unresolved"
        else:
            text += f" for a while ({session_min:.0f} min session)"

        return Insight(
            kind="stuck_debugging",
            text=text + ".",
            confidence=min(1.0, confidence),
            signals=signals,
        )

    def _check_build_pressure(
        self, ctx: Dict, cont: Optional[Dict], mem: Optional[Dict], now: float
    ) -> Optional[Insight]:
        """Detect: high CPU + terminal/build tool active + code file modifications."""
        signals = []
        confidence = 0.0

        cpu = ctx.get("cpu_percent", 0)
        if isinstance(cpu, (int, float)) and cpu >= BUILD_CPU_THRESHOLD:
            signals.append("high_cpu")
            confidence += 0.35

        active_window = (ctx.get("active_window") or "").lower()
        build_apps = ["terminal", "konsole", "gnome-terminal", "alacritty", "kitty",
                       "wezterm", "xterm", "cargo", "make", "gcc", "npm", "node", "python"]
        if any(app in active_window for app in build_apps):
            signals.append("build_tool_active")
            confidence += 0.25

        # Recent code file modifications
        recent = ctx.get("recent_files") or []
        code_exts = {".py", ".rs", ".js", ".ts", ".c", ".cpp", ".go", ".java"}
        code_files = 0
        for f in recent:
            path = f.get("path", f) if isinstance(f, dict) else str(f)
            if path and any(path.endswith(ext) for ext in code_exts):
                code_files += 1
        if code_files >= 2:
            signals.append("code_modifications")
            confidence += 0.2

        if confidence < 0.5 or "high_cpu" not in signals:
            return None

        text = "CPU is spiking while you're in a build/dev context. This looks more like active compilation than random system load."

        return Insight(
            kind="build_pressure",
            text=text,
            confidence=min(1.0, confidence),
            signals=signals,
        )

    def _check_context_switching(
        self, ctx: Dict, cont: Optional[Dict], mem: Optional[Dict], now: float
    ) -> Optional[Insight]:
        """Detect: rapid window switching + many recent files/apps."""
        signals = []
        confidence = 0.0

        switch_count = ctx.get("window_switch_count", 0)
        if switch_count >= CONTEXT_SWITCH_THRESHOLD:
            signals.append("rapid_switching")
            confidence += 0.4

        recent = ctx.get("recent_files") or []
        if len(recent) >= 5:
            signals.append("many_recent_files")
            confidence += 0.2

        # Check if there's no clear focus target
        most_returned = ctx.get("most_returned_file", "")
        if not most_returned:
            signals.append("no_focus_target")
            confidence += 0.15

        if confidence < 0.5 or "rapid_switching" not in signals:
            return None

        text = "You've been bouncing across apps and files a lot. This may be context-switching more than progress."

        return Insight(
            kind="context_switching",
            text=text,
            confidence=min(1.0, confidence),
            signals=signals,
        )

    def _check_flow_state(
        self, ctx: Dict, cont: Optional[Dict], mem: Optional[Dict], now: float
    ) -> Optional[Insight]:
        """Detect: strong focus pattern — suppress weak nudges."""
        signals = []
        confidence = 0.0

        session_min = ctx.get("session_duration_minutes", 0)
        if session_min < FLOW_MIN_SESSION_MINUTES:
            return None

        switch_count = ctx.get("window_switch_count", 0)
        if switch_count <= FLOW_MAX_SWITCHES:
            signals.append("low_switching")
            confidence += 0.3

        most_returned = ctx.get("most_returned_file", "")
        if most_returned:
            signals.append("dominant_file")
            confidence += 0.25

        idle_state = ctx.get("idle_state", False)
        if not idle_state:
            signals.append("not_idle")
            confidence += 0.2

        if confidence < 0.5:
            return None

        short = most_returned.rsplit("/", 1)[-1] if most_returned and "/" in most_returned else ""
        if short:
            text = f"Deep in `{short}`. Staying quiet."
        else:
            text = "You're in flow. Staying quiet."

        return Insight(
            kind="flow",
            text=text,
            confidence=min(1.0, confidence),
            signals=signals,
            suppress_nudges=True,
        )

    def _check_resume_ready(
        self, ctx: Dict, cont: Optional[Dict], mem: Optional[Dict], now: float
    ) -> Optional[Insight]:
        """Detect: workspace match + continuity summary + repeated file from last session."""
        if not cont:
            return None

        signals = []
        confidence = 0.0

        last_summary = cont.get("last_session_summary", "")
        if not last_summary:
            return None

        signals.append("has_continuity")
        confidence += 0.2

        # Check workspace match
        workspace = ctx.get("workspace", "")
        if workspace and workspace.lower() in last_summary.lower():
            signals.append("workspace_match")
            confidence += 0.2

        # Check repeated file from last session
        most_returned = ctx.get("most_returned_file", "")
        if most_returned:
            short = most_returned.rsplit("/", 1)[-1] if "/" in most_returned else most_returned
            if short.lower() in last_summary.lower():
                signals.append("file_from_last_session")
                confidence += 0.3

        # Unfinished work signal
        has_unfinished = any(
            w in last_summary.lower()
            for w in ["unfinish", "error", "failing", "stuck", "not finish"]
        )
        if has_unfinished:
            signals.append("unfinished_work")
            confidence += 0.2

        # Only short sessions qualify for resume
        session_min = ctx.get("session_duration_minutes", 0)
        if session_min > 15:
            return None  # Not session start

        if confidence < 0.5:
            return None

        if most_returned:
            short = most_returned.rsplit("/", 1)[-1] if "/" in most_returned else most_returned
            text = f"You're back in the same area as last session — `{short}` still looks like the unfinished thread."
        else:
            text = "You're back in a similar context to last session. There may be unfinished work."

        return Insight(
            kind="resume_ready",
            text=text,
            confidence=min(1.0, confidence),
            signals=signals,
        )

    # ── Phase G: Environment Insights ──

    def _check_layout_pressure(
        self, ctx: Dict, cont: Optional[Dict], mem: Optional[Dict], now: float
    ) -> Optional[Insight]:
        """Detect: too many windows on one workspace causing clutter."""
        desktop = ctx.get("desktop", {})
        if not desktop or not desktop.get("desktop_available"):
            return None

        signals = []
        confidence = 0.0

        window_count = desktop.get("desktop_window_count", 0)
        workspace_count = desktop.get("desktop_workspace_count", 0)

        if window_count > 6 and workspace_count == 1:
            signals.append("single_workspace_clutter")
            confidence += 0.4

        switch_count = ctx.get("window_switch_count", 0)
        if switch_count > 6:
            signals.append("high_switching")
            confidence += 0.2

        if confidence < 0.5:
            return None

        text = "You have many windows open on a single workspace. This might be causing clutter."

        return Insight(
            kind="layout_pressure",
            text=text,
            confidence=min(1.0, confidence),
            signals=signals,
        )

    # ── Logging ─────────────────────────────────────────────────────────────

    def _log_insight(self, insight: Insight) -> None:
        logger.info(
            "INSIGHT [%s] confidence=%.2f signals=%s suppress=%s",
            insight.kind, insight.confidence,
            ",".join(insight.signals), insight.suppress_nudges,
        )
        if self._event_logger:
            try:
                self._event_logger.log_event("system", "assistant.insight_synthesized", insight.to_dict())
            except Exception:
                pass
