#!/usr/bin/env python3
"""
assistant/first_experience.py — Phase H++: First-Time Experience Engine

Creates a strong first impression in < 60 seconds.
Must demonstrate intelligence immediately by scanning real context
and producing grounded, specific, surprising insights.

HARD RULE: If first experience does not impress → system fails.

Flow:
  1. Boot detection — is this first meaningful run?
  2. Context scan — extract active app, files, workspace, memory, patterns
  3. Insight generation — produce 1 grounded, specific sentence
  4. Guided entry — return structured choices
  5. Forced "wow moment" — at least one insight feels unexpected but correct

Non-negotiable:
  - NO generic greetings
  - NO onboarding fluff
  - NO speculative answers when grounded data exists
"""

import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

logger = logging.getLogger("anion-first-experience")


@dataclass
class FirstExperienceResult:
    """Structured result for the first-time experience."""
    message: str
    choices: List[Dict[str, str]] = field(default_factory=list)
    insight: str = ""
    context_signals: List[str] = field(default_factory=list)
    wow_factor: float = 0.0  # 0.0-1.0, how surprising the insight is

    def to_dict(self) -> Dict[str, Any]:
        return {
            "message": self.message,
            "choices": self.choices,
            "insight": self.insight,
            "context_signals": self.context_signals,
            "wow_factor": self.wow_factor,
        }


# Default guided entry choices
DEFAULT_CHOICES = [
    {"id": "continue", "label": "Continue where I left off"},
    {"id": "changes", "label": "Show what changed"},
    {"id": "explore", "label": "Just explore"},
]


