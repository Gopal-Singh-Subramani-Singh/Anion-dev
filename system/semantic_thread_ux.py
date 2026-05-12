#!/usr/bin/env python3
"""
semantic_thread_ux.py — Phase S.1: Semantic Threads UX Activation

Makes Semantic Threads the user-facing language of Anion.
Users should stop thinking "files I edited" and start thinking
"threads of work I'm continuing."

Provides:
  - Thread context formatting for assistant replies
  - Thread-aware resume cards
  - Thread change summaries
  - Thread-level suggestions
  - Ambient bar thread display
  - Cross-device thread continuation hints
  - Terminal suggestions from code/debug threads
"""

import os
import time
from typing import Any, Dict, List, Optional


# ═══════════════════════════════════════════════════════════════════════════
# Thread UX Engine
# ═══════════════════════════════════════════════════════════════════════════

class SemanticThreadUX:
    """UX activation layer for Semantic Threads.

    Global rule: If a high-confidence Semantic Thread exists,
    Anion should prefer thread/task language over raw file/path language.
    """

    CONFIDENCE_THRESHOLD = 0.4  # Min confidence to show thread in UX

    def __init__(self, activation_layer=None, thread_engine=None):
        self._activation = activation_layer
        self._threads = thread_engine

    # ── Assistant Reply Integration ───────────────────────────────────────

    def get_current_thread_context(self, context: Dict = None) -> Optional[Dict]:
        """Return the active high-confidence semantic thread for current context."""
        if not self._threads:
            return None

        active = self._threads.get_active_thread(context or {})
        if not active:
            return None

        if active.get("confidence", 0) < self.CONFIDENCE_THRESHOLD or active.get("coherence_score", 1.0) < 0.4:
            return None

        return {
            "thread_id": active["thread_id"],
            "thread_name": active.get("thread_name", ""),
            "summary": active.get("summary", ""),
            "file_count": active.get("file_count", 0),
            "key_files": active.get("key_files", [])[:5],
            "confidence": active.get("confidence", 0),
            "coherence_score": active.get("coherence_score", 1.0),
            "workspace": active.get("dominant_workspace", ""),
        }

    def format_thread_reference(self, thread: Dict) -> str:
        """Convert a thread object into user-facing text."""
        name = thread.get("thread_name", "current work")
        files = thread.get("key_files", [])
        file_names = [os.path.basename(f) for f in files[:3]]

        text = f"the {name} thread"
        if file_names:
            text += f" ({', '.join(file_names)})"

        return text

    def threadify_response_context(self, raw_context: Dict) -> Dict:
        """Replace/augment raw file/path-heavy context with thread-level context."""
        result = dict(raw_context)

        thread_ctx = self.get_current_thread_context(raw_context)
        if thread_ctx:
            result["active_thread"] = thread_ctx
            result["thread_reference"] = self.format_thread_reference(thread_ctx)
            # Add thread hint for prompt builder
            result["thread_hint"] = (
                f"The user is currently in the '{thread_ctx['thread_name']}' thread. "
                f"Prefer thread/task language over raw file names. "
                f"Key files: {', '.join(os.path.basename(f) for f in thread_ctx.get('key_files', [])[:3])}"
            )

        return result

    # ── Resume / Continue Flow ────────────────────────────────────────────

    def build_thread_resume_card(self, context: Dict = None) -> Optional[Dict]:
        """Build a structured resume card for UI."""
        if not self._activation:
            return None

        resume = self._activation.build_resume_context(context)
        if not resume or not resume.get("thread_name"):
            return None

        if resume.get("confidence", 0) < self.CONFIDENCE_THRESHOLD:
            return None

        return {
            "type": "thread_resume",
            "thread_id": resume.get("thread_id", ""),
            "thread_name": resume["thread_name"],
            "summary": resume.get("thread_summary", ""),
            "key_files": resume.get("key_file_names", []),
            "file_count": resume.get("file_count", 0),
            "workspace": resume.get("workspace", ""),
            "suggested_action": resume.get("suggested_action", ""),
            "actions": ["continue", "open_files", "summarize"],
        }

    # ── Change Summary ────────────────────────────────────────────────────

    def build_thread_change_summary(self, time_window: str = "today") -> Optional[Dict]:
        """Summarize recent changes by semantic thread."""
        if not self._activation:
            return None

        changes = self._activation.build_change_summary(time_window)
        if not changes or changes.get("total_files", 0) == 0:
            return None

        # Format as user-friendly text
        threads = changes.get("threads", [])
        lines = []
        for t in threads[:3]:
            name = t.get("thread_name", "unnamed")
            count = t.get("file_count", 0)
            files = t.get("key_files", [])
            line = f"**{name}** — {count} file(s)"
            if files:
                line += f": {', '.join(files[:3])}"
            lines.append(line)

        ungrouped = changes.get("ungrouped_files", [])
        if ungrouped:
            lines.append(f"Other files: {', '.join(ungrouped[:3])}")

        changes["formatted_summary"] = "\n".join(lines)
        return changes

    # ── Thread Suggestions ────────────────────────────────────────────────

    def get_thread_suggestions(
        self, context: Dict = None, memory: Dict = None,
        insights: Dict = None, limit: int = 5,
    ) -> List[Dict]:
        """Return high-value thread-based suggestions."""
        if not self._activation:
            return []

        suggestions = self._activation.get_semantic_suggestions(
            context, memory, limit=limit
        )

        # Filter by confidence threshold
        return [s for s in suggestions if s.get("confidence", 0) >= self.CONFIDENCE_THRESHOLD]

    # ── Ambient Bar ───────────────────────────────────────────────────────

    def get_ambient_thread_label(self, context: Dict = None) -> Optional[str]:
        """Get a short thread label for the ambient bar.

        Only shown when confidence is high. Returns None otherwise.
        """
        thread_ctx = self.get_current_thread_context(context)
        if not thread_ctx:
            return None

        if thread_ctx.get("confidence", 0) < 0.7 or thread_ctx.get("coherence_score", 1.0) < 0.6:
            return None

        base_label = thread_ctx.get("thread_name", "")

        # Phase Cx: Append cross-device indicator if applicable
        try:
            if self._threads and hasattr(self._threads, '_conn'):
                from assistant.cross_device import CrossDeviceEngine
                cd = CrossDeviceEngine(self._threads._conn)
                cd_label = cd.build_ambient_label(thread_ctx)
                if cd_label:
                    return cd_label
        except Exception:
            pass

        return base_label

    # ── Cross-Device ──────────────────────────────────────────────────────

    def get_thread_activity_by_device(self, thread_id: str) -> List[Dict]:
        """Get thread activity across devices via CrossDeviceEngine."""
        try:
            if self._threads and hasattr(self._threads, '_conn'):
                from assistant.cross_device import CrossDeviceEngine
                cd = CrossDeviceEngine(self._threads._conn)
                return cd.get_thread_activity(thread_id)
        except Exception:
            pass
        return []

    def detect_cross_device_thread_resume(self, context: Dict = None) -> Optional[Dict]:
        """Detect if a thread was active on another device."""
        try:
            if self._threads and hasattr(self._threads, '_conn'):
                from assistant.cross_device import detect_cross_device_resume
                return detect_cross_device_resume(context or {}, self._threads._conn)
        except ImportError:
            pass
        return None

    # ── Terminal Integration ──────────────────────────────────────────────

    def get_terminal_suggestions_for_thread(self, thread_id: str) -> List[Dict]:
        """Generate safe terminal suggestions for code/debug threads."""
        if not self._threads:
            return []

        thread = self._threads.get_thread(thread_id)
        if not thread:
            return []

        files = self._threads.get_thread_files(thread_id, limit=10)
        if not files:
            return []

        suggestions = []
        paths = [f["canonical_path"] for f in files if f.get("canonical_path")]

        # Detect project root from common parent
        if paths:
            common = os.path.commonpath(paths)
            if os.path.isdir(common):
                suggestions.append({
                    "type": "open_terminal",
                    "label": f"Open terminal in {os.path.basename(common)}",
                    "command": None,  # Safe: just open terminal at path
                    "cwd": common,
                })

            # Check for test files
            test_files = [p for p in paths if "test" in os.path.basename(p).lower()]
            if test_files:
                suggestions.append({
                    "type": "run_tests",
                    "label": "Run tests for this thread",
                    "command": None,  # Needs plan approval
                    "cwd": common,
                })

        return suggestions

    # ── Workspace Integration ─────────────────────────────────────────────

    def get_workspace_thread_info(self, workspace_id: str = "") -> Dict:
        """Get thread info for workspace display."""
        if not self._activation:
            return {}

        threads = self._activation.get_workspace_threads(workspace_id)
        if not threads:
            return {}

        active = threads[0] if threads else None
        return {
            "active_thread": active.get("thread_name", "") if active else "",
            "active_thread_id": active.get("thread_id", "") if active else "",
            "related_threads": [
                t.get("thread_name", "") for t in threads[1:4]
            ],
        }

    def suggest_workspace_from_thread(self, thread: Dict) -> Optional[Dict]:
        """Suggest a workspace based on thread's dominant workspace."""
        ws = thread.get("dominant_workspace", "")
        if ws:
            return {
                "suggested_workspace": ws,
                "reason": f"Thread '{thread.get('thread_name', '')}' is associated with {ws}",
            }
        return None

    # ── Goal Integration ──────────────────────────────────────────────────

    def map_goal_to_threads(self, goal_id: str, goal_text: str = "") -> List[Dict]:
        """Map a goal to semantic threads."""
        if not self._activation:
            return []
        return self._activation.map_goal_to_threads(goal_text)

    def summarize_goal_progress_from_threads(self, goal_text: str) -> Dict:
        """Summarize goal progress using thread evidence."""
        if not self._activation:
            return {"goal": goal_text, "threads": [], "progress_summary": ""}
        return self._activation.get_goal_progress_from_threads(goal_text)
