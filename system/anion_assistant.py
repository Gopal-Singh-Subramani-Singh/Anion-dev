#!/usr/bin/env python3
from __future__ import annotations

import re
from typing import Dict

NOT_ENOUGH_CONTEXT = "I don't have enough context."
MAX_MESSAGE_CHARS = 1200

_QUERY_WORDS = (
    "what", "why", "how", "which", "when", "where", "who", "explain", "summarize",
    "status", "doing", "changed", "did you", "related files",
)
_COMMAND_WORDS = (
    "open", "run", "create", "delete", "rename", "move", "start", "stop", "execute",
    "show", "list", "search", "find", "trigger", "plan",
)


def bounded_message(text: str, max_chars: int = MAX_MESSAGE_CHARS) -> str:
    t = (text or "").strip()
    if len(t) <= max_chars:
        return t
    return t[:max_chars]


def classify_message_type(text: str) -> str:
    t = bounded_message(text).lower()
    if not t:
        return "query"
    has_query = ("?" in t) or any(w in t for w in _QUERY_WORDS)
    has_command = any(re.search(rf"\b{re.escape(w)}\b", t) for w in _COMMAND_WORDS)
    if has_query and has_command:
        return "hybrid"
    if has_command and not has_query:
        return "command"
    return "query"


def detect_query_topic(text: str) -> str:
    t = bounded_message(text).lower()
    if "what am i doing" in t:
        return "current_activity"
    if "what changed today" in t:
        return "today_changes"
    if "related files" in t:
        return "related_files"
    if "what did you just do" in t:
        return "last_action"
    return "general"


def build_action_suggestion(text: str, query_type: str) -> Dict[str, object]:
    q = bounded_message(text, 160)
    if query_type not in ("command", "hybrid"):
        return {}
    return {
        "title": f"Create execution plan for: {q}",
        "reason": "Action requests must go through intent planning, safety checks, and confirmation.",
        "confidence": 0.9 if query_type == "command" else 0.75,
    }