class FirstExperienceEngine:
    """Generates a compelling first-time experience for new or returning users.

    This engine is the single most important perception-driver: users decide
    within 60 seconds whether Anion feels intelligent or generic.
    """

    def __init__(self):
        self._first_run_completed: bool = False
        self._profile_exists: bool = False

    def detect_first_meaningful_run(self, memory: Dict[str, Any]) -> bool:
        """Detect if this is the first meaningful run (no user profile yet).

        Args:
            memory: Memory dict from daemon. If empty or missing profile keys,
                    this is a first run.
        """
        if self._first_run_completed:
            return False

        # Check for profile existence
        has_profile = bool(
            memory.get("user_profile")
            or memory.get("last_session_summary")
            or memory.get("session_count", 0) > 1
            or memory.get("continuity_context", {}).get("last_session_summary")
        )
        self._profile_exists = has_profile
        return not has_profile

    def generate(
        self,
        context: Dict[str, Any],
        memory: Dict[str, Any],
        continuity: Optional[Dict[str, Any]] = None,
    ) -> FirstExperienceResult:
        """Generate the first-time experience.

        Scans all available context and produces a grounded insight
        with guided entry choices.

        MUST produce:
          - 1 sentence, grounded, specific, surprising if possible
          - Structured choices for user entry
          - At least one signal that shows awareness
        """
        is_first_run = self.detect_first_meaningful_run(memory)

        # Step 2: Context scan
        scan = self._scan_context(context, memory, continuity)

        # Step 3 + 5: Generate first insight (with wow attempt)
        insight = self._generate_first_insight(scan)

        # Step 4: Build guided entry
        result = self._build_guided_entry(scan, insight, is_first_run)

        self._first_run_completed = True
        return result

    def _scan_context(
        self,
        context: Dict[str, Any],
        memory: Dict[str, Any],
        continuity: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Extract all available signals for generating the first experience.

        Extracts:
          - active app
          - recent files
          - workspace
          - last session memory
          - repeated patterns
        """
        scan: Dict[str, Any] = {
            "signals": [],
        }

        # Active app
        active_app = context.get("active_window", "") or context.get("active_app", "")
        if active_app:
            scan["active_app"] = active_app
            scan["signals"].append("active_app")

        # Active window title
        title = context.get("active_window_title", "")
        if title:
            scan["active_window_title"] = title
            scan["signals"].append("window_title")

        # Recent files
        recent_files = context.get("recent_files") or []
        if recent_files:
            scan["recent_files"] = recent_files[:10]
            scan["signals"].append("recent_files")

        # Most returned file
        most_returned = context.get("most_returned_file", "")
        if most_returned:
            scan["most_returned_file"] = most_returned
            scan["signals"].append("repeated_file")

        # Workspace
        workspace = context.get("workspace") or context.get("workspace_name", "")
        if workspace:
            scan["workspace"] = workspace
            scan["signals"].append("workspace")

        # Session duration
        duration = context.get("session_duration_minutes", 0)
        if duration:
            scan["session_duration_minutes"] = duration
            scan["signals"].append("session_duration")

        # Last session memory
        cont = continuity or {}
        last_summary = cont.get("last_session_summary", "")
        if last_summary:
            scan["last_session_summary"] = last_summary
            scan["signals"].append("last_session")

        # Patterns from continuity
        patterns = cont.get("patterns", [])
        if patterns:
            scan["patterns"] = patterns
            scan["signals"].append("patterns")

        # Memory facts
        facts = memory.get("relevant_facts") or memory.get("facts", [])
        if facts:
            scan["facts"] = facts[:5]
            scan["signals"].append("memory_facts")

        # Desktop state
        desktop = context.get("desktop", {})
        if desktop:
            scan["desktop"] = desktop
            if desktop.get("desktop_window_count", 0) > 0:
                scan["signals"].append("desktop_state")

        return scan

    def _generate_first_insight(self, scan: Dict[str, Any]) -> str:
        """Generate a single grounded, specific, surprising insight.

        Rules:
          - 1 sentence
          - grounded in real data
          - specific to the user's context
          - surprising if possible
        """
        signals = scan.get("signals", [])

        # Priority 1: Continuity — returning with unfinished work
        if "last_session" in signals:
            summary = scan.get("last_session_summary", "")
            workspace = scan.get("workspace", "")
            lines = [l.strip().lstrip("•- ").strip() for l in summary.split("\n") if l.strip()]

            # Check for unfinished work
            for line in lines:
                lower = line.lower()
                if any(w in lower for w in ["unfinish", "error", "failing", "stuck", "not finish"]):
                    if workspace:
                        return f"You left unfinished work in {workspace}: {line.rstrip('.')}."
                    return f"Last session had unfinished work: {line.rstrip('.')}."

            if lines and workspace:
                return f"Last time in {workspace}, you were {lines[0].rstrip('.').lower()}."
            elif lines:
                return f"Last session: {lines[0].rstrip('.')}."

        # Priority 2: Repeated file pattern — user keeps returning to one file
        if "repeated_file" in signals:
            most_returned = scan.get("most_returned_file", "")
            short = os.path.basename(most_returned) if most_returned else ""
            if short:
                workspace = scan.get("workspace", "")
                if workspace:
                    return f"You keep coming back to `{short}` in the {workspace} workspace — this looks like an active thread."
                return f"You've been circling back to `{short}` repeatedly — this might be worth focusing on."

        # Priority 3: Active app + workspace context
        if "active_app" in signals and "workspace" in signals:
            app = scan.get("active_app", "")
            workspace = scan.get("workspace", "")
            return f"You're in {app} inside the {workspace} workspace."

        # Priority 4: Patterns from past sessions
        if "patterns" in signals:
            patterns = scan.get("patterns", [])
            if patterns:
                return patterns[0].rstrip(".") + "."

        # Priority 5: Workspace-only context
        if "workspace" in signals:
            workspace = scan.get("workspace", "")
            recent = scan.get("recent_files", [])
            if recent:
                first_file = recent[0]
                if isinstance(first_file, dict):
                    first_file = first_file.get("path", first_file.get("name", ""))
                short = os.path.basename(str(first_file)) if first_file else ""
                if short:
                    return f"You're in the {workspace} workspace, starting near `{short}`."
            return f"You're in the {workspace} workspace."

        # Priority 6: Recent files only
        if "recent_files" in signals:
            recent = scan.get("recent_files", [])
            if recent:
                first = recent[0]
                if isinstance(first, dict):
                    first = first.get("path", first.get("name", ""))
                short = os.path.basename(str(first)) if first else ""
                if short:
                    return f"Recent activity around `{short}`."

        # Absolute minimum — still not generic
        return "Scanning your environment."

    def _build_guided_entry(
        self,
        scan: Dict[str, Any],
        insight: str,
        is_first_run: bool,
    ) -> FirstExperienceResult:
        """Build the structured guided entry result.

        Returns:
          - message: The insight text
          - choices: Guided entry options
          - wow_factor: How surprising the insight is
        """
        signals = scan.get("signals", [])

        # Calculate wow factor based on signal depth
        wow = 0.0
        if "last_session" in signals:
            wow += 0.3
        if "repeated_file" in signals:
            wow += 0.2
        if "patterns" in signals:
            wow += 0.2
        if "workspace" in signals:
            wow += 0.1
        if "desktop_state" in signals:
            wow += 0.1
        if "memory_facts" in signals:
            wow += 0.1
        wow = min(1.0, wow)

        # Build contextual choices
        choices = list(DEFAULT_CHOICES)  # copy

        # Customize choices based on context
        if "last_session" in signals:
            summary = scan.get("last_session_summary", "")
            has_unfinished = any(
                w in summary.lower()
                for w in ["unfinish", "error", "failing", "stuck"]
            )
            if has_unfinished:
                choices[0] = {"id": "continue", "label": "Pick up where I left off"}
                choices[1] = {"id": "changes", "label": "Show what went wrong"}

        if "repeated_file" in signals:
            most_returned = scan.get("most_returned_file", "")
            short = os.path.basename(most_returned) if most_returned else "that file"
            choices.insert(1, {"id": "focus_file", "label": f"Focus on {short}"})

        return FirstExperienceResult(
            message=insight,
            choices=choices,
            insight=insight,
            context_signals=signals,
            wow_factor=wow,
        )
