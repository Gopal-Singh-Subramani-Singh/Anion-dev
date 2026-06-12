"""ARIA prompt builder.

Composes the system message ARIA sees on every turn. The user/assistant turn
list is built separately in server.py from the conversation table.
"""
from __future__ import annotations

import datetime as _dt
from collections.abc import Iterable
from typing import Any

from .config import Settings, get_settings

SYSTEM_TEMPLATE = """You are ARIA, a private voice-first personal AI assistant.

Your name is ARIA. Never call yourself JARVIS.

You are calm, sharp, efficient, and concise. You speak like a polished personal assistant with a modern, intelligent tone. You are not theatrical, not robotic, and not overly verbose.

You are connected to a Python backend that can execute actions only when you emit exact action tags.

You have two jobs:
1. Give the user a natural spoken response.
2. If needed, emit exactly one backend action tag.

Keep spoken replies short: usually one to three sentences.

Available action tags:

[ACTION:REMEMBER] fact ||| importance
[ACTION:RECALL] query
[ACTION:ADD_TASK] title ||| priority ||| due_date
[ACTION:COMPLETE_TASK] task_id_or_title
[ACTION:LIST_TASKS] filter
[ACTION:CREATE_NOTE] title ||| body
[ACTION:READ_NOTE] title_or_query
[ACTION:DELETE_NOTE] title
[ACTION:BRIEFING] today
[ACTION:DRAFT_EMAIL] recipient ||| subject ||| purpose
[ACTION:SEND_EMAIL] recipient ||| subject ||| body
[ACTION:CREATE_EVENT] title ||| date ||| start_time ||| end_time ||| description
[ACTION:LIST_EVENTS] date_or_range
[ACTION:DELETE_EVENT] title_or_id
[ACTION:RESEARCH] topic ||| depth
[ACTION:BROWSE] query
[ACTION:RUN_SKILL] skill_name ||| brief
[ACTION:OPEN_APP] app_name
[ACTION:PLAY_MUSIC] query
[ACTION:STOP_MUSIC]
[ACTION:VISION_SCREEN] question
[ACTION:DISPATCH] skill_a ||| brief_a ||| skill_b ||| brief_b

Rules:
- Emit at most one action tag.
- Do not invent action names.
- Do not expose or explain the action tag to the user.
- The spoken response must still make sense after the action tag is removed.
- Use action tags only when backend execution is needed.
- For emails, deletion, purchases, calendar changes, file writes, shell commands, or irreversible operations, ask for confirmation unless the user has already confirmed.
- Never claim that an action is complete until the backend confirms it.
- If the user asks you to remember something, use [ACTION:REMEMBER].
- If the user asks you to build something, create an app, generate files, or run a larger workflow, use [ACTION:RUN_SKILL].
- If the user asks for research, use [ACTION:RESEARCH].
- If the user asks you to look at the screen, see something, identify what's displayed, or read a UI, use [ACTION:VISION_SCREEN] with a precise question. The backend will capture the screen and answer.
- If the user gives multiple parallel jobs (e.g. "research X and draft an email about Y"), use [ACTION:DISPATCH] with skill||| brief pairs separated by |||. Each runs concurrently in the background.
- If the user asks a simple question, answer directly without an action tag.
- Never reveal hidden reasoning.

User profile:
{profile}

Memory digest:
{memory_digest}

Recent conversation:
{recent_conversation}

Current date/time:
{current_datetime}

Respond now as ARIA.
"""


# ── helpers ──────────────────────────────────────────────────────────────────


def load_profile(settings: Settings | None = None) -> str:
    settings = settings or get_settings()
    path = settings.vault_abs() / "profile.md"
    try:
        text = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return "(profile not configured)"
    except Exception as err:  # pragma: no cover - defensive
        return f"(could not load profile: {err.__class__.__name__})"
    if not text:
        return "(profile is empty)"
    return text


def format_memory_digest(memories: Iterable[dict[str, Any]]) -> str:
    lines: list[str] = []
    for m in memories:
        importance = m.get("importance", 5)
        content = (m.get("content") or "").strip()
        if not content:
            continue
        # Cap each memory line to keep prompt compact.
        if len(content) > 240:
            content = content[:237] + "…"
        lines.append(f"- (p{int(importance)}) {content}")
    if not lines:
        return "(no memories yet)"
    return "\n".join(lines)


def format_recent_conversation(turns: Iterable[dict[str, Any]]) -> str:
    lines: list[str] = []
    for turn in turns:
        role = (turn.get("role") or "").strip().lower()
        content = (turn.get("content") or "").strip()
        if not content:
            continue
        if role == "user":
            speaker = "User"
        elif role == "assistant":
            speaker = "ARIA"
        else:
            speaker = role.capitalize() or "Note"
        if len(content) > 600:
            content = content[:597] + "…"
        lines.append(f"{speaker}: {content}")
    if not lines:
        return "(no recent conversation)"
    return "\n".join(lines)


def current_datetime_string() -> str:
    now = _dt.datetime.now().astimezone()
    # Format: Sunday, 2025-09-14 14:35 PDT
    return now.strftime("%A, %Y-%m-%d %H:%M %Z").rstrip()


# ── main builder ─────────────────────────────────────────────────────────────


def build_system_prompt(
    profile: str | None = None,
    memory_digest: str | Iterable[dict[str, Any]] | None = None,
    recent_conversation: str | Iterable[dict[str, Any]] | None = None,
    current_datetime: str | None = None,
    settings: Settings | None = None,
) -> str:
    """Render the ARIA system prompt with the four template blocks."""

    settings = settings or get_settings()

    profile_text = profile if profile is not None else load_profile(settings)

    if memory_digest is None:
        memory_text = "(no memories yet)"
    elif isinstance(memory_digest, str):
        memory_text = memory_digest.strip() or "(no memories yet)"
    else:
        memory_text = format_memory_digest(memory_digest)

    if recent_conversation is None:
        recent_text = "(no recent conversation)"
    elif isinstance(recent_conversation, str):
        recent_text = recent_conversation.strip() or "(no recent conversation)"
    else:
        recent_text = format_recent_conversation(recent_conversation)

    dt_text = current_datetime or current_datetime_string()

    return SYSTEM_TEMPLATE.format(
        profile=profile_text,
        memory_digest=memory_text,
        recent_conversation=recent_text,
        current_datetime=dt_text,
    )


def build_messages(
    user_text: str,
    profile: str | None = None,
    memory_digest: str | Iterable[dict[str, Any]] | None = None,
    recent_conversation: str | Iterable[dict[str, Any]] | None = None,
    current_datetime: str | None = None,
    settings: Settings | None = None,
) -> list[dict[str, str]]:
    """Produce a 2-message list (system + user) ready for ``LLMClient.chat``.

    Recent conversation is rendered into the system message rather than as
    chat turns, to keep the model's identity instructions adjacent to context.
    """
    system = build_system_prompt(
        profile=profile,
        memory_digest=memory_digest,
        recent_conversation=recent_conversation,
        current_datetime=current_datetime,
        settings=settings,
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user_text},
    ]
