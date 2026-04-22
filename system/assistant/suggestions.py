#!/usr/bin/env python3
"""
assistant/suggestions.py — Phase B: Suggestion Chip Logic

Phase A suggestions:
  - Resume work from last session
  - Summarize long session
  - Review repeated file
  - Switch workspace

Phase B suggestions (using real awareness signals):
  - File-focused suggestion (active file awareness)
  - Time-of-day aware suggestion
  - Idle recovery suggestion
  - Session milestone suggestion
"""

import logging
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

logger = logging.getLogger("anion-suggestions")

@dataclass
class SuggestionChip:
    label: str
    action_type: str  # prefill, plan_preview, action_request
    payload: str
    confidence: float
    source: str = ""

MIN_CONFIDENCE = 0.5
SUGGESTION_DEBOUNCE = 10.0

class SuggestionEngine:
    def __init__(self):
        self._last_time: float = 0.0
        self._last_label: str = ""
        self._dismissed: set = set()

    def generate(self, context: Dict, memory: Dict,
                 retrieved: Optional[List[Dict]] = None) -> Optional[SuggestionChip]:
        now = time.time()
        if (now - self._last_time) < SUGGESTION_DEBOUNCE:
            return None
        candidates = []
        for fn in [
            self._resume,
            self._summarize,
            self._repeated_file,
            self._ws_switch,
            # Phase B: new suggestion generators
            self._active_file_suggest,
            self._time_of_day_suggest,
            self._session_milestone,
        ]:
            c = fn(context, memory, retrieved)
            if c and c.confidence >= MIN_CONFIDENCE and c.label not in self._dismissed:
                candidates.append(c)
        if not candidates:
            return None
        best = max(candidates, key=lambda c: c.confidence)
        if best.label == self._last_label:
            others = [c for c in candidates if c.label != best.label]
            best = max(others, key=lambda c: c.confidence) if others else None
        if not best:
            return None
        self._last_time = now
        self._last_label = best.label
        return best

    def dismiss(self, label: str):
        self._dismissed.add(label)

    def reset_dismissed(self):
        self._dismissed.clear()

    # ── Phase A suggestion generators ──

    def _resume(self, ctx, mem, ret) -> Optional[SuggestionChip]:
        ws = ctx.get("workspace") or ctx.get("workspace_name", "")
        if mem.get("last_session_summary") and ws:
            return SuggestionChip(f"Resume {ws} work", "prefill",
                                  f"Resume my work in {ws}", 0.8, "last_session")
        if ret:
            for m in ret[:3]:
                if m.get("kind") == "session_summary" and m.get("workspace"):
                    return SuggestionChip(f"Resume {m['workspace']} work", "prefill",
                                          f"Resume my work in {m['workspace']}", 0.7, "retrieved")
        return None

    def _summarize(self, ctx, mem, ret) -> Optional[SuggestionChip]:
        if ctx.get("session_duration_minutes", 0) >= 30:
            return SuggestionChip("Summarize this session", "prefill",
                                  "Summarize what I've done this session", 0.55, "duration")
        return None

    def _repeated_file(self, ctx, mem, ret) -> Optional[SuggestionChip]:
        f = ctx.get("most_returned_file", "")
        if not f:
            return None
        short = f.rsplit("/", 1)[-1] if "/" in f else f
        return SuggestionChip(f"Review {short}", "prefill",
                              f"Show me recent changes to {f}", 0.6, "repeated_file")

    def _ws_switch(self, ctx, mem, ret) -> Optional[SuggestionChip]:
        ws_list = ctx.get("available_workspaces", [])
        current = ctx.get("workspace") or ""
        for ws in ws_list:
            name = ws.get("name", "") if isinstance(ws, dict) else str(ws)
            if name and name != current:
                return SuggestionChip(f"Switch to {name}", "action_request",
                                      f"Switch to the {name} workspace", 0.5, "ws_list")
        return None

    # ── Phase B suggestion generators (real awareness signals) ──

    def _active_file_suggest(self, ctx, mem, ret) -> Optional[SuggestionChip]:
        """Suggest actions based on the active file being worked on."""
        # Get active window title — often contains file being edited
        title = ctx.get("active_window_title", "")
        active_window = ctx.get("active_window", "")
        session_min = ctx.get("session_duration_minutes", 0)

        if not title or session_min < 10:
            return None

        # Extract file name from window title
        file_name = ""
        for sep in [" - ", " — ", " – "]:
            if sep in title:
                candidate = title.split(sep)[0].strip()
                if "." in candidate and len(candidate) < 100:
                    file_name = candidate
                    break

        if not file_name:
            return None

        short = file_name.rsplit("/", 1)[-1] if "/" in file_name else file_name

        # Only suggest if they've been on this file a while
        if session_min >= 60:
            return SuggestionChip(
                f"Summarize {short}",
                "prefill",
                f"You've been in {short} a while. Want a quick summary?",
                0.62,
                "active_file",
            )
        return None

    def _time_of_day_suggest(self, ctx, mem, ret) -> Optional[SuggestionChip]:
        """Generate suggestions based on time of day."""
        tod = ctx.get("time_of_day", "")
        session_min = ctx.get("session_duration_minutes", 0)

        if not tod or session_min < 5:
            return None

        if tod == "night" and session_min > 120:
            return SuggestionChip(
                "Save & wind down",
                "prefill",
                "It's late and you've been working over 2 hours. Save progress?",
                0.58,
                "time_night",
            )

        if tod == "morning" and session_min < 15:
            ws = ctx.get("workspace") or ""
            if ws:
                return SuggestionChip(
                    f"Morning in {ws}",
                    "prefill",
                    f"Good morning! Want a recap of your last session in {ws}?",
                    0.52,
                    "time_morning",
                )

        return None

    def _session_milestone(self, ctx, mem, ret) -> Optional[SuggestionChip]:
        """Suggest session summary at milestones."""
        session_min = ctx.get("session_duration_minutes", 0)

        # At 60, 120, 180 minute marks
        if session_min >= 60 and int(session_min) % 60 < 5:
            hours = int(session_min / 60)
            return SuggestionChip(
                f"Session check ({hours}h)",
                "prefill",
                f"You've been working for {hours} hour{'s' if hours > 1 else ''}. Want a session summary?",
                0.53,
                "session_milestone",
            )
        return None
