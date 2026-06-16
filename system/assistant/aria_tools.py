#!/usr/bin/env python3
"""
assistant/aria_tools.py — Phase ARIA-AGENTIC: Strict tool allowlist

This module defines the *only* tools that the agentic loop is ever
permitted to call. Anything not in this allowlist is rejected at the
dispatch layer regardless of what the LLM tries to invoke — this is the
safety boundary, not a soft policy.

Design constraints (these are enforced, not aspirational):

* No shell, no subprocess, no file write/delete, no network sockets,
  no email/SMS/social, no payments, no admin tools.
* Only deterministic wrappers around already-tested ARIA engines.
* Every tool has an explicit risk tier; medium/high tools never
  auto-execute — they fall through to the existing approval/plan path.
* All inputs are validated against the JSON schema before the handler
  sees them. Bad arguments → typed error returned to the LLM, never an
  unbounded execute.

Public surface
--------------
* ``TOOL_SCHEMAS``      — list[dict], the JSON-schema payload sent to Ollama.
* ``TOOL_ALLOWLIST``    — frozenset[str], canonical tool names.
* ``RISK_TIERS``        — dict[str, str], name → "low"|"medium"|"high".
* ``TOOL_DESCRIPTIONS`` — dict[str, str], for traces / UI.
* ``dispatch(name, args, action_engine)`` → ``ToolResult``
* ``validate_args(name, args)`` → ``(ok, error_or_normalized_args)``

The dispatcher refuses unknown tools, refuses tools whose argument
schema fails validation, and refuses risky tools (returns an
``approval_required`` ToolResult instead of executing).
"""

from __future__ import annotations

import datetime as _dt
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger("anion.aria_tools")


# ── Result schema ─────────────────────────────────────────────────────


@dataclass
class ToolResult:
    """The shape every tool returns. Sent back to the LLM as the next
    observation, and recorded in the trace."""

    ok: bool
    name: str
    output: dict[str, Any] = field(default_factory=dict)
    error: str = ""
    # When True the agentic loop must halt and surface an approval card
    # instead of feeding this back to the model.
    approval_required: bool = False
    risk: str = "low"

    def to_observation(self) -> str:
        """Compact JSON-ish text the LLM sees as the tool result."""
        import json

        if not self.ok:
            return json.dumps(
                {"ok": False, "tool": self.name, "error": self.error},
                ensure_ascii=False,
                default=str,
            )
        return json.dumps(
            {"ok": True, "tool": self.name, "output": self.output},
            ensure_ascii=False,
            default=str,
        )


# ── Tool catalog ──────────────────────────────────────────────────────


