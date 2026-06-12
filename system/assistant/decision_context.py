#!/usr/bin/env python3
"""
assistant/decision_context.py — Phase VISIBILITY: DecisionContext

The unified context object that every assistant-facing AI prompt MUST be
built from. No assistant-facing prompt may bypass DecisionContext.

DecisionContext aggregates:
    - current semantic thread
    - active goal
    - relevant memories / continuity
    - last session summary + recent generated summaries from DB
    - pinned files (chunked semantic snippets)
    - deep context (visible task summary, redacted)
    - cross-device state
    - resource / system state
    - active suggestions
    - the user's current input

API
---
DecisionContextBuilder(providers).build(user_input, context, memory) -> dict
DecisionContextBuilder.compact_for_prompt(decision_context) -> str
DecisionContextBuilder.compact_for_ui(decision_context) -> dict
DecisionContextBuilder.is_complete(decision_context) -> bool

Required keys on the returned context:
    user_input, active_thread, active_goal, relevant_memories,
    continuity, generated_summaries, pinned_files, deep_context,
    cross_device, resource_state, suggestions, workspace,
    source_engine, truth, last_updated, why
"""

from __future__ import annotations

import logging
import time
from typing import Any

logger = logging.getLogger("anion.decision_context")


REQUIRED_KEYS = [
    "user_input",
    "active_thread",
    "active_goal",
    "relevant_memories",
    "continuity",
    "generated_summaries",
    "pinned_files",
    "deep_context",
    "cross_device",
    "resource_state",
    "suggestions",
    "workspace",
]


