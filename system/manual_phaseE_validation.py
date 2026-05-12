#!/usr/bin/env python3
"""
manual_phaseE_validation.py — Phase E: Manual Validation Test Script

Run this script to exercise the ambient presence layer end-to-end
without needing the full Qt UI running.

Tests:
  1. Formatter output samples
  2. Ambient model state simulation
  3. Nudge → ambient bar flow
  4. Thinking state lifecycle
  5. Session duration progression
  6. Context compression quality check

Usage:
    cd /home/aniondev/anion/system
    .venv/bin/python manual_phaseE_validation.py
"""

import os
import sys
import time

sys.path.insert(0, os.path.dirname(__file__))

from assistant.presence_formatter import (
    format_session_duration,
    format_focus_context,
    format_workspace_label,
    format_nudge_preview,
    format_anion_status,
    format_status_emoji,
)

PASS = "✅"
FAIL = "❌"
results = []


def check(name: str, condition: bool, detail: str = ""):
    status = PASS if condition else FAIL
    results.append((name, condition))
    print(f"  {status} {name}{(' — ' + detail) if detail else ''}")


def section(title: str):
    print(f"\n{'═' * 60}")
    print(f"  {title}")
    print(f"{'═' * 60}")


# ══════════════════════════════════════════════════════════
# 1. FORMAT SESSION DURATION
# ══════════════════════════════════════════════════════════
section("1. Session Duration Formatting")

test_cases = [
    (0, "just now"),
    (1, "1m"),
    (30, "30m"),
    (59, "59m"),
    (60, "1h 0m"),
    (84, "1h 24m"),
    (120, "2h 0m"),
    (180, "3h 0m"),
    (1440, "24h 0m"),
]

for minutes, expected in test_cases:
    result = format_session_duration(minutes)
    check(
        f"duration({minutes}min)",
        result == expected,
        f"got '{result}', expected '{expected}'"
    )


# ══════════════════════════════════════════════════════════
# 2. FOCUS CONTEXT COMPRESSION
# ══════════════════════════════════════════════════════════
section("2. Focus Context Compression")

focus_cases = [
    ("", ""),
    ("Desktop", "Desktop"),
    ("/home/user/project/src/auth/user.py", "user.py"),
    ("backend.py - VSCode", "backend.py"),
    ("main.py — Neovim", "main.py"),
    ("/very/long/path/to/some/deeply/nested/file.rs", "file.rs"),
]

for raw, expected in focus_cases:
    result = format_focus_context(raw)
    check(
        f"focus('{raw[:30]}...')" if len(raw) > 30 else f"focus('{raw}')",
        result == expected,
        f"got '{result}'"
    )


# ══════════════════════════════════════════════════════════
# 3. WORKSPACE LABEL
# ══════════════════════════════════════════════════════════
section("3. Workspace Label Formatting")

ws_cases = [
    ("", "default"),
    (None, "default"),
    ("my-project", "my-project"),
    ("very-long-workspace-name-that-goes-on", "very-long-workspa…"),  # max 18
]

for raw, expected in ws_cases:
    result = format_workspace_label(raw)
    check(
        f"workspace('{raw}')" if raw else f"workspace({raw})",
        result == expected,
        f"got '{result}'"
    )


# ══════════════════════════════════════════════════════════
# 4. NUDGE PREVIEW
# ══════════════════════════════════════════════════════════
section("4. Nudge Preview Compression")

nudge_cases = [
    ("", ""),
    ("Take a break", "Take a break"),
    ("Line1\nLine2\nLine3", "Line1 Line2 Line3"),
]

for raw, expected in nudge_cases:
    result = format_nudge_preview(raw)
    check(
        f"nudge('{raw[:25]}')" if raw else "nudge(empty)",
        result == expected,
        f"got '{result}'"
    )

# Long nudge truncation
long_nudge = "You have been working for 3 hours continuously on the same workspace. Consider saving your progress and taking a break."
result = format_nudge_preview(long_nudge, max_len=48)
check(
    "nudge(long text truncated)",
    len(result) == 48 and result.endswith("…"),
    f"len={len(result)}, ends_with_ellipsis={result.endswith('…')}"
)


# ══════════════════════════════════════════════════════════
# 5. ANION STATUS MAPPING
# ══════════════════════════════════════════════════════════
section("5. Anion Status Mapping")

status_cases = [
    ({}, "available"),
    ({"is_thinking": True}, "thinking"),
    ({"has_nudge": True}, "has nudge"),
    ({"is_degraded": True}, "offline"),
    ({"is_degraded": True, "is_thinking": True, "has_nudge": True}, "offline"),
    ({"is_thinking": True, "has_nudge": True}, "thinking"),
    ({"presence_state": "listening"}, "listening"),
    ({"presence_state": "acting"}, "acting"),
    ({"presence_state": "needs_attention"}, "attention"),
]

for kwargs, expected in status_cases:
    result = format_anion_status(**kwargs)
    check(
        f"status({kwargs})",
        result == expected,
        f"got '{result}'"
    )


# ══════════════════════════════════════════════════════════
# 6. STATUS EMOJI INDICATORS
# ══════════════════════════════════════════════════════════
section("6. Status Emoji Indicators")

