#!/usr/bin/env python3
"""
semantic_activation.py — Phase S: Semantic Activation Layer

Integrates semantic threads and the semantic filesystem into product flows:
  - Continue / Resume: prefer active semantic thread
  - What changed: use thread summaries + temporal views
  - Suggestions: prefer thread/task phrasing over raw files
  - Launcher / Search: resolve task phrases to threads
  - Workspaces: informed by active thread / semantic continuity
  - Goals: map to semantic threads or clusters
"""

import os
import time
from typing import Any, Dict, List, Optional


class SemanticActivationLayer:
    """Integrations so assistant, resume flow, goals, and suggestions
    actually use semantic threads and semantic change summaries.

    Usage:
        layer = SemanticActivationLayer(thread_engine, time_engine, metadata)
        resume = layer.build_resume_context(context)
        changes = layer.build_change_summary("today")
        suggestions = layer.get_semantic_suggestions(context)
    """

    def __init__(self, thread_engine=None, time_engine=None,
                 metadata_store=None, event_logger=None):
        self._threads = thread_engine
        self._time = time_engine
        self._metadata = metadata_store
        self._logger = event_logger

    # ── Continue / Resume ─────────────────────────────────────────────────

    def build_resume_context(self, context: Dict[str, Any] = None) -> Dict[str, Any]:
        """Build a semantic resume context for 'continue' / 'resume work'.

        Returns:
          - thread_name: str
          - thread_summary: str
          - key_files: list[str]
          - suggested_action: str
          - confidence: float
          - workspace: str
        """
        context = context or {}

        if not self._threads:
            return {"thread_name": "", "confidence": 0.0}

        threads = self._threads.list_threads(limit=20)
        if not threads:
            return {"thread_name": "", "confidence": 0.0}

        def score(t):
            return t.get("usage_score", 0.5) * t.get("freshness_score", 1.0) * t.get("coherence_score", 1.0)

        best_thread = max(threads, key=score)

        if best_thread.get("coherence_score", 1.0) < 0.4:
            return {"thread_name": "", "confidence": 0.0}

        thread_id = best_thread["thread_id"]
        key_files = best_thread.get("key_files", [])
        summary = self._threads.summarize_thread(thread_id)

        return {
            "thread_id": thread_id,
            "thread_name": best_thread.get("thread_name", ""),
            "thread_summary": summary,
            "key_files": key_files[:5],
            "key_file_names": [os.path.basename(f) for f in key_files[:5]],
            "file_count": best_thread.get("file_count", 0),
            "confidence": best_thread.get("confidence", 0.5),
            "workspace": best_thread.get("dominant_workspace", ""),
            "last_active": best_thread.get("last_active", 0),
            "suggested_action": f"Continue the {best_thread.get('thread_name', 'current')} work",
        }

    # ── What Changed ──────────────────────────────────────────────────────

    def build_change_summary(
        self, time_window: str = "today", context: Dict = None
    ) -> Dict[str, Any]:
        """Build a semantic change summary for a time window.

        Groups changes by thread instead of just listing files.
        """
        context = context or {}

        result = {
            "time_window": time_window,
            "threads": [],
            "ungrouped_files": [],
            "total_files": 0,
        }

        if not self._time:
            return result

        files = self._time.get_view(time_window, limit=50)
        result["total_files"] = len(files)

        # Group by thread
        thread_map: Dict[str, List[Dict]] = {}
        ungrouped = []

        for f in files:
            tid = f.get("thread_id", "")
            if tid:
                if tid not in thread_map:
                    thread_map[tid] = []
                thread_map[tid].append(f)
            else:
                ungrouped.append(f)

        # Build thread summaries
        for tid, tfiles in thread_map.items():
            thread = self._threads.get_thread(tid) if self._threads else None
            thread_name = thread.get("thread_name", tid) if thread else tid
            file_names = [os.path.basename(f["canonical_path"]) for f in tfiles[:5]]
            result["threads"].append({
                "thread_id": tid,
                "thread_name": thread_name,
                "file_count": len(tfiles),
                "key_files": file_names,
                "summary": f"Changes in {thread_name}: {', '.join(file_names[:3])}",
            })

        result["ungrouped_files"] = [
            os.path.basename(f["canonical_path"]) for f in ungrouped[:5]
        ]

        return result

    # ── Suggestions ───────────────────────────────────────────────────────

    def get_semantic_suggestions(
        self, context: Dict[str, Any] = None, memory: Dict = None,
        limit: int = 5,
    ) -> List[Dict[str, Any]]:
        """Generate thread-based suggestions instead of raw file suggestions.

        Suggestion types:
          - continue_thread: resume active thread
          - summarize_thread: summarize recent thread changes
          - review_thread_changes: review changes in a thread
          - open_related_thread_files: open related files
          - connect_goal_to_thread: link a goal to a thread
        """
        context = context or {}
        suggestions = []

        if not self._threads:
            return suggestions

        threads = self._threads.list_threads(limit=5)

        for t in threads:
            confidence = t.get("confidence", 0.0)
            coherence = t.get("coherence_score", 1.0)
            if confidence < 0.3 or coherence < 0.5:
                continue

            name = t.get("thread_name", "")
            tid = t["thread_id"]

            # Continue thread
            if confidence >= 0.5:
                suggestions.append({
                    "type": "continue_thread",
                    "label": f"Continue {name} work",
                    "thread_id": tid,
                    "thread_name": name,
                    "confidence": confidence,
                    "action_type": "open_thread",
                    "payload": {"thread_id": tid},
                })

            # Summarize thread
            if t.get("file_count", 0) >= 3:
                suggestions.append({
                    "type": "summarize_thread",
                    "label": f"Summarize {name} changes",
                    "thread_id": tid,
                    "thread_name": name,
                    "confidence": confidence * 0.8,
                    "action_type": "summarize",
                    "payload": {"thread_id": tid},
                })

        # Sort by confidence and limit
        suggestions.sort(key=lambda x: -x.get("confidence", 0))
        return suggestions[:limit]

    # ── Launcher / Search ─────────────────────────────────────────────────

    def resolve_thread_query(self, query: str) -> Optional[Dict]:
        """Resolve a natural language query to a semantic thread.

        Returns thread result card or None.
        """
        if not self._threads or not query:
            return None

        q_lower = query.lower().strip()

        # Direct thread name match
        threads = self._threads.list_threads(limit=20)
        for t in threads:
            name = t.get("thread_name", "").lower()
            slug = t.get("slug", "").lower()
            if name and (name in q_lower or q_lower in name):
                return self._build_thread_card(t)
            if slug and (slug in q_lower or q_lower in slug):
                return self._build_thread_card(t)

        # "continue" / "resume" → active thread
        resume_keywords = {"continue", "resume", "resume work", "what was i doing",
                          "open last thread", "continue work"}
        if q_lower in resume_keywords:
            active = self._threads.get_active_thread({})
            if active:
                return self._build_thread_card(active)

        return None

    def _build_thread_card(self, thread: Dict) -> Dict:
        """Build a thread result card for launcher/search."""
        return {
            "type": "thread_result",
            "thread_id": thread["thread_id"],
            "thread_name": thread.get("thread_name", ""),
            "summary": thread.get("summary", ""),
            "file_count": thread.get("file_count", 0),
            "key_files": thread.get("key_files", []),
            "last_active": thread.get("last_active", 0),
            "confidence": thread.get("confidence", 0.0),
            "actions": ["continue", "summarize", "show_files"],
        }

    # ── Workspace Integration ─────────────────────────────────────────────

    def get_workspace_threads(self, workspace_id: str = "") -> List[Dict]:
        """Get threads associated with a workspace."""
        if not self._threads:
            return []

        threads = self._threads.list_threads(limit=20)
        return [
            t for t in threads
            if t.get("dominant_workspace", "") == workspace_id or not workspace_id
        ]

    def detect_workspace_thread_drift(self, context: Dict) -> Optional[Dict]:
        """Detect if current activity doesn't match workspace theme."""
        if not self._threads:
            return None

        workspace = context.get("workspace", "")
        active = self._threads.get_active_thread(context)

        if active and workspace:
            thread_ws = active.get("dominant_workspace", "")
            if thread_ws and thread_ws != workspace:
                return {
                    "drift_detected": True,
                    "current_workspace": workspace,
                    "thread_workspace": thread_ws,
                    "thread_name": active.get("thread_name", ""),
                    "suggestion": f"You're in {workspace}, but current work looks like {active.get('thread_name', '')}. Switch workspace?",
                }

        return None

    # ── Goal Integration ──────────────────────────────────────────────────

    def map_goal_to_threads(self, goal_text: str) -> List[Dict]:
        """Find threads that match a goal description."""
        if not self._threads or not goal_text:
            return []

        threads = self._threads.list_threads(limit=20)
        q_lower = goal_text.lower()
        matches = []

        for t in threads:
            name = t.get("thread_name", "").lower()
            summary = t.get("summary", "").lower()

            # Simple keyword overlap scoring
            score = 0.0
            for word in q_lower.split():
                if len(word) > 3:
                    if word in name:
                        score += 0.3
                    if word in summary:
                        score += 0.1

            if score > 0.1:
                matches.append({
                    **t,
                    "goal_match_score": round(score, 3),
                })

        matches.sort(key=lambda x: -x["goal_match_score"])
        return matches[:5]

    def get_goal_progress_from_threads(self, goal_text: str) -> Dict:
        """Get progress evidence for a goal from semantic threads."""
        matched = self.map_goal_to_threads(goal_text)
        if not matched:
            return {"goal": goal_text, "threads": [], "progress_summary": ""}

        summaries = []
        for t in matched[:3]:
            name = t.get("thread_name", "")
            files = t.get("file_count", 0)
            summaries.append(f"{name} ({files} files)")

        return {
            "goal": goal_text,
            "threads": matched[:3],
            "progress_summary": f"Related work: {', '.join(summaries)}",
        }