class DecisionContextBuilder:
    """Build a DecisionContext from real Anion engines."""

    def __init__(self, providers: dict[str, Any] | None = None):
        """
        Parameters
        ----------
        providers : dict | None
            Optional providers (any subset). Recognised keys:
                thread_engine          — semantic threads engine
                thread_ux              — semantic thread UX
                goal_activation        — GoalActivationEngine
                memory_activation      — MemoryActivationEngine
                continuity             — continuity engine
                deep_context           — deep context engine
                cross_device           — cross-device transport
                resource_monitor       — resource monitor
                pinned_files_provider  — callable -> List[str] of pinned paths
                pinned_files_builder   — callable(query, paths) -> str
                suggestions            — suggestion engine
                current_work_resolver  — CurrentWorkResolver
                workspace_provider     — callable -> dict
                truth_guard            — TruthGuard
        """
        self.providers = providers or {}

    # ── Public API ─────────────────────────────────────────────────────

    def build(
        self,
        user_input: str | None = None,
        context: dict[str, Any] | None = None,
        memory: dict[str, Any] | None = None,
        source: str = "assistant",
    ) -> dict[str, Any]:
        """Build the unified DecisionContext.

        Parameters
        ----------
        user_input : str
            The user's current message/query.
        context : dict
            Existing live context (workspace, recent files, events, etc.).
        memory : dict
            Existing memory / facts.
        source : str
            Logical source label ('assistant', 'suggestion', 'nudge').
        """
        context = context or {}
        memory = memory or {}
        user_input = (user_input or "").strip()

        active_thread = self._build_active_thread(context)
        active_goal = self._build_active_goal(context)
        relevant_memories = self._build_relevant_memories(context, memory, user_input)
        continuity = self._build_continuity(context, memory)
        summaries = self._build_generated_summaries(context, memory)
        pinned = self._build_pinned_files(user_input)
        deep_ctx = self._build_deep_context(context)
        cross_dev = self._build_cross_device(context)
        resource_state = self._build_resource_state(context)
        suggestions = self._build_suggestions(context)
        workspace = self._build_workspace(context)
        current_work = self._build_current_work(context, active_thread, active_goal)

        why: list[str] = []
        if active_thread:
            why.append("active_thread present")
        if active_goal:
            why.append("active_goal present")
        if pinned and pinned.get("paths"):
            why.append(f"{len(pinned['paths'])} pinned files")
        if summaries:
            why.append(f"{len(summaries)} generated summaries")
        if user_input:
            why.append("user_input present")

        ctx = {
            "user_input": user_input,
            "active_thread": active_thread,
            "active_goal": active_goal,
            "relevant_memories": relevant_memories,
            "continuity": continuity,
            "generated_summaries": summaries,
            "pinned_files": pinned,
            "deep_context": deep_ctx,
            "cross_device": cross_dev,
            "resource_state": resource_state,
            "suggestions": suggestions,
            "workspace": workspace,
            "current_work": current_work,
            "source_engine": "decision_context",
            "source_id": source,
            "truth": "real" if (active_thread or pinned.get("paths") or summaries) else "empty",
            "last_updated": _utc_now(),
            "confidence": _confidence(active_thread, active_goal, pinned, summaries),
            "why": why or ["Empty DecisionContext"],
        }

        guard = self.providers.get("truth_guard")
        if guard:
            try:
                ctx = guard.enforce_truth_contract(ctx, "decision_context")
            except Exception as exc:
                logger.debug("TruthGuard enforce failed: %s", exc)

        return ctx

    def compact_for_prompt(self, ctx: dict[str, Any]) -> str:
        """Render a compact, prompt-ready Right-Now block (text)."""
        if not ctx:
            return ""

        lines: list[str] = ["Right now:"]

        thread = ctx.get("active_thread") or {}
        if thread.get("name"):
            tline = f"- Active thread: {thread['name']}"
            if thread.get("summary"):
                tline += f" — {_truncate(thread['summary'], 140)}"
            lines.append(tline)

        goal = ctx.get("active_goal") or {}
        if goal.get("title"):
            gline = f"- Active goal: {goal['title']}"
            if goal.get("next_step"):
                gline += f" (next: {_truncate(goal['next_step'], 80)})"
            lines.append(gline)

        cont = ctx.get("continuity") or {}
        last = cont.get("last_session") or cont.get("summary")
        if last:
            lines.append(f"- Last session: {_truncate(last, 160)}")

        summaries = ctx.get("generated_summaries") or []
        for s in summaries[:2]:
            if isinstance(s, dict) and s.get("text"):
                kind = s.get("kind", "summary")
                lines.append(f"- {kind}: {_truncate(s['text'], 140)}")

        memories = ctx.get("relevant_memories") or []
        for m in memories[:3]:
            if isinstance(m, dict) and m.get("text"):
                lines.append(f"- Memory: {_truncate(m['text'], 120)}")

        deep = ctx.get("deep_context") or {}
        deep_summary = deep.get("summary") or deep.get("visible_task")
        if deep_summary:
            lines.append(f"- Visible context: {_truncate(deep_summary, 140)}")

        cd = ctx.get("cross_device") or {}
        cd_hint = cd.get("resume_hint") or cd.get("message")
        if cd_hint and cd.get("configured"):
            lines.append(f"- Cross-device: {_truncate(cd_hint, 140)}")

        rs = ctx.get("resource_state") or {}
        if rs.get("level") and rs["level"] != "normal":
            lines.append(f"- System pressure: {rs['level']}")

        pinned = ctx.get("pinned_files") or {}
        if pinned.get("paths"):
            names = [p.rsplit("/", 1)[-1] for p in pinned["paths"][:6]]
            lines.append(f"- Pinned files: {', '.join(names)}")
            snippet = pinned.get("snippet", "")
            if snippet:
                lines.append(_truncate(snippet, 800))

        sugs = ctx.get("suggestions") or []
        if sugs:
            top = sugs[0]
            if isinstance(top, dict) and top.get("label"):
                lines.append(f"- Suggestion: {top['label']}")

        if ctx.get("user_input"):
            lines.append(f"\nUser request: {ctx['user_input']}")

        return "\n".join(lines)

    def compact_for_ui(self, ctx: dict[str, Any]) -> dict[str, Any]:
        """Render a compact UI summary of the DecisionContext."""
        if not ctx:
            return {"context_summary": "", "fields": []}
        thread = ctx.get("active_thread") or {}
        goal = ctx.get("active_goal") or {}
        return {
            "context_summary": ", ".join(
                p
                for p in [
                    thread.get("name", ""),
                    goal.get("title", ""),
                    f"{len((ctx.get('pinned_files') or {}).get('paths', []))} pinned",
                    f"{len(ctx.get('generated_summaries') or [])} summaries",
                ]
                if p
            ),
            "fields": [k for k in REQUIRED_KEYS if ctx.get(k)],
            "truth": ctx.get("truth", "empty"),
            "confidence": ctx.get("confidence", 0.0),
            "why": ctx.get("why", []),
        }

    def is_complete(self, ctx: dict[str, Any]) -> bool:
        """A DecisionContext is 'complete' if it has all required keys."""
        if not ctx:
            return False
        return all(k in ctx for k in REQUIRED_KEYS)

    # ── Builders ───────────────────────────────────────────────────────

    def _build_active_thread(self, context: dict[str, Any]) -> dict[str, Any]:
        cw = self.providers.get("current_work_resolver")
        if cw:
            try:
                resolved = cw.resolve(context)
                t = resolved.get("thread") or {}
                if t and t.get("name"):
                    out = dict(t)
                    out.setdefault("summary", resolved.get("summary", ""))
                    return out
            except Exception as exc:
                logger.debug("current_work_resolver.resolve failed: %s", exc)

        thread_engine = self.providers.get("thread_engine")
        if thread_engine and hasattr(thread_engine, "list_threads"):
            try:
                threads = thread_engine.list_threads(limit=5) or []
                active = [
                    t for t in threads if t.get("is_active") or t.get("status") == "active"
                ]
                if active:
                    t = active[0]
                    return {
                        "id": t.get("thread_id") or t.get("id", ""),
                        "name": (t.get("name") or t.get("label") or t.get("slug", "")).strip(),
                        "summary": t.get("summary", ""),
                        "key_files": t.get("files", []),
                    }
            except Exception:
                pass

        if context.get("thread_label"):
            return {"name": context["thread_label"], "summary": context.get("thread_summary", "")}
        return {}

    def _build_active_goal(self, context: dict[str, Any]) -> dict[str, Any]:
        ge = self.providers.get("goal_activation")
        if ge and hasattr(ge, "build_goal_context_block"):
            try:
                block = ge.build_goal_context_block(context) or {}
                if block.get("active_goal"):
                    return dict(block["active_goal"])
            except Exception:
                pass
        if isinstance(context.get("active_goal"), dict):
            return dict(context["active_goal"])
        return {}

    def _build_relevant_memories(
        self,
        context: dict[str, Any],
        memory: dict[str, Any],
        user_input: str,
    ) -> list[dict[str, Any]]:
        me = self.providers.get("memory_activation")
        if me and hasattr(me, "retrieve_relevant_memory"):
            try:
                items = me.retrieve_relevant_memory(context, query=user_input) or []
                if items:
                    return [m for m in items if isinstance(m, dict)]
            except Exception:
                pass
        if isinstance(memory.get("relevant_memories"), list):
            return memory["relevant_memories"]
        return []

    def _build_continuity(
        self, context: dict[str, Any], memory: dict[str, Any]
    ) -> dict[str, Any]:
        out: dict[str, Any] = {}
        cont = self.providers.get("continuity")
        if cont and hasattr(cont, "summary"):
            try:
                s = cont.summary() or {}
                if s:
                    out.update({
                        "last_session": s.get("summary") or s.get("last_session_summary", ""),
                        "unfinished": s.get("unfinished", ""),
                        "patterns": s.get("patterns", []),
                    })
            except Exception:
                pass
        if not out and memory.get("last_session_summary"):
            out["last_session"] = memory["last_session_summary"]
        if not out and isinstance(context.get("continuity"), dict):
            out.update(context["continuity"])
        return out

    def _build_generated_summaries(
        self, context: dict[str, Any], memory: dict[str, Any]
    ) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        cont = self.providers.get("continuity")
        if cont and hasattr(cont, "list_summaries"):
            try:
                items = cont.list_summaries(limit=10) or []
                for it in items:
                    if isinstance(it, dict):
                        out.append({
                            "kind": it.get("kind", "session_summary"),
                            "text": it.get("text") or it.get("summary", ""),
                            "created_at": it.get("created_at", ""),
                            "thread_id": it.get("thread_id", ""),
                        })
            except Exception:
                pass
        if not out and isinstance(context.get("generated_summaries"), list):
            for it in context["generated_summaries"]:
                if isinstance(it, dict):
                    out.append(it)
        if not out and isinstance(memory.get("recent_summaries"), list):
            for it in memory["recent_summaries"]:
                if isinstance(it, dict):
                    out.append(it)
                elif isinstance(it, str):
                    out.append({"kind": "summary", "text": it})
        return out

    def _build_pinned_files(self, user_input: str) -> dict[str, Any]:
        provider = self.providers.get("pinned_files_provider")
        builder = self.providers.get("pinned_files_builder")
        paths: list[str] = []
        snippet = ""
        if provider:
            try:
                res = provider() or []
                if isinstance(res, list):
                    paths = [p for p in res if isinstance(p, str) and p]
            except Exception:
                pass
        if not paths:
            return {"paths": [], "snippet": ""}
        if builder:
            try:
                snippet = builder(user_input or "", paths) or ""
            except Exception as exc:
                logger.debug("pinned_files_builder failed: %s", exc)
                snippet = ""
        else:
            try:
                from assistant.pinned_files import build_pinned_file_context
                snippet = build_pinned_file_context(user_input or "", paths)
            except Exception:
                snippet = ""
        return {"paths": paths, "snippet": snippet}

    def _build_deep_context(self, context: dict[str, Any]) -> dict[str, Any]:
        dc = self.providers.get("deep_context")
        out: dict[str, Any] = {}
        if dc and hasattr(dc, "get_visible_summary"):
            try:
                out["summary"] = dc.get_visible_summary() or ""
            except Exception:
                pass
        if not out:
            for k in ("deep_context", "visible_task", "active_window_summary"):
                if context.get(k):
                    out[k] = context[k]
        return out

    def _build_cross_device(self, context: dict[str, Any]) -> dict[str, Any]:
        cd = self.providers.get("cross_device")
        if cd and hasattr(cd, "summary"):
            try:
                s = cd.summary() or {}
                if s:
                    return s
            except Exception:
                pass
        if isinstance(context.get("cross_device"), dict):
            return context["cross_device"]
        return {"configured": False}

    def _build_resource_state(self, context: dict[str, Any]) -> dict[str, Any]:
        rm = self.providers.get("resource_monitor")
        if rm and hasattr(rm, "detect_pressure"):
            try:
                p = rm.detect_pressure() or {}
                return {
                    "level": p.get("level", "normal"),
                    "details": p,
                }
            except Exception:
                pass
        if isinstance(context.get("resource_state"), dict):
            return context["resource_state"]
        return {"level": "normal"}

    def _build_suggestions(self, context: dict[str, Any]) -> list[dict[str, Any]]:
        engine = self.providers.get("suggestions")
        if engine and hasattr(engine, "list_active"):
            try:
                items = engine.list_active(context) or []
                return [s for s in items if isinstance(s, dict)]
            except Exception:
                pass
        if isinstance(context.get("suggestions"), list):
            return [s for s in context["suggestions"] if isinstance(s, dict)]
        return []

    def _build_workspace(self, context: dict[str, Any]) -> dict[str, Any]:
        wp = self.providers.get("workspace_provider")
        if callable(wp):
            try:
                ws = wp() or {}
                if isinstance(ws, dict) and ws:
                    return ws
            except Exception:
                pass
        return {
            "name": context.get("workspace") or context.get("workspace_name", ""),
            "path": context.get("workspace_path", ""),
        }

    def _build_current_work(
        self,
        context: dict[str, Any],
        active_thread: dict[str, Any],
        active_goal: dict[str, Any],
    ) -> dict[str, Any]:
        cw = self.providers.get("current_work_resolver")
        if cw:
            try:
                return cw.resolve(context)
            except Exception:
                pass
        return {
            "title": active_thread.get("name", "") or "No active thread yet.",
            "thread": active_thread or None,
            "goal": active_goal or None,
            "source_engine": "current_work" if active_thread else "empty_state",
            "truth": "real" if active_thread else "empty",
        }


# ── Helpers ────────────────────────────────────────────────────────────


def _utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _truncate(s: str, n: int) -> str:
    if not s:
        return ""
    s = str(s)
    return s if len(s) <= n else s[: n - 1] + "…"


def _confidence(active_thread, active_goal, pinned, summaries) -> float:
    score = 0.0
    if active_thread:
        score += 0.4
    if active_goal:
        score += 0.2
    if pinned and pinned.get("paths"):
        score += 0.2
    if summaries:
        score += 0.2
    return min(1.0, score)


def assert_decision_context(ctx: dict[str, Any] | None) -> dict[str, Any]:
    """Hard guard: every assistant-facing prompt MUST pass DecisionContext.

    Raises ValueError if ctx is None / missing required keys.
    """
    if ctx is None:
        raise ValueError(
            "Assistant prompt requires DecisionContext (got None). "
            "No assistant-facing AI prompt may bypass DecisionContext."
        )
    if not isinstance(ctx, dict):
        raise ValueError(
            f"DecisionContext must be a dict, got {type(ctx).__name__}"
        )
    missing = [k for k in REQUIRED_KEYS if k not in ctx]
    if missing:
        raise ValueError(f"DecisionContext missing required keys: {missing}")
    return ctx