emoji_cases = [
    ({}, "○"),
    ({"is_thinking": True}, "◉"),
    ({"has_nudge": True}, "●"),
    ({"is_degraded": True}, "⚠"),
    ({"presence_state": "listening"}, "◎"),
]

for kwargs, expected in emoji_cases:
    result = format_status_emoji(**kwargs)
    check(
        f"emoji({kwargs})",
        result == expected,
        f"got '{result}'"
    )


# ══════════════════════════════════════════════════════════
# 7. AMBIENT BAR COMPACT RENDERING SIMULATION
# ══════════════════════════════════════════════════════════
section("7. Ambient Bar Compact Rendering (Simulated)")

# Simulate what the ambient bar would display
scenarios = [
    {
        "name": "Normal idle state",
        "status": format_anion_status(),
        "emoji": format_status_emoji(),
        "workspace": format_workspace_label("auth"),
        "duration": format_session_duration(84),
        "focus": format_focus_context("/home/user/auth/user.py"),
        "nudge": "",
    },
    {
        "name": "Thinking state",
        "status": format_anion_status(is_thinking=True),
        "emoji": format_status_emoji(is_thinking=True),
        "workspace": format_workspace_label("anion-core"),
        "duration": format_session_duration(120),
        "focus": format_focus_context("backend.py — Visual Studio Code"),
        "nudge": "",
    },
    {
        "name": "Has nudge state",
        "status": format_anion_status(has_nudge=True),
        "emoji": format_status_emoji(has_nudge=True),
        "workspace": format_workspace_label("docs"),
        "duration": format_session_duration(180),
        "focus": format_focus_context("README.md"),
        "nudge": format_nudge_preview("You've been working 3 hours. Take a break."),
    },
    {
        "name": "Degraded state",
        "status": format_anion_status(is_degraded=True),
        "emoji": format_status_emoji(is_degraded=True),
        "workspace": format_workspace_label(""),
        "duration": format_session_duration(5),
        "focus": format_focus_context(""),
        "nudge": "",
    },
]

for s in scenarios:
    bar = f"{s['emoji']} Anion | {s['workspace']} | {s['duration']} | {s['focus']}"
    if s['nudge']:
        bar += f" | ✦ {s['nudge']}"
    print(f"\n  📊 {s['name']}:")
    print(f"     → {bar}")
    check(
        f"bar render: {s['name']}",
        len(bar) < 200,
        f"len={len(bar)}"
    )


# ══════════════════════════════════════════════════════════
# 8. PRESENCE ENGINE INTEGRATION CHECK
# ══════════════════════════════════════════════════════════
section("8. Presence Engine Integration")

try:
    from anion_presence import PresenceEngine, PresenceState, VISUAL_TOKENS

    engine = PresenceEngine()
    check("presence engine importable", True)

    # Test state maps to ambient status
    for state in PresenceState:
        status = format_anion_status(presence_state=state.value)
        check(f"state {state.value} maps to status", len(status) > 0, f"got '{status}'")

    # Test visual tokens exist for all states
    for state in PresenceState:
        token = VISUAL_TOKENS.get(state)
        check(f"visual token for {state.value}", token is not None)

except ImportError:
    check("presence engine importable", False, "anion_presence not found")


# ══════════════════════════════════════════════════════════
# 9. NUDGE ENGINE INTEGRATION CHECK
# ══════════════════════════════════════════════════════════
section("9. Nudge Engine Integration")

try:
    from assistant.nudges import NudgeEngine, NudgeEvent

    engine = NudgeEngine()
    check("nudge engine importable", True)
    check("active_nudge initially None", engine.active_nudge is None)

    # Simulate a nudge fire
    nudge = NudgeEvent(
        nudge_type="long_session",
        text="You've been working for 3+ hours. Consider a break.",
        confidence=0.8,
        timestamp=time.time(),
    )
    preview = format_nudge_preview(nudge.text)
    check("nudge text → preview", len(preview) > 0 and len(preview) <= 48, f"'{preview}'")

except ImportError:
    check("nudge engine importable", False, "assistant.nudges not found")


# ══════════════════════════════════════════════════════════
# 10. QML FILES EXISTENCE CHECK
# ══════════════════════════════════════════════════════════
section("10. QML File Existence")

ui_dir = os.path.join(os.path.dirname(__file__), "anion_ui_qt", "ui")
qml_files = [
    "AmbientPresenceBar.qml",
    "PresenceStatusIndicator.qml",
    "PresenceContextLabel.qml",
]

for f in qml_files:
    path = os.path.join(ui_dir, f)
    check(f"{f} exists", os.path.isfile(path))


# ══════════════════════════════════════════════════════════
# SUMMARY
# ══════════════════════════════════════════════════════════
section("SUMMARY")

total = len(results)
passed = sum(1 for _, ok in results if ok)
failed = total - passed

print(f"\n  Total:  {total}")
print(f"  Passed: {passed} {PASS}")
print(f"  Failed: {failed} {FAIL}")
print()

if failed > 0:
    print("  Failed checks:")
    for name, ok in results:
        if not ok:
            print(f"    {FAIL} {name}")
    print()

sys.exit(0 if failed == 0 else 1)
