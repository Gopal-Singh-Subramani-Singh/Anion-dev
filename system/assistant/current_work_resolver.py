#!/usr/bin/env python3
"""
assistant/current_work_resolver.py — Phase VISIBILITY: Current Work resolver

Resolves the "Current Work" semantic anchor for the UI. Tries multiple
sources in order and falls back to a clean empty state. Never returns
"Unknown Thread".

API
---
CurrentWorkResolver(ctx_provider).resolve(context) -> dict
CurrentWorkResolver.recover_active_thread() -> dict | None
CurrentWorkResolver.build_empty_current_work() -> dict

Recovery cascade (first hit wins):
    1. active semantic thread (thread_engine / thread_ux)
    2. last session checkpoint (continuity)
    3. current workspace thread
    4. recent edited files → infer thread
    5. cross-device recent thread
    6. fallback empty state
"""

from __future__ import annotations

import logging
import os
import time
from typing import Any

logger = logging.getLogger("anion.current_work")


class CurrentWorkResolver:
    """Resolve a real Current Work surface. Never fakes data."""

    def __init__(self, providers: dict[str, Any] | None = None):
        """
        Parameters
        ----------
        providers : dict | None
            Optional dict of named providers. Recognised keys:
                thread_engine
                thread_ux
                continuity
                workspace
                fs_recent
                cross_device
                pinned_files
                truth_guard
        """
        self.providers = providers or {}

    # ── Public ──────────────────────────────────────────────────────────

    def resolve(self, context: dict[str, Any] | None = None) -> dict[str, Any]:
        """Resolve current work using the recovery cascade.

        Always returns a dict that satisfies the truth contract.
        """
        context = context or {}

        for step_name, step in (
            ("active_thread", self._from_active_thread),
            ("last_session", self._from_last_session),
            ("workspace", self._from_workspace),
            ("recent_files", self._from_recent_files),
            ("cross_device", self._from_cross_device),
        ):
            try:
                result = step(context)
            except Exception as exc:
                logger.debug("CurrentWork resolver step %s failed: %s", step_name, exc)
                result = None
            if result:
                return self._enforce(result, step_name)

        return self.build_empty_current_work()

    def recover_active_thread(self) -> dict[str, Any] | None:
        """Try thread_engine then thread_ux to recover an active thread."""
        try:
            return self._from_active_thread({})
        except Exception:
            return None

    def build_empty_current_work(self) -> dict[str, Any]:
        """Honest empty state — never 'Unknown Thread'."""
        return {
            "kind": "current_work",
            "title": "No active thread yet.",
            "summary": "Start working and Anion will form one automatically.",
            "thread": None,
            "goal": None,
            "continuity": None,
            "related_files": [],
            "suggestion": None,
            "cross_device": None,
            "source_engine": "empty_state",
            "source_id": "",
            "truth": "empty",
            "last_updated": _utc_now(),
            "confidence": 1.0,
            "why": ["No semantic thread, recent files, or cross-device activity yet."],
        }

    # ── Recovery steps ─────────────────────────────────────────────────

    def _from_active_thread(self, context: dict[str, Any]) -> dict[str, Any] | None:
        thread_ux = self.providers.get("thread_ux")
        if thread_ux:
            try:
                label = thread_ux.get_ambient_thread_label(context)
                if label and label.strip().lower() not in {"", "unknown thread"}:
                    return {
                        "kind": "current_work",
                        "title": label,
                        "summary": context.get("active_thread_summary", ""),
                        "thread": {"name": label, "status": "active"},
                        "goal": self._lookup_goal(context),
                        "continuity": self._lookup_continuity(context),
                        "related_files": self._lookup_related_files(context, label),
                        "suggestion": self._lookup_suggestion(context, label),
                        "cross_device": self._lookup_cross_device(context),
                        "source_engine": "semantic_threads",
                        "source_id": context.get("thread_id", ""),
                        "confidence": 0.9,
                        "why": ["Resolved from active ambient semantic thread."],
                    }
            except Exception as exc:
                logger.debug("thread_ux ambient label failed: %s", exc)

        thread_engine = self.providers.get("thread_engine")
        if thread_engine and hasattr(thread_engine, "list_threads"):
            try:
                threads = thread_engine.list_threads(limit=5) or []
                active = [
                    t
                    for t in threads
                    if (t.get("is_active") or t.get("status") == "active")
                ]
                t = active[0] if active else (threads[0] if threads else None)
                if t:
                    name = (
                        t.get("name")
                        or t.get("label")
                        or t.get("slug")
                        or ""
                    )
                    name = name.strip() or "Untitled thread"
                    if name.lower() == "unknown thread":
                        return None
                    return {
                        "kind": "current_work",
                        "title": name,
                        "summary": t.get("summary", ""),
                        "thread": {
                            "id": t.get("thread_id") or t.get("id", ""),
                            "name": name,
                            "status": t.get("status", "active" if active else "weak"),
                            "key_files": t.get("files", []),
                        },
                        "goal": self._lookup_goal(context),
                        "continuity": self._lookup_continuity(context),
                        "related_files": t.get("files", [])[:8],
                        "suggestion": self._lookup_suggestion(context, name),
                        "cross_device": self._lookup_cross_device(context),
                        "source_engine": "semantic_threads",
                        "source_id": t.get("thread_id") or t.get("id", ""),
                        "confidence": 0.8 if active else 0.5,
                        "why": [
                            "Resolved from semantic_threads engine."
                            if active
                            else "No active thread; recovered most recent thread."
                        ],
                    }
            except Exception as exc:
                logger.debug("thread_engine list_threads failed: %s", exc)
        return None

    def _from_last_session(self, context: dict[str, Any]) -> dict[str, Any] | None:
        continuity = self.providers.get("continuity")
        if not continuity or not hasattr(continuity, "summary"):
            return None
        try:
            summary = continuity.summary() or {}
        except Exception:
            return None
        last_summary = summary.get("summary") or summary.get("last_session_summary")
        if not last_summary:
            return None
        title = summary.get("thread_label") or "Continue from last session"
        return {
            "kind": "current_work",
            "title": title,
            "summary": last_summary,
            "thread": {"name": title, "status": "weak"},
            "goal": self._lookup_goal(context),
            "continuity": {"last_session": last_summary},
            "related_files": summary.get("related_files", [])[:8],
            "suggestion": {
                "label": "Continue last session",
                "reason": "Picked up from continuity checkpoint.",
            },
            "cross_device": None,
            "source_engine": "continuity",
            "source_id": summary.get("session_id", ""),
            "confidence": 0.6,
            "why": ["Recovered from continuity / last session checkpoint."],
        }

    def _from_workspace(self, context: dict[str, Any]) -> dict[str, Any] | None:
        ws = (
            context.get("workspace")
            or context.get("workspace_name")
            or (self.providers.get("workspace") or {}).get("name", "")
            if isinstance(self.providers.get("workspace"), dict)
            else context.get("workspace")
        )
        if not ws:
            return None
        return {
            "kind": "current_work",
            "title": f"Working in {ws}",
            "summary": "",
            "thread": {"name": ws, "status": "weak"},
            "goal": self._lookup_goal(context),
            "continuity": None,
            "related_files": context.get("recent_files", [])[:5],
            "suggestion": {
                "label": "Resume work in this workspace",
                "reason": "Workspace anchor only.",
            },
            "cross_device": None,
            "source_engine": "semantic_threads",
            "source_id": str(ws),
            "confidence": 0.4,
            "why": ["Recovered from current workspace."],
        }

    def _from_recent_files(self, context: dict[str, Any]) -> dict[str, Any] | None:
        files: list[Any] = (
            context.get("recent_files")
            or context.get("files")
            or []
        )
        if not files:
            return None
        names: list[str] = []
        for f in files[:5]:
            if isinstance(f, dict):
                p = f.get("path") or f.get("name", "")
            else:
                p = str(f)
            if p:
                names.append(p)
        if not names:
            return None
        title = "Recent edits"
        return {
            "kind": "current_work",
            "title": title,
            "summary": ", ".join(os.path.basename(n) for n in names[:5]),
            "thread": {"name": title, "status": "weak"},
            "goal": self._lookup_goal(context),
            "continuity": None,
            "related_files": names,
            "suggestion": {
                "label": "Group these into a thread",
                "reason": "Inferred from recent file activity.",
            },
            "cross_device": None,
            "source_engine": "semantic_fs",
            "source_id": "recent_edits",
            "confidence": 0.35,
            "why": ["Inferred from recently edited files."],
        }

    def _from_cross_device(self, context: dict[str, Any]) -> dict[str, Any] | None:
        cd = self.providers.get("cross_device")
        if not cd or not hasattr(cd, "get_recent_thread"):
            return None
        try:
            recent = cd.get_recent_thread()
        except Exception:
            return None
        if not recent or not recent.get("name"):
            return None
        return {
            "kind": "current_work",
            "title": recent["name"],
            "summary": recent.get("summary", ""),
            "thread": {"name": recent["name"], "status": "remote"},
            "goal": None,
            "continuity": None,
            "related_files": recent.get("files", [])[:8],
            "suggestion": {
                "label": "Resume from other device",
                "reason": f"Active on {recent.get('device', 'another device')}.",
            },
            "cross_device": recent,
            "source_engine": "cross_device",
            "source_id": recent.get("id", ""),
            "confidence": 0.5,
            "why": ["Recovered from cross-device recent thread."],
        }

    # ── Auxiliary lookups ──────────────────────────────────────────────

    def _lookup_goal(self, context: dict[str, Any]) -> dict[str, Any] | None:
        goal = context.get("active_goal") or context.get("goal")
        if isinstance(goal, dict) and goal:
            return {
                "id": goal.get("id", ""),
                "title": goal.get("title", ""),
                "progress": goal.get("progress", 0),
                "next_step": goal.get("suggested_next") or goal.get("next_step", ""),
            }
        return None

    def _lookup_continuity(self, context: dict[str, Any]) -> dict[str, Any] | None:
        cont = context.get("continuity") or context.get("last_session")
        if isinstance(cont, dict) and cont:
            return cont
        if isinstance(cont, str) and cont:
            return {"last_session": cont}
        return None

    def _lookup_related_files(
        self, context: dict[str, Any], thread_label: str
    ) -> list[Any]:
        files = context.get("related_files") or context.get("recent_files") or []
        return files[:8]

    def _lookup_suggestion(
        self, context: dict[str, Any], thread_label: str
    ) -> dict[str, Any] | None:
        sug = context.get("suggestion") or context.get("active_suggestion")
        if isinstance(sug, dict) and sug:
            return sug
        return None

    def _lookup_cross_device(self, context: dict[str, Any]) -> dict[str, Any] | None:
        cd = context.get("cross_device")
        if isinstance(cd, dict) and cd:
            return cd
        return None

    # ── Truth contract ─────────────────────────────────────────────────

    def _enforce(self, card: dict[str, Any], step_name: str) -> dict[str, Any]:
        guard = self.providers.get("truth_guard")
        card.setdefault("source_engine", "semantic_threads")
        card.setdefault("truth", "real")
        card.setdefault("last_updated", _utc_now())
        card.setdefault("confidence", 0.5)
        card.setdefault("why", [f"Recovered via {step_name}"])
        if guard:
            try:
                return guard.enforce_truth_contract(card, card["source_engine"])
            except Exception:
                pass
        return card


def _utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
