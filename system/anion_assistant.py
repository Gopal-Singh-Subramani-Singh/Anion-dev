from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List
import time
import re


_QUERY_WORDS = (
    "what", "why", "how", "which", "when", "where", "who",
    "show", "list", "did", "doing", "changed", "related",
)
_ACTION_WORDS = (
    "open", "run", "execute", "create", "delete", "remove",
    "move", "rename", "start", "stop", "restart", "apply",
)


def classify_message(text: str) -> str:
    t = (text or "").strip().lower()
    if not t:
        return "query"
    has_query = any(w in t for w in _QUERY_WORDS) or t.endswith("?")
    has_action = bool(re.match(r"^\s*(please\s+)?(" + "|".join(_ACTION_WORDS) + r")\b", t)) or any(
        f" {w} " in f" {t} " for w in _ACTION_WORDS
    )
    if has_query and has_action:
        return "hybrid"
    if has_action:
        return "command"
    return "query"


def build_grounded_response(
    user_text: str,
    context: Dict[str, Any],
) -> str:
    memory = context.get("memory") or []
    semantic = context.get("semantic") or []
    history = context.get("history") or []
    behavior = context.get("behavior") or ""
    workspace = context.get("workspace") or ""

    if not memory and not semantic and not history and not behavior and not workspace:
        return "I don't have enough context."

    lines: List[str] = []
    lines.append(f"Question: {user_text.strip()}")
    if workspace:
        lines.append(f"- Workspace: {workspace}")
    if behavior:
        lines.append(f"- Behavior: {behavior}")
    if history:
        lines.append(f"- Recent actions: {len(history)} item(s)")
    if memory:
        lines.append(f"- Memory facts: {len(memory)} item(s)")
    if semantic:
        files = [str(r.get('path') or '') for r in semantic[:3] if isinstance(r, dict) and r.get("path")]
        if files:
            lines.append(f"- Related files: {', '.join(files)}")
    return "\n".join(lines)


def build_suggestions(query_type: str, context: Dict[str, Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    semantic = context.get("semantic") or []
    if semantic:
        first = semantic[0]
        path = str(first.get("path") or "")
        if path:
            out.append({
                "message": f"Open related file: {path}",
                "reason": "Top semantic match for the current question",
                "confidence": 0.78,
                "type": "related_file",
            })
    if query_type in ("command", "hybrid"):
        out.append({
            "message": "Create an execution plan via Intent Engine",
            "reason": "Action requests must go through planning and approval",
            "confidence": 0.9,
            "type": "action_plan",
        })
    return out[:3]


@dataclass
class SessionMemory:
    max_messages: int = 16
    max_chars: int = 1200
    messages: List[Dict[str, Any]] = field(default_factory=list)

    def add(self, role: str, text: str) -> None:
        safe = (text or "").strip()
        if len(safe) > self.max_chars:
            safe = safe[: self.max_chars] + "…"
        self.messages.append({
            "role": role,
            "text": safe,
            "ts": time.time(),
        })
        if len(self.messages) > self.max_messages:
            self.messages = self.messages[-self.max_messages:]
