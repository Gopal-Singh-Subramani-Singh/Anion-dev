#!/usr/bin/env python3
"""
assistant/aria_actions.py — Phase ARIA-ACTION: Action engine

Top-level dispatcher that classifies a user utterance into a low/medium/high
risk action and either executes it directly (low) or returns an approval
plan (medium/high).

Public API
----------
AriaActionEngine.handle(user_input, context) -> dict
AriaActionEngine.classify_action(user_input, context) -> dict
AriaActionEngine.execute_low_risk(action) -> dict
AriaActionEngine.build_plan_for_risky(action) -> dict

Action result schema:
    {
        "handled": bool,
        "action_type": "reminder|timer|todo|weather|browser|app|screen|system|chat",
        "risk": "low|medium|high",
        "requires_approval": bool,
        "message": str,
        "metadata": {...},
    }
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import urllib.parse
from collections.abc import Callable
from typing import Any

from assistant.aria_db import (
    add_memory,
    add_note,
    list_notes,
    log_action,
    search_memory,
)
from assistant.browser_actions import BrowserActionEngine
from assistant.reminders import ReminderEngine
from assistant.reminders import parse_natural as parse_reminder
from assistant.timers import TimerEngine
from assistant.timers import parse_natural as parse_timer
from assistant.todos import TodoEngine
from assistant.todos import parse_natural as parse_todo
from assistant.weather import WeatherEngine

# ── ai_policy migration ──
# When the regex cascade in ``classify_action`` doesn't match, ask
# ai_policy.decide() to pick the action kind. The picked action is
# returned with ``risk="medium"`` and ``requires_approval=True`` —
# the model can hint at the intent but the user still confirms,
# since we have no extracted slot values to act on.
# Set ARIA_ACTIONS_LLM_FALLBACK=0 to disable the AI tier.

try:
    from ai_policy import decide as _ai_policy_decide  # noqa: F401
except Exception:  # pragma: no cover — defensive
    _ai_policy_decide = None  # type: ignore

try:
    LLM_FALLBACK_ENABLED = int(
        os.environ.get("ARIA_ACTIONS_LLM_FALLBACK", "1")
    ) != 0
except Exception:
    LLM_FALLBACK_ENABLED = True


# Action kinds the LLM is allowed to pick. Keep aligned with the
# regex cascade in ``classify_action``. Order doesn't affect behaviour
# but is documented here as the option list sent to the model.
_LLM_FALLBACK_KINDS: list[str] = [
    "reminder",
    "timer",
    "todo",
    "weather",
    "browser_search",
    "browser_open",
    "app_open",
    "summarize",
    "read_aloud",
    "rewrite",
    "screen_query",
    "dispatch_skills",
    "system_status",
    "general_nl",  # not actionable — punt to chat
]

# Map each kind to (action_type, risk, requires_approval) for the
# AI-fallback-built action. Risks are conservative: medium + approval
# because slots weren't parsed from the input.
_LLM_FALLBACK_META: dict[str, dict[str, Any]] = {
    "reminder":       {"action_type": "reminder", "risk": "medium", "requires_approval": True},
    "timer":          {"action_type": "timer",    "risk": "medium", "requires_approval": True},
    "todo":           {"action_type": "todo",     "risk": "medium", "requires_approval": True},
    "weather":        {"action_type": "weather",  "risk": "low",    "requires_approval": False},
    "browser_search": {"action_type": "browser",  "risk": "medium", "requires_approval": True},
    "browser_open":   {"action_type": "browser",  "risk": "medium", "requires_approval": True},
    "app_open":       {"action_type": "app",      "risk": "medium", "requires_approval": True},
    "summarize":      {"action_type": "screen",   "risk": "low",    "requires_approval": False},
    "read_aloud":     {"action_type": "screen",   "risk": "low",    "requires_approval": False},
    "rewrite":        {"action_type": "screen",   "risk": "medium", "requires_approval": True},
    "screen_query":   {"action_type": "screen",   "risk": "low",    "requires_approval": False},
    "dispatch_skills":{"action_type": "skill",    "risk": "low",    "requires_approval": False},
    "system_status":  {"action_type": "system",   "risk": "low",    "requires_approval": False},
    "general_nl":     {"action_type": "chat",     "risk": "low",    "requires_approval": False},
}

# Hints used in the LLM prompt — short, one line each.
_LLM_FALLBACK_HINTS: dict[str, str] = {
    "reminder":       "user wants to be reminded about something at a future time",
    "timer":          "user wants a countdown timer (focus, cooking, etc.)",
    "todo":           "user wants to add or check off a task in their todo list",
    "weather":        "user is asking about the weather, temperature, or forecast",
    "browser_search": "user wants to search the web for something",
    "browser_open":   "user wants to navigate to a URL or website",
    "app_open":       "user wants to launch a desktop application",
    "summarize":      "user wants the on-screen content summarized",
    "read_aloud":     "user wants the on-screen content read out loud",
    "rewrite":        "user wants on-screen text rewritten or rephrased",
    "screen_query":   "user wants ARIA to look at the screen and answer a question about it",
    "dispatch_skills":"user wants two or more skills/jobs to run in parallel",
    "system_status":  "user is asking for system awareness, status, health, or active context",
    "general_nl":     "an open-ended chat / conversational message — not an action",
}


# ── Intent regexes (cheap fast classifier) ─────────────────────────────


_REMINDER_RE = re.compile(r"\bremind\s+me\b|\bremind\b", re.I)
_TIMER_RE = re.compile(r"\b(timer|focus\s+timer|set\s+a\s+\d+\s*(?:second|minute|min|hour))\b", re.I)
_TODO_RE = re.compile(r"\btodo[s]?\b|^\s*(?:add|mark|finish|complete)\s+", re.I)
_WEATHER_RE = re.compile(r"\bweather\b|\brain(ing)?\b|\btemperature\b|\bforecast\b", re.I)
_BROWSER_OPEN_RE = re.compile(
    r"^\s*(?:open|launch|navigate\s+to|go\s+to)\s+(?P<target>[^\s].+)$",
    re.I,
)
_BROWSER_SEARCH_RE = re.compile(
    r"^\s*(?:search|look\s+(?:up|for)|find|show\s+me|pull\s+up)"
    r"(?:\s+(?P<engine>browser|web|google|duckduckgo|ddg|bing))?\s+(?:for\s+)?(?P<q>.+)$",
    re.I,
)
# Engine-led phrasings: "google X", "google search X", "bing how to ...".
_ENGINE_SEARCH_RE = re.compile(
    r"^\s*(?P<engine>google|duckduckgo|ddg|bing)\b\s*"
    r"(?:search\s+)?(?:for\s+)?(?P<q>.+)$",
    re.I,
)


def _normalize_engine(raw: str | None) -> str:
    """Map a raw engine token to a key BrowserActionEngine.search_web accepts."""
    e = (raw or "").strip().lower()
    if e == "google":
        return "google"
    if e == "bing":
        return "bing"
    # browser/web/ddg/unknown all fall back to the privacy-default engine.
    return "duckduckgo"


# Leading filler words to drop from a captured search query, e.g.
# "search the web for X" / "find me X" -> "X".
_SEARCH_FILLER_RE = re.compile(
    r"^(?:search|for|me|up|on|please|the\s+web|the\s+internet|online)\b\s*",
    re.I,
)


def _strip_search_filler(q: str) -> str:
    q = (q or "").strip()
    prev = None
    while prev != q:
        prev = q
        q = _SEARCH_FILLER_RE.sub("", q, count=1).strip()
    return q
_SUMMARIZE_RE = re.compile(r"\bsummarize\b|\btl;dr\b|\btldr\b", re.I)
_READ_ALOUD_RE = re.compile(r"\bread\s+(?:this|aloud|to me)\b|\bspeak\b", re.I)
_REWRITE_RE = re.compile(r"\b(?:rewrite|rephrase|reword)\b", re.I)
_DELETE_RE = re.compile(r"\b(delete|remove|wipe|trash|drop)\b", re.I)

_POMODORO_RE = re.compile(r"^\s*(?P<action>start|pause|resume|skip|stop|reset)\s+(?:a\s+)?(?:pomodoro|focus session)\b", re.I)
_MEDIA_CTRL_RE = re.compile(r"^\s*(?P<action>pause|resume|play|stop|skip|next|previous)\s+(?:music|song|track)\b", re.I)
_PLAYLIST_RE = re.compile(r"^\s*(?:play)\s+(?:my\s+)?(?P<playlist>.+?)\s+(?:playlist)\b", re.I)

# Memory, notes, skills, email — wired from the ARIA.md capability set.
_REMEMBER_RE = re.compile(
    r"^\s*(?:remember|note\s+that|keep\s+in\s+mind|don'?t\s+forget)\s+(?:that\s+)?(?P<c>.+)$",
    re.I,
)
_RECALL_RE = re.compile(
    r"^\s*(?:what\s+do\s+you\s+(?:know|remember)\s+about|"
    r"what\s+did\s+i\s+(?:say|tell\s+you)\s+about|recall|"
    r"do\s+you\s+(?:know|remember))\s+(?P<q>.+?)\??\s*$",
    re.I,
)
_NOTE_CREATE_RE = re.compile(
    r"^\s*(?:(?:create|make|take|add|write|jot(?:\s+down)?)\s+(?:a\s+|down\s+a\s+)?note\b|note\s+down\b)"
    r"(?:\s+(?:titled|called|about|on|:|saying|that\s+says)?\s*(?P<title>.+))?\s*$",
    re.I,
)
_NOTE_LIST_RE = re.compile(
    r"^\s*(?:list|show|read|what\s+are)\s+(?:me\s+)?(?:my\s+|all\s+(?:my\s+)?)?notes\b.*$",
    re.I,
)
_SKILL_LIST_RE = re.compile(r"^\s*(?:list|show|what)\b.*\bskills?\b.*$", re.I)
_SKILL_RE = re.compile(
    r"^\s*(?:run|use|execute|start)\s+(?:the\s+)?skill\s+(?P<name2>[\w -]+?)\s*$"
    r"|^\s*(?:run|use|execute|start)\s+(?:the\s+)?(?P<name>[\w -]+?)\s+skill\b.*$",
    re.I,
)
_EMAIL_RE = re.compile(
    r"^\s*(?:(?:send|write|compose|draft|shoot)\s+(?:an?\s+)?(?:e-?mail|message)|e-?mail)\s+"
    r"(?:to\s+)?(?P<to>[^\s,]+)"
    r"(?:\s+(?:about|regarding|re:?|subject:?)\s+(?P<subject>.+?))?"
    r"(?:\s+(?:saying|body:?|that\s+says)\s+(?P<body>.+))?\s*$",
    re.I,
)

# System Status: asking for system awareness, active window, cpu, memory, etc.
_SYSTEM_STATUS_RE = re.compile(
    r"^\s*(?:what(?:'s|\s+is)\s+(?:my\s+)?(?:system\s+(?:status|health|awareness)|cpu\s+usage|memory\s+usage)|"
    r"how\s+is\s+my\s+system\s+doing|give\s+me\s+system\s+awareness|system\s+status)\s*\??\s*$",
    re.I,
)

# Screen-query: ask the on-device vision model what's on the user's screen.
# This is the user-facing entry point to anion_vision.ask_vision_api(); the
# bridge already calls that internally for situational awareness, but until
# now there was no natural-language voice surface for it.
#
# Match phrasings:
#   "what's on my screen?"
#   "what is on the screen"
#   "describe my screen"
#   "look at my screen and tell me ..."
#   "look at the screen"
#   "what am I looking at"
#   "read my screen" → falls into _READ_ALOUD_RE first (intentional; that's TTS)
_SCREEN_QUERY_RE = re.compile(
    r"^\s*(?:"
    r"(?:what(?:'s|\s+is)\s+(?:on|happening\s+on)\s+(?:my|the)\s+screen)"
    r"|(?:describe\s+(?:my|the)\s+screen)"
    r"|(?:look\s+at\s+(?:my|the)\s+screen(?:\s+and\s+(?P<follow>.+))?)"
    r"|(?:what\s+am\s+i\s+(?:looking\s+at|seeing))"
    r"|(?:can\s+you\s+(?:see|tell\s+me\s+what(?:'s|\s+is)\s+on)\s+(?:my|the)\s+screen)"
    r")\s*\??\s*$",
    re.I,
)

# Multi-agent dispatch: run multiple skills concurrently. The voice
# composer phrasing is loose: ``research X and draft an email about Y in
# parallel`` / ``do A and B at the same time``. We match an explicit
# parallelism intent + an "A and B" structure.
_DISPATCH_RE = re.compile(
    r"^\s*(?:"
    r"(?:run|do|kick\s+off|start|dispatch)\s+(?:these|the\s+following|both)?"
    r"|in\s+parallel\s*[:,]?"
    r"|at\s+(?:the\s+)?same\s+time\s*[:,]?"
    r"|simultaneously\s*[:,]?"
    r")"
    r"(?P<rest>.+?)\s*$",
    re.I,
)
# Inside the rest, we expect "X and Y [and Z]" or "X; Y; Z".
_DISPATCH_SPLIT_RE = re.compile(r"\s+(?:,|;|and)\s+", re.I)
# Deterministic file read: handled without the LLM (fast + private — file
# contents never leave the machine), runs before the agentic loop.
_READ_FILE_RE = re.compile(
    r"^\s*(?:read|cat|print|display|show(?:\s+me)?)\s+(?:the\s+)?"
    r"(?:file\s+|contents?\s+of\s+)?(?P<path>[~/]\S+)",
    re.I,
)

_SKILL_DIRS = [
    os.path.expanduser("~/.anion/skills"),
    os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "aria", "skills"),
    os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), ".agent", "skills"),
]


def _list_skill_names() -> list[str]:
    names: list[str] = []
    for d in _SKILL_DIRS:
        try:
            for entry in sorted(os.listdir(d)):
                if os.path.isfile(os.path.join(d, entry, "SKILL.md")) and entry not in names:
                    names.append(entry)
        except Exception:
            continue
    return names


def _load_skill(name: str) -> str | None:
    key = (name or "").strip().lower().replace(" ", "-")
    for d in _SKILL_DIRS:
        try:
            for entry in os.listdir(d):
                if entry.lower() == key or entry.lower() == name.strip().lower():
                    path = os.path.join(d, entry, "SKILL.md")
                    if os.path.isfile(path):
                        with open(path, encoding="utf-8", errors="replace") as fh:
                            return fh.read()
        except Exception:
            continue
    return None


# ── Play / media intents ──────────────────────────────────────────────
# These match BEFORE the generic "open <site>" rule so that
# "open youtube and play billie jean" routes to the auto-play scrape
# in BrowserActionEngine.play_media() instead of falling through to
# a plain web search. Order inside this block is intentional:
#
#   1. "open <platform> and play X"   (compound phrasing)
#   2. "play X on <platform>"         (X may end with "on youtube")
#   3. "watch X on <platform>"
#   4. "listen to X (on <platform>)?"
#   5. "play X"                       (default platform = youtube)
#
# Group ``q`` always captures the search query; group ``platform`` is
# optional and defaults to youtube downstream. Trailing punctuation
# is stripped by the handler.

_PLAY_OPEN_AND_PLAY_RE = re.compile(
    r"^\s*(?:open\s+|launch\s+|go\s+to\s+)?"
    r"(?P<platform>youtube|yt|spotify)\s+"
    r"(?:and\s+)?(?:play|put\s+on|start)\s+"
    r"(?P<q>.+?)\s*$",
    re.I,
)
_PLAY_X_ON_PLATFORM_RE = re.compile(
    r"^\s*(?:play|put\s+on|start)\s+"
    r"(?P<q>.+?)\s+on\s+(?P<platform>youtube|yt|spotify)\s*$",
    re.I,
)
_PLAY_WATCH_RE = re.compile(
    r"^\s*watch\s+(?P<q>.+?)"
    r"(?:\s+on\s+(?P<platform>youtube|yt))?\s*$",
    re.I,
)
_PLAY_LISTEN_RE = re.compile(
    r"^\s*listen\s+to\s+(?P<q>.+?)"
    r"(?:\s+on\s+(?P<platform>youtube|yt|spotify))?\s*$",
    re.I,
)
_PLAY_BARE_RE = re.compile(
    r"^\s*play\s+(?P<q>.+?)\s*$",
    re.I,
)


def _normalize_platform(raw: str | None) -> str:
    """Map raw platform tokens (yt → youtube) to canonical names."""
    p = (raw or "").strip().lower()
    if p in ("yt", "youtube", "youtube music", ""):
        return "youtube"
    if p == "spotify":
        return "spotify"
    return p


def _classify_play_intent(text: str) -> dict[str, str] | None:
    """Try every play regex in priority order and return the first hit.

    Returns ``{"query": ..., "platform": ...}`` or ``None`` if nothing
    matched. Pure parser — no side effects.
    """
    for pattern in (
        _PLAY_OPEN_AND_PLAY_RE,
        _PLAY_X_ON_PLATFORM_RE,
        _PLAY_WATCH_RE,
        _PLAY_LISTEN_RE,
        _PLAY_BARE_RE,
    ):
        m = pattern.match(text)
        if not m:
            continue
        q = (m.group("q") or "").strip(" \t\n\r.,!?:;")
        if not q:
            continue
        platform = _normalize_platform(m.groupdict().get("platform"))
        # Reject queries that are obviously not a media title — e.g. the
        # user said "play" with no real subject, or the "query" is just
        # a control word like "music" or "video".
        if q.lower() in {"music", "video", "videos", "song", "songs", "something", "anything"}:
            return None
        return {"query": q, "platform": platform}
    return None


# Apps known to the desktop layer
_KNOWN_APPS: dict[str, list[str]] = {
    "vs code": ["code", "code-insiders", "codium"],
    "vscode": ["code", "code-insiders", "codium"],
    "code": ["code", "code-insiders", "codium"],
    "terminal": ["gnome-terminal", "konsole", "xterm", "alacritty", "kitty"],
    "browser": ["xdg-open"],
    "file manager": ["nautilus", "dolphin", "thunar", "pcmanfm"],
    "files": ["nautilus", "dolphin", "thunar", "pcmanfm"],
    "model hub": [],   # Routed through Anion shell intent, not a real binary
    "anion brain": [],
}


class AriaActionEngine:
    """High-level action dispatcher with risk tiers."""

    def __init__(
        self,
        reminders: ReminderEngine | None = None,
        timers: TimerEngine | None = None,
        todos: TodoEngine | None = None,
        weather: WeatherEngine | None = None,
        browser: BrowserActionEngine | None = None,
        desktop_opener: Callable[[list[str]], int] | None = None,
        pomodoro = None,
        media = None,
    ):
        self.reminders = reminders or ReminderEngine()
        self.timers = timers or TimerEngine()
        self.todos = todos or TodoEngine()
        self.weather = weather or WeatherEngine()
        self.browser = browser or BrowserActionEngine()
        self._desktop_opener = desktop_opener or self._default_app_open
        self.pomodoro = pomodoro
        self.media = media

    # ── Public ──

    def handle(self, user_input: str, context: dict[str, Any] | None = None) -> dict[str, Any]:
        """Classify and execute (or escalate) in one call."""
        context = context or {}
        action = self.classify_action(user_input, context)
        if action["risk"] == "low" and not action.get("requires_approval"):
            result = self.execute_low_risk(action)
        elif action["risk"] in {"medium", "high"} or action.get("requires_approval"):
            result = self.build_plan_for_risky(action)
        else:
            result = self._unhandled(user_input)
        # Always log to action_history for visibility/Brain
        try:
            log_action(
                action_type=result.get("action_type", "chat"),
                risk=result.get("risk", "low"),
                ok=bool(result.get("ok", result.get("handled", True))),
                message=str(result.get("message", ""))[:500],
                metadata={"action": action, "context_keys": list(context.keys())},
            )
        except Exception:
            pass
        return result

    def _mk(self, text: str, context: dict[str, Any], kind: str,
            action_type: str, parsed: dict[str, Any]) -> dict[str, Any]:
        """Build a low-risk classified action dict."""
        return {
            "kind": kind,
            "action_type": action_type,
            "risk": "low",
            "requires_approval": False,
            "input": text,
            "context": context,
            "parsed": parsed,
        }

    def classify_action(self, user_input: str, context: dict[str, Any]) -> dict[str, Any]:
        """Return a classified action dict (no side effects)."""
        text = (user_input or "").strip()
        if not text:
            return self._unclassified()

        if _DELETE_RE.search(text):
            return {
                "kind": "delete",
                "action_type": "system",
                "risk": "high",
                "requires_approval": True,
                "input": text,
                "context": context,
            }

        if _SYSTEM_STATUS_RE.search(text):
            return {
                "kind": "system_status",
                "action_type": "system",
                "risk": "low",
                "requires_approval": False,
                "input": text,
                "context": context,
            }

        # ── Memory / notes / skills / email (ARIA.md capability set) ──
        # Checked before reminder/timer/todo so "add a note …" isn't swallowed
        # by the todo "add …" rule.
        m = _REMEMBER_RE.match(text)
        if m:
            return self._mk(text, context, "remember", "memory",
                            {"content": m.group("c").strip()})
        m = _RECALL_RE.match(text)
        if m:
            return self._mk(text, context, "recall", "memory",
                            {"query": m.group("q").strip()})
        if _NOTE_LIST_RE.match(text):
            return self._mk(text, context, "note_list", "notes", {})
        m = _NOTE_CREATE_RE.match(text)
        if m:
            body = (m.group("title") or "").strip()
            return self._mk(text, context, "note_create", "notes",
                            {"title": (body[:60] or "Note"), "body": body})
        if _SKILL_LIST_RE.match(text):
            return self._mk(text, context, "skill_list", "skill", {})
        m = _SKILL_RE.match(text)
        if m:
            return self._mk(text, context, "run_skill", "skill",
                            {"name": (m.group("name") or m.group("name2") or "").strip(),
                             "brief": text})
        m = _EMAIL_RE.match(text)
        if m:
            return self._mk(text, context, "email_draft", "browser", {
                "to": m.group("to").strip(),
                "subject": (m.group("subject") or "").strip(),
                "body": (m.group("body") or "").strip(),
            })
        m = _READ_FILE_RE.match(text)
        if m:
            return self._mk(text, context, "read_file_local", "file",
                            {"path": m.group("path").strip()})

        if _REMINDER_RE.search(text):
            body, when = parse_reminder(text)
            return {
                "kind": "reminder",
                "action_type": "reminder",
                "risk": "low" if when else "medium",
                "requires_approval": when is None,
                "input": text,
                "context": context,
                "parsed": {"text": body, "when": when},
            }

        if _TIMER_RE.search(text):
            label, dur = parse_timer(text)
            return {
                "kind": "timer",
                "action_type": "timer",
                "risk": "low" if dur else "medium",
                "requires_approval": dur is None,
                "input": text,
                "context": context,
                "parsed": {"label": label, "duration_seconds": dur},
            }

        todo_intent = parse_todo(text)
        if todo_intent["action"] in {"add", "list", "complete"}:
            return {
                "kind": "todo",
                "action_type": "todo",
                "risk": "low",
                "requires_approval": False,
                "input": text,
                "context": context,
                "parsed": todo_intent,
            }

        if _WEATHER_RE.search(text):
            return {
                "kind": "weather",
                "action_type": "weather",
                "risk": "low",
                "requires_approval": False,
                "input": text,
                "context": context,
            }

        # Play / media — must run before the generic "open <site>" rule
        # so "open youtube and play billie jean" auto-plays instead of
        # opening a search results page.
        m = _POMODORO_RE.match(text)
        if m:
            return {
                "kind": "pomodoro",
                "action_type": "timer",
                "risk": "low",
                "requires_approval": False,
                "input": text,
                "context": context,
                "parsed": {"action": m.group("action").lower()}
            }

        m = _MEDIA_CTRL_RE.match(text)
        if m:
            return {
                "kind": "media_ctrl",
                "action_type": "media",
                "risk": "low",
                "requires_approval": False,
                "input": text,
                "context": context,
                "parsed": {"action": m.group("action").lower()}
            }

        m = _PLAYLIST_RE.match(text)
        if m:
            return {
                "kind": "media_playlist",
                "action_type": "media",
                "risk": "low",
                "requires_approval": False,
                "input": text,
                "context": context,
                "parsed": {"playlist": m.group("playlist").lower()}
            }

        play_intent = _classify_play_intent(text)
        if play_intent is not None:
            return {
                "kind": "play_media",
                "action_type": "media",
                "risk": "low",
                "requires_approval": False,
                "input": text,
                "context": context,
                "parsed": play_intent,
            }

        m_browser = _BROWSER_SEARCH_RE.match(text)
        m_engine = _ENGINE_SEARCH_RE.match(text)

        if m_browser or m_engine:
            m = m_engine or m_browser
            engine_str = m.groupdict().get("engine")

            # If no explicit engine is provided, and the verb isn't explicitly "search",
            # it might be an ambiguous local request (e.g. "find my file", "show me the code").
            # Let it fall through to the smart agent.
            is_explicit_search = text.lower().lstrip().startswith("search")
            if m_engine or engine_str or is_explicit_search:
                return {
                    "kind": "browser_search",
                    "action_type": "browser",
                    "risk": "low",
                    "requires_approval": False,
                    "input": text,
                    "context": context,
                    "parsed": {
                        "query": _strip_search_filler(m.group("q")),
                        "engine": _normalize_engine(engine_str),
                    },
                }

        m = _BROWSER_OPEN_RE.match(text)
        if m:
            target = m.group("target").strip()
            tl = target.lower()
            # Match a known app
            app = next(
                (k for k in sorted(_KNOWN_APPS, key=len, reverse=True)
                 if tl == k or tl.startswith(k + " ")),
                None,
            )
            if app:
                return {
                    "kind": "app_open",
                    "action_type": "app",
                    "risk": "low",
                    "requires_approval": False,
                    "input": text,
                    "context": context,
                    "parsed": {"app": app},
                }

            # If not a known app, only treat as browser open if it's a known site,
            # looks like a URL, or used explicit navigation words.
            # Otherwise, let the smart agent handle it (so 'open notes' can create a note).
            from assistant.browser_actions import _KNOWN_SITES
            is_url = "." in target and " " not in target
            is_known_site = tl in _KNOWN_SITES
            is_explicit_nav = text.lower().startswith("navigate to") or text.lower().startswith("go to")

            if is_url or is_known_site or is_explicit_nav:
                return {
                    "kind": "browser_open",
                    "action_type": "browser",
                    "risk": "low",
                    "requires_approval": False,
                    "input": text,
                    "context": context,
                    "parsed": {"target": target},
                }

        # Screen query / vision: user wants ARIA to look at the screen and
        # answer a question. Must run *before* _SUMMARIZE_RE so that
        # "describe my screen" routes here instead of being treated as a
        # text summary action.
        m = _SCREEN_QUERY_RE.match(text)
        if m:
            follow = (m.groupdict().get("follow") or "").strip(" ?.!").strip()
            return self._mk(text, context, "screen_query", "screen", {
                "question": follow or text.strip().strip("?."),
            })

        # Multi-agent dispatch: user wants several skills to run in parallel.
        # Match before single-skill regex so explicit "in parallel: A and B"
        # phrasings win.
        m = _DISPATCH_RE.match(text)
        if m:
            rest = (m.group("rest") or "").strip(" .?!,;:")
            parts = [
                p.strip(" .?!,;:") for p in _DISPATCH_SPLIT_RE.split(rest) if p.strip()
            ]
            if len(parts) >= 2:
                return self._mk(text, context, "dispatch_skills", "skill", {
                    "tasks": parts,
                })

        if _SUMMARIZE_RE.search(text):
            return {
                "kind": "summarize",
                "action_type": "screen",
                "risk": "low",
                "requires_approval": False,
                "input": text,
                "context": context,
            }
        if _READ_ALOUD_RE.search(text):
            return {
                "kind": "read_aloud",
                "action_type": "screen",
                "risk": "low",
                "requires_approval": False,
                "input": text,
                "context": context,
            }
        if _REWRITE_RE.search(text):
            return {
                "kind": "rewrite",
                "action_type": "screen",
                "risk": "medium",
                "requires_approval": True,
                "input": text,
                "context": context,
            }

        # ── ai_policy fallback ────────────────────────────────────
        # No regex matched. Ask the model to pick a kind so natural-
        # language phrasings still route ("ping me in an hour" →
        # reminder). The user still confirms because we have no slot
        # values; ai_policy.decide() guarantees the chosen kind is in
        # our list (no hallucinated kinds leak through).
        llm = self._classify_via_policy(text, context)
        if llm is not None:
            return llm

        return self._unclassified(text=text, context=context)

    def execute_low_risk(self, action: dict[str, Any]) -> dict[str, Any]:
        kind = action.get("kind")
        if kind == "reminder":
            return self._exec_reminder(action)
        if kind == "timer":
            return self._exec_timer(action)
        if kind == "todo":
            return self._exec_todo(action)
        if kind == "weather":
            return self._exec_weather(action)
        if kind == "remember":
            return self._exec_remember(action)
        if kind == "recall":
            return self._exec_recall(action)
        if kind == "note_create":
            return self._exec_note_create(action)
        if kind == "note_list":
            return self._exec_note_list(action)
        if kind == "skill_list":
            return self._exec_skill_list(action)
        if kind == "run_skill":
            return self._exec_run_skill(action)
        if kind == "email_draft":
            return self._exec_email_draft(action)
        if kind == "pomodoro":
            return self._exec_pomodoro(action)
        if kind == "media_ctrl":
            return self._exec_media_ctrl(action)
        if kind == "media_playlist":
            return self._exec_media_playlist(action)
        if kind == "browser_search":
            q = action["parsed"]["query"]
            engine = action["parsed"].get("engine", "duckduckgo")
            res = self.browser.search_web(q, engine=engine)
            res.setdefault("metadata", {"query": q, "engine": engine})
            return res
        if kind == "play_media":
            parsed = action.get("parsed", {})
            q = parsed.get("query", "")
            platform = parsed.get("platform", "youtube")
            res = self.browser.play_media(q, platform=platform, launch_browser=False)
            if res.get("ok") and res.get("url"):
                self.media.open_playlist(platform, res["url"])
                res["message"] = f"Playing '{q}' on the Anion Web Player."
            res.setdefault("metadata", {"query": q, "platform": platform})
            return res
        if kind == "browser_open":
            t = action["parsed"]["target"]
            res = self.browser.open_site(t)
            res.setdefault("metadata", {"target": t})
            return res
        if kind == "app_open":
            return self._exec_app_open(action)
        if kind in {"summarize", "read_aloud"}:
            return self._exec_screen(action)
        if kind == "screen_query":
            return self._exec_screen_query(action)
        if kind == "dispatch_skills":
            return self._exec_dispatch_skills(action)
        if kind == "system_status":
            return self._exec_system_status(action)
        return self._unhandled(action.get("input", ""))

    def build_plan_for_risky(self, action: dict[str, Any]) -> dict[str, Any]:
        """Build an approval plan for medium/high-risk actions."""
        kind = action.get("kind", "unknown")
        risk = action.get("risk", "medium")
        if kind == "reminder":
            body = action.get("parsed", {}).get("text", "")
            return {
                "ok": False,
                "handled": True,
                "action_type": "reminder",
                "risk": "medium",
                "requires_approval": True,
                "message": (
                    "I couldn't tell when you want to be reminded. "
                    "Tell me when (e.g. 'in 5 minutes' or 'at 6 PM')."
                ),
                "metadata": {"text": body},
                "source_engine": "aria_action",
                "truth": "real",
            }
        if kind == "timer":
            return {
                "ok": False,
                "handled": True,
                "action_type": "timer",
                "risk": "medium",
                "requires_approval": True,
                "message": "How long should the timer run?",
                "source_engine": "aria_action",
                "truth": "real",
            }
        return {
            "ok": False,
            "handled": True,
            "action_type": action.get("action_type", "system"),
            "risk": risk,
            "requires_approval": True,
            "message": "That needs approval. I'll show the plan first.",
            "metadata": {"input": action.get("input", "")},
            "source_engine": "aria_action",
            "truth": "real",
        }

    # ── Sub-handlers ──

    def _exec_reminder(self, action: dict[str, Any]) -> dict[str, Any]:
        parsed = action.get("parsed", {})
        text = parsed.get("text") or "Reminder"
        when = parsed.get("when")
        if when is None:
            return self.build_plan_for_risky(action)
        rec = self.reminders.create_reminder(text=text, when=when, source="aria")
        # Friendly natural message
        delta = (when - _safe_now()).total_seconds()
        if delta < 70:
            msg = f"I'll remind you about {text} in a minute."
        elif delta < 60 * 60:
            mins = int(round(delta / 60))
            msg = f"I'll remind you about {text} in {mins} minute{'s' if mins != 1 else ''}."
        elif delta < 24 * 3600:
            hrs = delta / 3600
            msg = f"I'll remind you about {text} in {hrs:.1f} hours."
        else:
            msg = f"I'll remind you about {text} on {when.strftime('%a %b %d %I:%M %p')}."
        return {
            "ok": True,
            "handled": True,
            "action_type": "reminder",
            "risk": "low",
            "requires_approval": False,
            "message": msg,
            "metadata": {"id": rec["id"], "due_at": rec["due_at"]},
            "source_engine": "reminders",
            "truth": "real",
        }

    def _exec_timer(self, action: dict[str, Any]) -> dict[str, Any]:
        parsed = action.get("parsed", {})
        label = parsed.get("label") or "Timer"
        dur = parsed.get("duration_seconds")
        if not dur:
            return self.build_plan_for_risky(action)
        rec = self.timers.start_timer(label=label, duration_seconds=int(dur))
        if dur >= 60 and dur % 60 == 0:
            mins = dur // 60
            duration_phrase = f"{mins} minute" + ("s" if mins != 1 else "")
        else:
            duration_phrase = f"{dur} seconds"
        if label and label.lower() != "timer":
            msg = f"{label} timer started for {duration_phrase}."
        else:
            msg = f"Timer started for {duration_phrase}."
        return {
            "ok": True,
            "handled": True,
            "action_type": "timer",
            "risk": "low",
            "requires_approval": False,
            "message": msg,
            "metadata": {"id": rec["id"], "ends_at": rec["ends_at"]},
            "source_engine": "timers",
            "truth": "real",
        }

    def _exec_todo(self, action: dict[str, Any]) -> dict[str, Any]:
        intent = action.get("parsed", {})
        kind = intent.get("action")
        if kind == "add":
            todo = self.todos.add(intent.get("text", ""), context=action.get("context"))
            extra = ""
            if todo.get("linked_thread"):
                extra = " I linked it to your current thread."
            return {
                "ok": True,
                "handled": True,
                "action_type": "todo",
                "risk": "low",
                "requires_approval": False,
                "message": f"Added.{extra}",
                "metadata": {"id": todo["id"], "linked_thread": todo.get("linked_thread", "")},
                "source_engine": "todos",
                "truth": "real",
            }
        if kind == "list":
            items = self.todos.list({"status": "open"})
            if not items:
                msg = "No open todos."
            elif len(items) == 1:
                msg = f"You have one open todo: {items[0]['text']}."
            else:
                msg = f"You have {len(items)} open todos."
            return {
                "ok": True,
                "handled": True,
                "action_type": "todo",
                "risk": "low",
                "requires_approval": False,
                "message": msg,
                "metadata": {"items": items},
                "source_engine": "todos",
                "truth": "real",
            }
        if kind == "complete":
            target = intent.get("text", "").lower()
            items = self.todos.list({"status": "open"})
            match = next((t for t in items if target in t["text"].lower()), None)
            if not match:
                return {
                    "ok": False,
                    "handled": True,
                    "action_type": "todo",
                    "risk": "low",
                    "requires_approval": False,
                    "message": "I couldn't find a matching open todo.",
                    "source_engine": "todos",
                    "truth": "real",
                }
            self.todos.complete(match["id"])
            return {
                "ok": True,
                "handled": True,
                "action_type": "todo",
                "risk": "low",
                "requires_approval": False,
                "message": f"Marked done: {match['text']}.",
                "metadata": {"id": match["id"]},
                "source_engine": "todos",
                "truth": "real",
            }
        return self._unhandled(action.get("input", ""))

    def _exec_weather(self, action: dict[str, Any]) -> dict[str, Any]:
        ctx = action.get("context") or {}
        # Try to extract a location from the input ("weather in Tokyo")
        m = re.search(r"\bin\s+([A-Za-z][A-Za-z\s]{1,40})$", action.get("input", ""))
        loc = m.group(1).strip() if m else None
        try:
            data = self.weather.get_weather(location=loc, context=ctx)
        except Exception as exc:
            data = {"configured": False, "error": str(exc)}

        if not data.get("configured"):
            return {
                "ok": False,
                "handled": True,
                "action_type": "weather",
                "risk": "low",
                "requires_approval": False,
                "message": "Weather isn't configured yet. Add ~/.anion/weather.json to enable it.",
                "metadata": {"raw": data},
                "source_engine": "weather",
                "truth": "unavailable",
            }
        return {
            "ok": True,
            "handled": True,
            "action_type": "weather",
            "risk": "low",
            "requires_approval": False,
            "message": self.weather.summary_line(data),
            "metadata": data,
            "source_engine": "weather",
            "truth": data.get("truth", "real"),
        }

    # ── Memory / notes / skills / email handlers ──

    @staticmethod
    def _ok(action_type: str, message: str, metadata: dict[str, Any],
            ok: bool = True, truth: str = "real") -> dict[str, Any]:
        return {
            "ok": ok, "handled": True, "action_type": action_type, "risk": "low",
            "requires_approval": False, "message": message, "metadata": metadata,
            "source_engine": action_type, "truth": truth,
        }

    def _exec_remember(self, action: dict[str, Any]) -> dict[str, Any]:
        content = action["parsed"]["content"]
        add_memory(content)
        return self._ok("memory", "Got it — I'll remember that.", {"content": content})

    def _exec_recall(self, action: dict[str, Any]) -> dict[str, Any]:
        query = action["parsed"]["query"]
        hits = search_memory(query, limit=5)
        if hits:
            joined = "; ".join(h["content"] for h in hits[:3])
            return self._ok("memory", f"Here's what I remember: {joined}.",
                            {"results": hits})
        return self._ok("memory", f"I don't have anything stored about {query}.",
                        {"results": []}, ok=False, truth="empty")

    def _exec_note_create(self, action: dict[str, Any]) -> dict[str, Any]:
        p = action["parsed"]
        note = add_note(p.get("title", "Note"), p.get("body", ""))
        return self._ok("notes", f"Saved a note: \u201c{note['title']}\u201d.", {"note": note})

    def _exec_note_list(self, action: dict[str, Any]) -> dict[str, Any]:
        notes = list_notes(limit=10)
        if not notes:
            return self._ok("notes", "You don't have any notes yet.", {"notes": []},
                            ok=False, truth="empty")
        titles = ", ".join(n["title"] for n in notes[:5])
        return self._ok("notes", f"You have {len(notes)} note(s): {titles}.",
                        {"notes": notes})

    def _exec_skill_list(self, action: dict[str, Any]) -> dict[str, Any]:
        names = _list_skill_names()
        if not names:
            return self._ok("skill", "No skills are installed yet.", {"skills": []},
                            ok=False, truth="empty")
        return self._ok("skill", f"Available skills: {', '.join(names)}.",
                        {"skills": names})

    def _exec_run_skill(self, action: dict[str, Any]) -> dict[str, Any]:
        name = action["parsed"].get("name", "")
        text = _load_skill(name)
        if text is None:
            avail = _list_skill_names()
            hint = f" Available: {', '.join(avail)}." if avail else ""
            return self._ok("skill", f"I couldn't find a skill called \u201c{name}\u201d.{hint}",
                            {"name": name, "available": avail}, ok=False, truth="empty")
        plan = " ".join(
            ln.strip() for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")
        )[:240]
        log_action("skill", "low", True, f"loaded skill {name}", {"name": name})
        return self._ok(
            "skill",
            f"Loaded the \u201c{name}\u201d skill. Plan: {plan}",
            {"name": name, "brief": action["parsed"].get("brief", "")},
        )

    def _exec_pomodoro(self, action: dict[str, Any]) -> dict[str, Any]:
        if not self.pomodoro:
            return {"ok": False, "handled": True, "message": "Pomodoro engine is not configured."}
        act = action["parsed"]["action"]
        res = None
        if act == "start": res = self.pomodoro.start()
        elif act in ["pause", "stop"]: res = self.pomodoro.pause()
        elif act in ["resume", "play"]: res = self.pomodoro.resume()
        elif act == "reset": res = self.pomodoro.reset()
        elif act == "skip": res = self.pomodoro.skip()
        msg = f"Pomodoro {act}ed."
        return {
            "ok": True,
            "handled": True,
            "action_type": "timer",
            "risk": "low",
            "requires_approval": False,
            "message": msg,
            "metadata": res or {},
            "source_engine": "aria_action",
            "truth": "real",
        }

    def _exec_media_ctrl(self, action: dict[str, Any]) -> dict[str, Any]:
        if not self.media:
            return {"ok": False, "handled": True, "message": "Media engine is not configured."}
        act = action["parsed"]["action"]
        res = None
        if act in ["pause", "stop"]: res = self.media.pause()
        elif act in ["play", "resume"]: res = self.media.play()
        elif act == "skip" or act == "next": res = self.media.next()
        elif act == "previous": res = self.media.previous()
        msg = f"Media {act}ed."
        return {
            "ok": True,
            "handled": True,
            "action_type": "media",
            "risk": "low",
            "requires_approval": False,
            "message": msg,
            "metadata": res or {},
            "source_engine": "aria_action",
            "truth": "real",
        }

    def _exec_media_playlist(self, action: dict[str, Any]) -> dict[str, Any]:
        if not self.media:
            return {"ok": False, "handled": True, "message": "Media engine is not configured."}
        pl = action["parsed"]["playlist"]
        
        # find playlist
        found = next((p for p in self.media._config.get("playlists", []) if p["name"].lower() == pl), None)
        if found:
            res = self.media.open_playlist(found["provider"], found["url"])
            return {
                "ok": True,
                "handled": True,
                "action_type": "media",
                "risk": "low",
                "requires_approval": False,
                "message": f"Playing {pl} playlist.",
                "metadata": res or {},
                "source_engine": "aria_action",
                "truth": "real",
            }
        return {"ok": False, "handled": True, "message": f"Playlist {pl} not found."}

    def _exec_email_draft(self, action: dict[str, Any]) -> dict[str, Any]:
        p = action["parsed"]
        to, subject, body = p.get("to", ""), p.get("subject", ""), p.get("body", "")
        q = urllib.parse.quote
        url = (
            "https://mail.google.com/mail/?view=cm&fs=1"
            f"&to={q(to)}&su={q(subject)}&body={q(body)}"
        )
        self.browser.open_url(url)
        extra = f" about \u201c{subject}\u201d" if subject else ""
        return self._ok(
            "browser",
            f"I've drafted an email to {to}{extra} — review it in Gmail and hit send.",
            {"to": to, "subject": subject, "body": body, "url": url},
        )

    def _exec_app_open(self, action: dict[str, Any]) -> dict[str, Any]:
        app = action.get("parsed", {}).get("app", "").lower()
        candidates = _KNOWN_APPS.get(app, [])
        binary = next((c for c in candidates if shutil.which(c)), None)
        if not binary:
            return {
                "ok": False,
                "handled": True,
                "action_type": "app",
                "risk": "low",
                "requires_approval": False,
                "message": f"I couldn't find {app.title()} installed.",
                "source_engine": "aria_action",
                "truth": "real",
            }
        try:
            rc = self._desktop_opener([binary])
        except Exception:
            rc = 1
        return {
            "ok": rc == 0,
            "handled": True,
            "action_type": "app",
            "risk": "low",
            "requires_approval": False,
            "message": f"Opening {app.title()}." if rc == 0 else f"I couldn't open {app.title()}.",
            "metadata": {"app": app, "binary": binary},
            "source_engine": "aria_action",
            "truth": "real",
        }

    def _exec_screen(self, action: dict[str, Any]) -> dict[str, Any]:
        kind = action.get("kind", "")
        ctx = action.get("context") or {}
        if kind == "summarize":
            return self.browser.summarize_current_page(ctx)
        # read_aloud — return text the voice engine should speak
        text = (
            ctx.get("selected_text")
            or ctx.get("page_text")
            or (ctx.get("deep_context", {}) or {}).get("visible_task", "")
        )
        if not text:
            return {
                "ok": False,
                "handled": True,
                "action_type": "screen",
                "risk": "low",
                "requires_approval": False,
                "message": "There's nothing selected to read.",
                "source_engine": "aria_action",
                "truth": "empty",
            }
        return {
            "ok": True,
            "handled": True,
            "action_type": "screen",
            "risk": "low",
            "requires_approval": False,
            "message": text[:500],
            "metadata": {"speak": text},
            "source_engine": "aria_action",
            "truth": "real",
        }

    def _exec_screen_query(self, action: dict[str, Any]) -> dict[str, Any]:
        """Answer screen queries using system awareness context instead of raw vision."""
        context = action.get("context", {})
        active_app = context.get("active_window")
        active_title = context.get("active_window_title")

        if active_app and active_title:
            msg = f"You're currently looking at {active_app}"
            if active_title and active_title.lower() not in active_app.lower():
                msg += f" (specifically: {active_title})."
            else:
                msg += "."
            return self._ok("screen", msg, {"app": active_app, "title": active_title})
        elif active_app:
            return self._ok("screen", f"You're using {active_app}.", {"app": active_app})

        return self._ok(
            "screen",
            "I can't see your screen right now, and I don't have an active window context.",
            {},
            ok=False,
            truth="degraded",
        )

    def _exec_dispatch_skills(self, action: dict[str, Any]) -> dict[str, Any]:
        """Dispatch multiple skills concurrently.

        ``parsed.tasks`` is a list of natural-language sub-tasks. For each
        task we attempt to match a known skill name; unmatched tasks are
        reported as fallbacks the user can run manually. Skill loads are
        cheap (read-only plan extraction) so we run them in a thread pool
        rather than spawning daemon jobs.
        """
        from concurrent.futures import ThreadPoolExecutor

        tasks: list[str] = list((action.get("parsed") or {}).get("tasks") or [])
        if len(tasks) < 2:
            return self._ok(
                "skill",
                "Dispatch needs two or more tasks. Try \"do A and B in parallel\".",
                {"tasks": tasks},
                ok=False,
                truth="empty",
            )

        skill_names = _list_skill_names()
        normalized = [s.lower() for s in skill_names]

        def _match(brief: str) -> str | None:
            low = brief.lower()
            for n, skill in zip(normalized, skill_names):
                if n in low:
                    return skill
                token = n.replace("-", " ")
                if token in low:
                    return skill
            return None

        results: list[dict[str, Any]] = []

        def _run_one(brief: str) -> dict[str, Any]:
            matched = _match(brief)
            if matched is None:
                return {"brief": brief, "matched": None, "ok": False,
                        "message": f"No skill matched \"{brief[:60]}\"."}
            sub_action = {
                "kind": "run_skill",
                "action_type": "skill",
                "risk": "low",
                "requires_approval": False,
                "input": brief,
                "context": action.get("context") or {},
                "parsed": {"name": matched, "brief": brief},
            }
            res = self._exec_run_skill(sub_action)
            return {"brief": brief, "matched": matched, "ok": bool(res.get("ok")),
                    "message": res.get("message", ""), "metadata": res.get("metadata", {})}

        # Run concurrently — capped to 4 workers so we don't fan out wildly.
        max_workers = min(4, len(tasks))
        with ThreadPoolExecutor(max_workers=max_workers) as ex:
            for r in ex.map(_run_one, tasks):
                results.append(r)

        ok_count = sum(1 for r in results if r["ok"])
        miss = [r for r in results if not r["ok"]]
        if ok_count == 0:
            return self._ok(
                "skill",
                f"None of the {len(tasks)} dispatched tasks matched a known skill.",
                {"tasks": tasks, "results": results},
                ok=False,
                truth="empty",
            )
        msg = f"Dispatched {ok_count} of {len(tasks)} skills in parallel."
        if miss:
            unmatched = ", ".join((r["brief"] or "")[:40] for r in miss[:3])
            msg += f" ({len(miss)} unmatched: {unmatched})"
        return self._ok("skill", f"Dispatched {len(tasks_parsed)} skills in parallel.", {
            "tasks": tasks_parsed,
            "jobs": [p["job_id"] for p in tasks_parsed],
        })

    def _exec_system_status(self, action: dict[str, Any]) -> dict[str, Any]:
        """Fetch basic system status/awareness and summarize it."""
        ctx = action.get("context", {})
        parts = []
        if "active_window" in ctx:
            parts.append(f"You are currently looking at {ctx['active_window']}.")
        if "idle_seconds" in ctx:
            idle_s = int(ctx['idle_seconds'])
            if idle_s > 60:
                parts.append(f"You have been idle for {idle_s // 60} minutes.")
            else:
                parts.append(f"You have been idle for {idle_s} seconds.")
        if "session_duration" in ctx:
            parts.append(f"Your session has lasted {ctx['session_duration']}.")

        try:
            import psutil
            cpu = psutil.cpu_percent(interval=0.1)
            mem = psutil.virtual_memory().percent
            parts.append(f"CPU usage is at {cpu}%, Memory usage is at {mem}%.")
        except Exception:
            pass

        try:
            from anion_ui_qt import anion_vision  # type: ignore
            vision_answer = anion_vision.ask_vision_api("Briefly describe what is visible on the screen.")
            if vision_answer and not vision_answer.startswith("[Vision API Error]"):
                parts.append(f"Visually on your screen right now: {vision_answer}")
        except Exception:
            pass

        msg = " ".join(parts) if parts else "System awareness is active but no specific metrics are currently available."
        return self._ok("system", msg, {"context": ctx})

    # ── Helpers ──

    @staticmethod
    def _default_app_open(argv: list[str]) -> int:
        try:
            return subprocess.Popen(  # noqa: S603 — explicit list
                argv,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            ).returncode or 0
        except Exception:
            return 1

    def _classify_via_policy(
        self, text: str, context: dict[str, Any] | None
    ) -> dict[str, Any] | None:
        """LLM fallback for ``classify_action``.

        Asks ai_policy.decide() to pick an action kind from
        ``_LLM_FALLBACK_KINDS``. Returns an action dict on success;
        returns None when the AI tier is disabled, unavailable, or
        chooses ``general_nl`` (in which case the caller falls
        through to ``_unclassified``).

        Conservative defaults:
          * risk=medium, requires_approval=True for action kinds
            (we don't have parsed slot values).
          * risk=low, requires_approval=False for screen kinds.
          * source="policy:llm" / "policy:cache" / "policy:fallback".

        Never raises.
        """
        if not LLM_FALLBACK_ENABLED or _ai_policy_decide is None:
            return None

        # Build a tiny situation string from context.
        ctx = context or {}
        bits: list[str] = []
        ws = ctx.get("workspace") or ctx.get("workspace_name", "")
        if ws:
            bits.append(f"workspace={ws}")
        af = ctx.get("active_window_title") or ctx.get("active_window")
        if af:
            bits.append(f"active={str(af)[:40]}")
        ctx_line = ", ".join(bits) if bits else "(no context)"

        situation = (
            f"User said: {text.strip()[:240]!r}. Context: {ctx_line}. "
            "Pick the action kind that best matches the user's intent. "
            "Reply with general_nl if it's just chat/conversation."
        )

        cache_key = f"aria_actions:v1:{text.strip().lower()[:200]}"

        try:
            d = _ai_policy_decide(
                situation=situation,
                options=_LLM_FALLBACK_KINDS,
                fallback=lambda: ("general_nl", "no rule matched and AI unavailable"),
                hints=_LLM_FALLBACK_HINTS,
                cache_key=cache_key,
                ttl=60.0,
                timeout=2.5,
            )
        except Exception:
            return None

        chosen = d.chosen
        meta = _LLM_FALLBACK_META.get(chosen)
        if not meta:
            # Hallucination guard (ai_policy already enforces this, but
            # be defensive).
            return None

        if chosen == "general_nl":
            # Caller falls through to _unclassified() so chat handling
            # stays on the rule-only path.
            return None

        return {
            "kind": chosen,
            "action_type": meta["action_type"],
            "risk": meta["risk"],
            "requires_approval": meta["requires_approval"],
            "input": text,
            "context": context,
            "source": f"policy:{d.source}",
            "policy_reason": d.reason,
        }

    def _unclassified(self, text: str = "", context: dict[str, Any] | None = None) -> dict[str, Any]:
        return {
            "kind": "chat",
            "action_type": "chat",
            "risk": "low",
            "requires_approval": False,
            "input": text,
            "context": context or {},
        }

    def _unhandled(self, text: str) -> dict[str, Any]:
        return {
            "ok": False,
            "handled": False,
            "action_type": "chat",
            "risk": "low",
            "requires_approval": False,
            "message": "I'll handle that as a normal message.",
            "metadata": {"input": text},
            "source_engine": "aria_action",
            "truth": "empty",
        }


def _safe_now():
    import datetime as _dt
    return _dt.datetime.now()
