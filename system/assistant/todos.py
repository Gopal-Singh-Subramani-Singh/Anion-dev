#!/usr/bin/env python3
"""
assistant/todos.py — Phase ARIA-ACTION: Todos engine

SQLite-backed. Optionally links each todo to active thread/goal/workspace
so the UI can surface them on the Focus page.

Public API
----------
TodoEngine.add(text, context=None) -> dict
TodoEngine.list(filter=None) -> list[dict]
TodoEngine.complete(todo_id) -> dict
TodoEngine.delete(todo_id) -> dict
TodoEngine.parse_natural(text) -> dict   # {action, text}
"""

from __future__ import annotations

import builtins
import re
import uuid
from typing import Any

from assistant.aria_db import _lock, _utc_now, get_conn

_ADD_TODO_RE = re.compile(
    r"^\s*(?:add|create|new)\s+todo[: ]+(.+)$",
    re.I,
)
_COMPLETE_RE = re.compile(
    r"^\s*(?:mark|complete|finish|done)\s+(.+?)(?:\s+done)?\s*$",
    re.I,
)
_LIST_RE = re.compile(
    r"^\s*(?:show|list|what\s+(?:are\s+)?(?:my\s+)?)\s*todos?\b",
    re.I,
)


def parse_natural(text: str) -> dict[str, Any]:
    """Detect a todo verb in free text. Returns {action, text}."""
    raw = text.strip()
    m = _ADD_TODO_RE.match(raw)
    if m:
        return {"action": "add", "text": m.group(1).strip()}

    m = _LIST_RE.match(raw)
    if m:
        return {"action": "list", "text": ""}

    m = _COMPLETE_RE.match(raw)
    if m:
        return {"action": "complete", "text": m.group(1).strip()}

    # Soft "todo: x"
    if raw.lower().startswith("todo:"):
        return {"action": "add", "text": raw.split(":", 1)[1].strip()}

    return {"action": "unknown", "text": raw}


class TodoEngine:
    """SQLite-backed todos engine."""

    def add(self, text: str, context: dict[str, Any] | None = None) -> dict[str, Any]:
        text = (text or "").strip()
        if not text:
            raise ValueError("todo text must be non-empty")

        ctx = context or {}
        linked_thread = self._first_str(ctx, ["active_thread", "thread_id", "thread_label"])
        if isinstance(linked_thread, dict):
            linked_thread = linked_thread.get("name") or linked_thread.get("id", "")
        linked_goal = self._first_str(ctx, ["active_goal", "goal_id", "goal_title"])
        if isinstance(linked_goal, dict):
            linked_goal = linked_goal.get("title") or linked_goal.get("id", "")
        linked_workspace = ctx.get("workspace") or ctx.get("workspace_name", "")

        tid = str(uuid.uuid4())
        row = {
            "id": tid,
            "text": text,
            "status": "open",
            "created_at": _utc_now(),
            "completed_at": None,
            "linked_thread": linked_thread or "",
            "linked_goal": linked_goal or "",
            "linked_workspace": linked_workspace or "",
            "source": ctx.get("source", "aria"),
        }
        with _lock:
            conn = get_conn()
            conn.execute(
                "INSERT INTO todos "
                "(id, text, status, created_at, completed_at, linked_thread, "
                " linked_goal, linked_workspace, source) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    row["id"], row["text"], row["status"], row["created_at"],
                    row["completed_at"], row["linked_thread"], row["linked_goal"],
                    row["linked_workspace"], row["source"],
                ),
            )
            conn.commit()
        return self._enrich(row)

    def list(self, filter: dict[str, Any] | None = None) -> builtins.list[dict[str, Any]]:
        f = filter or {}
        clauses: list[str] = []
        params: list[Any] = []
        if f.get("status"):
            clauses.append("status = ?")
            params.append(f["status"])
        if f.get("linked_thread"):
            clauses.append("linked_thread = ?")
            params.append(f["linked_thread"])
        if f.get("linked_goal"):
            clauses.append("linked_goal = ?")
            params.append(f["linked_goal"])
        sql = "SELECT * FROM todos"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY created_at DESC"

        with _lock:
            conn = get_conn()
            rows = conn.execute(sql, tuple(params)).fetchall()
            return [self._enrich(dict(r)) for r in rows]

    def complete(self, todo_id: str) -> dict[str, Any]:
        with _lock:
            conn = get_conn()
            cur = conn.execute(
                "UPDATE todos SET status = 'done', completed_at = ? "
                "WHERE id = ? AND status = 'open'",
                (_utc_now(), todo_id),
            )
            conn.commit()
            ok = cur.rowcount > 0
        return {
            "id": todo_id,
            "completed": ok,
            "message": "Marked done." if ok else "Todo not found or already done.",
        }

    def delete(self, todo_id: str) -> dict[str, Any]:
        with _lock:
            conn = get_conn()
            cur = conn.execute("DELETE FROM todos WHERE id = ?", (todo_id,))
            conn.commit()
            ok = cur.rowcount > 0
        return {"id": todo_id, "deleted": ok}

    @staticmethod
    def _enrich(row: dict[str, Any]) -> dict[str, Any]:
        out = dict(row)
        out.setdefault("source_engine", "todos")
        out.setdefault("truth", "real")
        return out

    @staticmethod
    def _first_str(d: dict[str, Any], keys: builtins.list[str]) -> Any:
        for k in keys:
            v = d.get(k)
            if v:
                return v
        return ""
