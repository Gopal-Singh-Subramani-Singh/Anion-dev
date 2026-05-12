#!/usr/bin/env python3
"""
assistant/presence_formatter.py — Phase E: Ambient Presence Formatting Helpers

Compact label formatting for the Ambient Presence Bar.
Converts raw context data (paths, durations, workspace names, nudge text)
into short, human-readable labels suitable for a slim bar.

No state — pure functions only.
"""

from __future__ import annotations

import os
from typing import Optional


def format_session_duration(minutes: float) -> str:
    """Format session duration as compact human-readable string.

    Examples:
        0 → 'just now'
        3 → '3m'
        72 → '1h 12m'
        180 → '3h 0m'
        1500 → '25h 0m'
    """
    minutes = max(0, int(minutes))
    if minutes < 1:
        return "just now"
    if minutes < 60:
        return f"{minutes}m"
    hours = minutes // 60
    mins = minutes % 60
    return f"{hours}h {mins}m"


def format_focus_context(context: str, max_len: int = 28) -> str:
    """Format focus context (file path, window title) into a compact label.

    Extracts basename from paths, trims window titles.
    Returns empty string for empty/None input.

    Examples:
        '/home/user/project/src/auth/user.py' → 'user.py'
        'backend.py - VSCode' → 'backend.py'
        '' → ''
        None → ''
    """
    if not context:
        return ""

    text = str(context).strip()
    if not text:
        return ""

    # If it looks like a file path, extract basename
    if "/" in text or "\\" in text:
        text = os.path.basename(text)

    # If it contains common window title separators, take first part
    for sep in [" — ", " - ", " – ", " | "]:
        if sep in text:
            candidate = text.split(sep)[0].strip()
            if candidate:
                text = candidate
                break

    # Trim to max length
    if len(text) > max_len:
        text = text[:max_len - 1] + "…"

    return text


def format_workspace_label(name: str, max_len: int = 18) -> str:
    """Format workspace name into a compact label.

    Trims long workspace names sensibly.

    Examples:
        'my-project' → 'my-project'
        'very-long-workspace-name-here' → 'very-long-workspa…'
        '' → 'default'
        None → 'default'
    """
    if not name:
        return "default"

    text = str(name).strip()
    if not text:
        return "default"

    if len(text) > max_len:
        text = text[:max_len - 1] + "…"

    return text


def format_nudge_preview(text: str, max_len: int = 48) -> str:
    """Format nudge text into a one-line preview for the ambient bar.

    Strips newlines, trims to max_len.

    Examples:
        'You have been working for 3 hours. Consider a break.' → 'You have been working for 3 hours. Consider…'
        '' → ''
        None → ''
    """
    if not text:
        return ""

    line = str(text).strip().replace("\n", " ").replace("\r", "")
    # Collapse multiple spaces
    while "  " in line:
        line = line.replace("  ", " ")

    if len(line) > max_len:
        line = line[:max_len - 1] + "…"

    return line


def format_anion_status(
    is_thinking: bool = False,
    has_nudge: bool = False,
    is_degraded: bool = False,
    presence_state: str = "idle",
    has_insight: bool = False,
) -> str:
    """Map presence state to a compact status label.

    Returns a short human-readable status string.

    Priority: degraded > thinking > has_insight > has_nudge > presence_state.
    """
    if is_degraded:
        return "offline"
    if is_thinking:
        return "thinking"
    if has_insight:
        return "has insight"
    if has_nudge:
        return "has nudge"

    state_map = {
        "idle": "available",
        "listening": "listening",
        "thinking": "thinking",
        "acting": "acting",
        "needs_attention": "attention",
    }
    return state_map.get(presence_state, "available")


def format_status_emoji(
    is_thinking: bool = False,
    has_nudge: bool = False,
    is_degraded: bool = False,
    presence_state: str = "idle",
    has_insight: bool = False,
) -> str:
    """Return a single-character status indicator for the bar.

    Uses colored dot unicode or minimal emoji.
    """
    if is_degraded:
        return "⚠"
    if is_thinking:
        return "◉"
    if has_insight:
        return "◆"
    if has_nudge:
        return "●"
    if presence_state == "listening":
        return "◎"
    if presence_state == "acting":
        return "◈"
    if presence_state == "needs_attention":
        return "●"
    return "○"  # idle / available


def format_insight_preview(text: str, max_len: int = 52) -> str:
    """Format an insight text into a one-line preview for the ambient bar.

    Phase F: Stronger intelligence preview for the ambient bar.

    Examples:
        "You're back in the same unfinished auth flow." → same
        "CPU spike looks tied to your dev build." → same
        "Most changes today are in main.py and prompt_builder.py." → truncated
    """
    if not text:
        return ""

    line = str(text).strip().replace("\n", " ").replace("\r", "")
    while "  " in line:
        line = line.replace("  ", " ")

    if len(line) > max_len:
        line = line[:max_len - 1] + "…"

    return line