# Authoritative list. Adding to this list is the only way to expand
# what the agent can do.
TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "set_timer",
            "description": (
                "Start a real countdown timer that fires a desktop "
                "notification, a chime, and a voice announcement when "
                "it expires. Use for any 'set/start a timer for N "
                "minutes/hours' request."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "label": {
                        "type": "string",
                        "description": (
                            "Short label for the timer (e.g. 'Focus', "
                            "'Tea'). Default 'Timer'."
                        ),
                    },
                    "duration_seconds": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 24 * 3600,
                        "description": "Duration in seconds, 1..86400.",
                    },
                },
                "required": ["duration_seconds"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_reminder",
            "description": (
                "Schedule a one-shot reminder. ARIA will surface a "
                "desktop notification + voice at the specified time."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {
                        "type": "string",
                        "description": "What to remind the user about.",
                    },
                    "when_iso": {
                        "type": "string",
                        "description": (
                            "Absolute UTC ISO timestamp "
                            "(YYYY-MM-DDTHH:MM:SS). Either when_iso or "
                            "in_seconds is required."
                        ),
                    },
                    "in_seconds": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 30 * 86400,
                        "description": "Relative offset from now, 1..2592000.",
                    },
                },
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_todo",
            "description": (
                "Add a todo item, optionally linked to the active "
                "thread. Use only when the user explicitly asks to "
                "track a task."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                },
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "mark_todo_done",
            "description": "Mark an open todo done by substring match.",
            "parameters": {
                "type": "object",
                "properties": {"match": {"type": "string"}},
                "required": ["match"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_todos",
            "description": "Return the user's open todos.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_active_timers",
            "description": (
                "Return all currently-running timers (label, remaining "
                "seconds, ends_at). Use before cancel_timer to find the "
                "right one when the user is vague."
            ),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "cancel_timer",
            "description": (
                "Cancel a running timer. Match by id (preferred, from "
                "list_active_timers) or by case-insensitive label "
                "substring."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "match": {
                        "type": "string",
                        "description": "Label substring (e.g. 'focus').",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_pending_reminders",
            "description": (
                "Return all pending reminders (id, text, due_at). Use "
                "before cancel_reminder to find the right one."
            ),
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "cancel_reminder",
            "description": (
                "Cancel a pending reminder. Match by id (preferred, "
                "from list_pending_reminders) or by case-insensitive "
                "text substring."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "match": {"type": "string"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_pinned_file",
            "description": (
                "Read a chunk of one of the user's pinned files for "
                "summarising or answering a question about it. "
                "**Local-route only — this tool is not available when "
                "the model is running in the cloud.** Returns up to "
                "max_chars characters from the path; the caller should "
                "use this to ground its answer, not to dump the whole "
                "file."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "max_chars": {
                        "type": "integer",
                        "minimum": 100,
                        "maximum": 8000,
                        "description": "Default 2000.",
                    },
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": (
                "Read current weather. Returns 'unavailable' if no "
                "weather provider is configured — DO NOT fabricate."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "location": {
                        "type": "string",
                        "description": (
                            "Optional city/place name; default uses "
                            "the configured user location."
                        ),
                    }
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_app",
            "description": (
                "Launch a known desktop app. Allowlist: vs code, "
                "code, terminal, browser, file manager, files. Use "
                "open_url for websites."
            ),
            "parameters": {
                "type": "object",
                "properties": {"app": {"type": "string"}},
                "required": ["app"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_url",
            "description": (
                "Open an http(s) URL in the user's default browser. "
                "Only http/https; no javascript:, data:, file:."
            ),
            "parameters": {
                "type": "object",
                "properties": {"url": {"type": "string"}},
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_web",
            "description": "Open a web search for the given query.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "play_media",
            "description": (
                "Play a song or video on YouTube (finds the first match "
                "and autoplays it). Use for 'play X', 'put on X', "
                "'watch X', 'listen to X'."
            ),
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remember_fact",
            "description": (
                "Persist a fact the user wants ARIA to remember "
                "(preferences, details). Use for 'remember that …', "
                "'keep in mind …', 'don't forget …'."
            ),
            "parameters": {
                "type": "object",
                "properties": {"content": {"type": "string"}},
                "required": ["content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "recall_fact",
            "description": (
                "Look up facts ARIA stored earlier. Returns matches or "
                "an empty list — DO NOT fabricate when empty."
            ),
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_note",
            "description": "Save a short note for the user.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "body": {"type": "string"},
                },
                "required": ["title"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_notes",
            "description": "List the user's saved notes.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": (
                "Read a chunk of a text file by absolute path to answer a "
                "question about it. Access is capability-gated: sensitive "
                "locations (~/.ssh, key stores, …) are refused. Returns up to "
                "max_chars characters — ground your answer in it, don't dump it."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "max_chars": {
                        "type": "integer",
                        "minimum": 100,
                        "maximum": 8000,
                        "description": "Default 2000.",
                    },
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_service",
            "description": (
                "Open a known web service in the browser, optionally with "
                "a query. Services: gmail, calendar, maps, drive, youtube, "
                "github, translate. Use open_url for any other site."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "service": {"type": "string"},
                    "query": {"type": "string"},
                },
                "required": ["service"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "request_clarification",
            "description": (
                "Use when the user's request is ambiguous and you "
                "would otherwise have to guess. Halts the loop and "
                "surfaces the question to the user."
            ),
            "parameters": {
                "type": "object",
                "properties": {"question": {"type": "string"}},
                "required": ["question"],
            },
        },
    },
]


TOOL_ALLOWLIST: frozenset = frozenset(t["function"]["name"] for t in TOOL_SCHEMAS)

TOOL_DESCRIPTIONS: dict[str, str] = {
    t["function"]["name"]: t["function"]["description"] for t in TOOL_SCHEMAS
}

# Risk tiers — used by the loop to decide auto-exec vs. approval-card.
RISK_TIERS: dict[str, str] = {
    "set_timer": "low",
    "set_reminder": "low",
    "add_todo": "low",
    "mark_todo_done": "low",
    "list_todos": "low",
    "list_active_timers": "low",
    "cancel_timer": "low",
    "list_pending_reminders": "low",
    "cancel_reminder": "low",
    "read_pinned_file": "low",
    "get_weather": "low",
    "open_app": "low",
    "open_url": "low",          # safety re-checked at exec time via is_safe_url
    "search_web": "low",
    "play_media": "low",
    "remember_fact": "low",
    "recall_fact": "low",
    "create_note": "low",
    "list_notes": "low",
    "read_file": "low",
    "open_service": "low",
    "request_clarification": "low",
}


# Tools that can never auto-execute even if the LLM asks. Empty today,
# but the dispatcher consults it so future expansion is one-line.
NEVER_AUTO: frozenset = frozenset()


# Tools that may *only* be called when the agentic loop is running on
# the local provider. The dispatcher refuses these on cloud routes
# (defense in depth — the catalog is also filtered before being sent
# to the cloud, but we re-check here in case anything ever leaks).
LOCAL_ONLY_TOOLS: frozenset = frozenset({"read_pinned_file"})

# Small local models (e.g. llama3.2:3b) can't prefill 22 tool schemas fast
# enough on CPU, so the local route gets a lean, high-value subset. The cloud
# model gets the full catalog.
LOCAL_LEAN_TOOLS: frozenset = frozenset({
    "read_file", "read_pinned_file", "recall_fact", "remember_fact",
    "create_note", "search_web", "open_app", "open_url", "set_timer",
    "request_clarification",
})


def schemas_for_route(route: str) -> list[dict[str, Any]]:
    """Return the subset of tool schemas appropriate for ``route``.

    ``route`` is one of ``"cloud"`` or ``"local"``. Local-only tools are
    omitted from the cloud catalog. The allow/deny decision is delegated to
    the declarative capability matrix (Tier 1, Step 3); :data:`LOCAL_ONLY_TOOLS`
    remains as the matrix's default seed and a back-compat export.
    """
    try:
        from anion_capability import get_capabilities
        caps = get_capabilities()
        schemas = [
            s for s in TOOL_SCHEMAS
            if caps.tool_allowed(s["function"]["name"], route=route).allowed
        ]
    except Exception:
        # Fail safe to the hard-coded set if the matrix is unavailable.
        if route == "cloud":
            schemas = [
                s for s in TOOL_SCHEMAS
                if s["function"]["name"] not in LOCAL_ONLY_TOOLS
            ]
        else:
            schemas = list(TOOL_SCHEMAS)
    if route == "local":
        schemas = [s for s in schemas if s["function"]["name"] in LOCAL_LEAN_TOOLS]
    return schemas


# ── Argument validation ─────────────────────────────────────────────


_URL_OK = re.compile(r"^https?://[a-zA-Z0-9.-]+(?:[:/].*)?$")


def validate_args(
    name: str, args: dict[str, Any]
) -> tuple[bool, Any]:
    """Return ``(True, normalized_args)`` or ``(False, error_message)``.

    This is the second line of defence after the LLM produces a tool
    call: we never trust the LLM's arguments and re-validate every
    field by hand here even though we also send the JSON schema.
    """
    if not isinstance(args, dict):
        return False, f"arguments for '{name}' must be a JSON object"

    if name == "set_timer":
        try:
            dur = int(args.get("duration_seconds", 0))
        except (TypeError, ValueError):
            return False, "duration_seconds must be an integer"
        if not 1 <= dur <= 24 * 3600:
            return False, "duration_seconds must be between 1 and 86400"
        label = str(args.get("label", "") or "").strip()[:40] or "Timer"
        return True, {"label": label, "duration_seconds": dur}

    if name == "set_reminder":
        text = str(args.get("text", "") or "").strip()
        if not text:
            return False, "text is required"
        if "in_seconds" in args:
            try:
                ins = int(args["in_seconds"])
            except (TypeError, ValueError):
                return False, "in_seconds must be an integer"
            if not 1 <= ins <= 30 * 86400:
                return False, "in_seconds must be between 1 and 2592000"
            when = _dt.datetime.now() + _dt.timedelta(seconds=ins)
            return True, {"text": text[:280], "when": when}
        if "when_iso" in args:
            try:
                # Accept either UTC-Z or naive ISO-8601.
                raw = str(args["when_iso"]).strip().rstrip("Z")
                when = _dt.datetime.fromisoformat(raw)
            except Exception:
                return False, "when_iso must be ISO-8601 (YYYY-MM-DDTHH:MM:SS)"
            if when <= _dt.datetime.now() - _dt.timedelta(seconds=2):
                return False, "when_iso must be in the future"
            return True, {"text": text[:280], "when": when}
        return False, "either when_iso or in_seconds is required"

    if name == "add_todo":
        text = str(args.get("text", "") or "").strip()
        if not text:
            return False, "text is required"
        return True, {"text": text[:280]}

    if name == "mark_todo_done":
        match = str(args.get("match", "") or "").strip()
        if not match:
            return False, "match is required"
        return True, {"match": match[:280]}

    if name == "list_todos":
        return True, {}

    if name == "list_active_timers":
        return True, {}

    if name == "cancel_timer":
        tid = str(args.get("id") or "").strip() or None
        match = str(args.get("match") or "").strip() or None
        if not tid and not match:
            return False, "either id or match is required"
        return True, {"id": tid, "match": (match[:80] if match else None)}

    if name == "list_pending_reminders":
        return True, {}

    if name == "cancel_reminder":
        rid = str(args.get("id") or "").strip() or None
        match = str(args.get("match") or "").strip() or None
        if not rid and not match:
            return False, "either id or match is required"
        return True, {"id": rid, "match": (match[:120] if match else None)}

    if name == "read_pinned_file":
        path = str(args.get("path") or "").strip()
        if not path:
            return False, "path is required"
        try:
            mc = int(args.get("max_chars") or 2000)
        except (TypeError, ValueError):
            return False, "max_chars must be an integer"
        if not 100 <= mc <= 8000:
            return False, "max_chars must be between 100 and 8000"
        return True, {"path": path[:1024], "max_chars": mc}

    if name == "get_weather":
        loc = args.get("location") or None
        if loc is not None:
            loc = str(loc).strip()[:80] or None
        return True, {"location": loc}

    if name == "open_app":
        app = str(args.get("app", "") or "").strip().lower()
        if not app:
            return False, "app is required"
        # Allowlist mirrors aria_actions._KNOWN_APPS.
        allowed = {
            "vs code", "vscode", "code", "terminal", "browser",
            "file manager", "files", "model hub", "anion brain",
        }
        if app not in allowed:
            return False, f"app '{app}' is not allowed"
        return True, {"app": app}

    if name == "open_url":
        url = str(args.get("url", "") or "").strip()
        if not _URL_OK.match(url):
            return False, "url must be http(s):// only"
        return True, {"url": url[:1024]}

    if name == "search_web":
        q = str(args.get("query", "") or "").strip()
        if not q:
            return False, "query is required"
        return True, {"query": q[:300]}

    if name == "play_media":
        q = str(args.get("query", "") or "").strip()
        if not q:
            return False, "query is required"
        return True, {"query": q[:200]}

    if name == "remember_fact":
        c = str(args.get("content", "") or "").strip()
        if not c:
            return False, "content is required"
        return True, {"content": c[:500]}

    if name == "recall_fact":
        q = str(args.get("query", "") or "").strip()
        if not q:
            return False, "query is required"
        return True, {"query": q[:200]}

    if name == "create_note":
        title = str(args.get("title", "") or "").strip()
        if not title:
            return False, "title is required"
        return True, {"title": title[:120], "body": str(args.get("body", "") or "").strip()[:2000]}

    if name == "list_notes":
        return True, {}

    if name == "read_file":
        path = str(args.get("path") or "").strip()
        if not path:
            return False, "path is required"
        try:
            mc = int(args.get("max_chars") or 2000)
        except (TypeError, ValueError):
            return False, "max_chars must be an integer"
        if not 100 <= mc <= 8000:
            return False, "max_chars must be between 100 and 8000"
        return True, {"path": path[:1024], "max_chars": mc}

    if name == "open_service":
        svc = str(args.get("service", "") or "").strip().lower()
        if svc not in {"gmail", "calendar", "maps", "drive", "youtube", "github", "translate"}:
            return False, f"service '{svc}' is not supported"
        return True, {"service": svc, "query": str(args.get("query", "") or "").strip()[:200]}

    if name == "request_clarification":
        q = str(args.get("question", "") or "").strip()
        if not q:
            return False, "question is required"
        return True, {"question": q[:280]}

    return False, f"unknown tool '{name}'"


# ── Dispatcher ─────────────────────────────────────────────────────


def _service_url(svc: str, q: str) -> str:
    """Map a known service (+ optional query) to a concrete URL."""
    from urllib.parse import quote_plus
    qp = quote_plus(q)
    if svc == "gmail":
        return f"https://mail.google.com/mail/?view=cm&fs=1&su={qp}" if q else "https://mail.google.com"
    if svc == "calendar":
        return f"https://calendar.google.com/calendar/r/eventedit?text={qp}" if q else "https://calendar.google.com"
    if svc == "maps":
        return f"https://www.google.com/maps/search/{qp}" if q else "https://www.google.com/maps"
    if svc == "youtube":
        return f"https://www.youtube.com/results?search_query={qp}" if q else "https://www.youtube.com"
    if svc == "github":
        return f"https://github.com/search?q={qp}" if q else "https://github.com"
    if svc == "translate":
        return f"https://translate.google.com/?sl=auto&tl=en&text={qp}" if q else "https://translate.google.com"
    return "https://drive.google.com"  # drive


def dispatch(
    name: str,
    args: dict[str, Any],
    action_engine: Any,
    *,
    route: str = "cloud",
    pinned_provider: Callable[[], list[str]] | None = None,
) -> ToolResult:
    """Guardrail-enforced entry point for every agentic tool call.

    This is the load-bearing chokepoint (Tier 1, Step 4): every tool call
    passes through the unified guardrail — policy → capability → audit →
    execute — before reaching the real engines in :func:`_dispatch_impl`.
    Tools run locally, so the cloud-budget and redaction stages are no-ops
    here; what this adds is a tamper-evident audit trail and the declarative
    capability check on top of the existing allowlist defence.

    Fails open to direct execution only if the guardrail module can't be
    imported, so a packaging issue never disables ARIA's tools entirely.
    """
    try:
        from anion_guardrail import Action, get_guardrail
    except Exception:
        return _dispatch_impl(name, args, action_engine, route=route,
                              pinned_provider=pinned_provider)

    action = Action(
        kind=name, actor="aria", route=route, provider="local_ollama",
        intent=f"tool:{name}", payload={"args": args},
    )

    def _execute(_a: Action) -> ToolResult:
        return _dispatch_impl(name, args, action_engine, route=route,
                              pinned_provider=pinned_provider)

    result = get_guardrail().enforce(action, _execute)
    if not result.allowed:
        return ToolResult(ok=False, name=name, error=result.reason, risk="medium")
    return result.result


def _dispatch_impl(
    name: str,
    args: dict[str, Any],
    action_engine: Any,
    *,
    route: str = "cloud",
    pinned_provider: Callable[[], list[str]] | None = None,
) -> ToolResult:
    """Execute a single tool call against the underlying ARIA engines.

    Parameters
    ----------
    route:
        ``"cloud"`` or ``"local"``. Tools in :data:`LOCAL_ONLY_TOOLS`
        are refused with a structured error on cloud routes — that's a
        second line of defence after :func:`schemas_for_route` filters
        them out of the cloud catalog.
    pinned_provider:
        Optional callable returning the user's pinned-file paths.
        Required by ``read_pinned_file``; if missing the tool refuses
        rather than guessing.

    The dispatcher refuses unknown / disallowed / never-auto tools
    *before* anything is invoked. Every tool's success path goes
    through the same engines that the deterministic regex layer uses,
    so the agentic and non-agentic paths share the same audit trail
    and DB rows.
    """
    if name not in TOOL_ALLOWLIST:
        return ToolResult(
            ok=False,
            name=name,
            error=(
                f"Tool '{name}' is not in the ARIA allowlist. "
                "Only the published tools may be called."
            ),
            risk="high",
        )

    if name in NEVER_AUTO:
        return ToolResult(
            ok=False,
            name=name,
            error=f"Tool '{name}' requires explicit approval and cannot auto-execute.",
            approval_required=True,
            risk="high",
        )

    if name in LOCAL_ONLY_TOOLS and route != "local":
        return ToolResult(
            ok=False,
            name=name,
            error=(
                f"Tool '{name}' is local-route only and cannot be "
                "called when the agent is running on cloud."
            ),
            risk="medium",
        )

    ok, normalized = validate_args(name, args)
    if not ok:
        return ToolResult(
            ok=False, name=name, error=str(normalized), risk="low"
        )

    try:
        if name == "set_timer":
            rec = action_engine.timers.start_timer(
                label=normalized["label"],
                duration_seconds=normalized["duration_seconds"],
            )
            return ToolResult(
                ok=True,
                name=name,
                output={
                    "id": rec["id"],
                    "label": rec["label"],
                    "ends_at": rec["ends_at"],
                    "duration_seconds": rec["duration_seconds"],
                },
            )

        if name == "set_reminder":
            rec = action_engine.reminders.create_reminder(
                text=normalized["text"], when=normalized["when"]
            )
            return ToolResult(
                ok=True,
                name=name,
                output={
                    "id": rec["id"],
                    "text": rec["text"],
                    "due_at": rec["due_at"],
                },
            )

        if name == "add_todo":
            todo = action_engine.todos.add(normalized["text"])
            return ToolResult(
                ok=True,
                name=name,
                output={
                    "id": todo["id"],
                    "text": todo["text"],
                    "linked_thread": todo.get("linked_thread", ""),
                },
            )

        if name == "mark_todo_done":
            items = action_engine.todos.list({"status": "open"})
            target = next(
                (t for t in items if normalized["match"].lower() in t["text"].lower()),
                None,
            )
            if not target:
                return ToolResult(
                    ok=False, name=name, error="No matching open todo."
                )
            action_engine.todos.complete(target["id"])
            return ToolResult(
                ok=True,
                name=name,
                output={"id": target["id"], "text": target["text"]},
            )

        if name == "list_todos":
            items = action_engine.todos.list({"status": "open"})[:20]
            return ToolResult(
                ok=True,
                name=name,
                output={
                    "count": len(items),
                    "items": [{"id": t["id"], "text": t["text"]} for t in items],
                },
            )

        if name == "list_active_timers":
            items = action_engine.timers.list_timers(status="running")[:20]
            return ToolResult(
                ok=True,
                name=name,
                output={
                    "count": len(items),
                    "items": [
                        {
                            "id": t["id"],
                            "label": t["label"],
                            "remaining_seconds": t.get("remaining_seconds", 0),
                            "ends_at": t["ends_at"],
                        }
                        for t in items
                    ],
                },
            )

        if name == "cancel_timer":
            target_id = normalized.get("id")
            if not target_id and normalized.get("match"):
                items = action_engine.timers.list_timers(status="running")
                m = next(
                    (
                        t
                        for t in items
                        if normalized["match"].lower() in (t.get("label") or "").lower()
                    ),
                    None,
                )
                if m:
                    target_id = m["id"]
            if not target_id:
                return ToolResult(
                    ok=False, name=name, error="No matching running timer."
                )
            res = action_engine.timers.cancel_timer(target_id)
            return ToolResult(
                ok=bool(res.get("cancelled")),
                name=name,
                output={"id": target_id, "cancelled": bool(res.get("cancelled"))},
                error="" if res.get("cancelled") else (res.get("message") or "Timer not running."),
            )

        if name == "list_pending_reminders":
            items = action_engine.reminders.list_reminders(status="pending")[:20]
            return ToolResult(
                ok=True,
                name=name,
                output={
                    "count": len(items),
                    "items": [
                        {
                            "id": r["id"],
                            "text": r["text"],
                            "due_at": r["due_at"],
                        }
                        for r in items
                    ],
                },
            )

        if name == "cancel_reminder":
            target_id = normalized.get("id")
            if not target_id and normalized.get("match"):
                items = action_engine.reminders.list_reminders(status="pending")
                m = next(
                    (
                        r
                        for r in items
                        if normalized["match"].lower() in (r.get("text") or "").lower()
                    ),
                    None,
                )
                if m:
                    target_id = m["id"]
            if not target_id:
                return ToolResult(
                    ok=False, name=name, error="No matching pending reminder."
                )
            res = action_engine.reminders.cancel_reminder(target_id)
            return ToolResult(
                ok=bool(res.get("cancelled")),
                name=name,
                output={"id": target_id, "cancelled": bool(res.get("cancelled"))},
                error="" if res.get("cancelled") else (res.get("message") or "Reminder not pending."),
            )

        if name == "read_pinned_file":
            # Only callable on local routes (already checked above; this
            # is a final paranoid sanity check).
            if route != "local":
                return ToolResult(
                    ok=False,
                    name=name,
                    error="read_pinned_file is local-only.",
                    risk="medium",
                )
            if pinned_provider is None:
                return ToolResult(
                    ok=False,
                    name=name,
                    error="No pinned-file provider configured.",
                )
            try:
                pinned_paths = list(pinned_provider() or [])
            except Exception as exc:  # pragma: no cover — defensive
                return ToolResult(
                    ok=False, name=name, error=f"pinned_provider failed: {exc}"
                )
            target = normalized["path"]
            if target not in pinned_paths:
                # Allow basename match too — the model may not know full path.
                import os as _os

                base = _os.path.basename(target)
                m = next(
                    (p for p in pinned_paths if _os.path.basename(p) == base),
                    None,
                )
                if m is None:
                    return ToolResult(
                        ok=False,
                        name=name,
                        error=(
                            f"'{target}' is not pinned. Pin the file "
                            "first or pick from the pinned list."
                        ),
                    )
                target = m
            try:
                with open(target, encoding="utf-8", errors="replace") as fh:
                    content = fh.read(normalized["max_chars"] + 1)
            except Exception as exc:
                return ToolResult(
                    ok=False, name=name, error=f"read failed: {exc}"
                )
            truncated = len(content) > normalized["max_chars"]
            return ToolResult(
                ok=True,
                name=name,
                output={
                    "path": target,
                    "content": content[: normalized["max_chars"]],
                    "truncated": truncated,
                    "bytes_returned": min(len(content), normalized["max_chars"]),
                },
            )

        if name == "get_weather":
            data = action_engine.weather.get_weather(
                location=normalized["location"], context={}
            )
            if not data.get("configured"):
                return ToolResult(
                    ok=False,
                    name=name,
                    error="Weather is not configured on this device.",
                    output={"configured": False},
                )
            return ToolResult(
                ok=True,
                name=name,
                output=data,
            )

        if name == "open_app":
            res = action_engine._exec_app_open(
                {"parsed": {"app": normalized["app"]}, "kind": "app_open"}
            )
            return ToolResult(
                ok=bool(res.get("ok")),
                name=name,
                output={
                    "app": normalized["app"],
                    "binary": (res.get("metadata") or {}).get("binary", ""),
                },
                error="" if res.get("ok") else res.get("message", ""),
            )

        if name == "open_url":
            # Re-check safety at execution time (defense in depth).
            if not action_engine.browser.is_safe_url(normalized["url"]):
                return ToolResult(
                    ok=False,
                    name=name,
                    error="URL failed safe-URL policy.",
                    risk="medium",
                )
            res = action_engine.browser.open_url(normalized["url"])
            return ToolResult(
                ok=bool(res.get("ok")),
                name=name,
                output={"url": normalized["url"]},
                error="" if res.get("ok") else res.get("message", ""),
            )

        if name == "search_web":
            res = action_engine.browser.search_web(normalized["query"])
            return ToolResult(
                ok=bool(res.get("ok")),
                name=name,
                output={"query": normalized["query"]},
                error="" if res.get("ok") else res.get("message", ""),
            )

        if name == "play_media":
            res = action_engine.browser.play_media(normalized["query"], platform="youtube", launch_browser=False)
            if res.get("ok") and res.get("url"):
                action_engine.media.open_playlist("youtube", res["url"])
            return ToolResult(
                ok=bool(res.get("ok")),
                name=name,
                output={"query": normalized["query"], "url": res.get("url", ""),
                        "played": bool(res.get("played"))},
                error="" if res.get("ok") else res.get("message", ""),
            )

        if name == "remember_fact":
            from assistant.aria_db import add_memory
            add_memory(normalized["content"])
            return ToolResult(ok=True, name=name, output={"content": normalized["content"]})

        if name == "recall_fact":
            from assistant.aria_db import search_memory
            hits = search_memory(normalized["query"], limit=5)
            return ToolResult(
                ok=True, name=name,
                output={"count": len(hits), "facts": [h["content"] for h in hits]},
            )

        if name == "create_note":
            from assistant.aria_db import add_note
            note = add_note(normalized["title"], normalized["body"])
            return ToolResult(ok=True, name=name,
                              output={"id": note["id"], "title": note["title"]})

        if name == "list_notes":
            from assistant.aria_db import list_notes as _list_notes
            notes = _list_notes(limit=20)
            return ToolResult(
                ok=True, name=name,
                output={"count": len(notes),
                        "items": [{"id": n["id"], "title": n["title"]} for n in notes]},
            )

        if name == "read_file":
            import os as _os
            path = _os.path.realpath(_os.path.expanduser(normalized["path"]))
            try:
                from anion_capability import get_capabilities
                dec = get_capabilities().path_allowed(path, "read")
                if not dec.allowed:
                    return ToolResult(ok=False, name=name,
                                      error=f"Access denied: {dec.reason}", risk="medium")
            except Exception:
                pass  # capability matrix unavailable — fall through to read
            if not _os.path.isfile(path):
                return ToolResult(ok=False, name=name, error=f"Not a file: {path}")
            try:
                with open(path, encoding="utf-8", errors="replace") as fh:
                    content = fh.read(normalized["max_chars"] + 1)
            except Exception as exc:
                return ToolResult(ok=False, name=name, error=f"read failed: {exc}")
            truncated = len(content) > normalized["max_chars"]
            return ToolResult(
                ok=True, name=name,
                output={"path": path, "content": content[: normalized["max_chars"]],
                        "truncated": truncated},
            )

        if name == "open_service":
            url = _service_url(normalized["service"], normalized.get("query", ""))
            res = action_engine.browser.open_url(url)
            return ToolResult(
                ok=bool(res.get("ok")),
                name=name,
                output={"service": normalized["service"], "url": url},
                error="" if res.get("ok") else res.get("message", ""),
            )

        if name == "request_clarification":
            return ToolResult(
                ok=True,
                name=name,
                output={"question": normalized["question"]},
                # Halts the loop — this isn't an error, it's a planned
                # interruption so the user can answer.
                approval_required=False,
                risk="low",
            )

    except Exception as exc:
        logger.exception("aria_tools dispatch failed for %s: %s", name, exc)
        return ToolResult(
            ok=False,
            name=name,
            error=f"internal error: {exc.__class__.__name__}",
        )

    # Should be unreachable thanks to the allowlist check above.
    return ToolResult(ok=False, name=name, error="dispatcher fell through")
