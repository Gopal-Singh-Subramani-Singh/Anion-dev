"""Action tag parsing for ARIA.

The model is instructed to emit at most one action tag of the form::

    [ACTION:NAME] arg1 ||| arg2 ||| arg3

This module:
- Validates the action name against a whitelist.
- Splits arguments on the ``|||`` separator.
- Returns the spoken response with the tag stripped.
- Tolerates malformed model output without crashing.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# Canonical whitelist of known action names. The model is told about each one
# in prompts.py. Any name not in this set is rejected silently (the spoken
# text is still returned).
KNOWN_ACTIONS: frozenset[str] = frozenset(
    {
        "REMEMBER",
        "RECALL",
        "ADD_TASK",
        "COMPLETE_TASK",
        "LIST_TASKS",
        "CREATE_NOTE",
        "READ_NOTE",
        "DELETE_NOTE",
        "BRIEFING",
        "DRAFT_EMAIL",
        "SEND_EMAIL",
        "CREATE_EVENT",
        "LIST_EVENTS",
        "DELETE_EVENT",
        "RESEARCH",
        "BROWSE",
        "RUN_SKILL",
        "OPEN_APP",
        "PLAY_MUSIC",
        "STOP_MUSIC",
        "VISION_SCREEN",
        "DISPATCH",
    }
)


# Match `[ACTION:NAME] payload` where payload runs to end of line. Allow
# optional whitespace around the colon. Action names are uppercase / digits /
# underscore; we'll uppercase before matching the whitelist.
_ACTION_RE = re.compile(
    r"\[\s*ACTION\s*:\s*(?P<name>[A-Za-z0-9_]+)\s*\]\s*(?P<payload>[^\n\r]*)",
    re.IGNORECASE,
)

_SEP = "|||"


@dataclass(frozen=True)
class ParsedAction:
    """A parsed (and validated) action tag."""

    name: str  # uppercased, in KNOWN_ACTIONS
    args: list[str] = field(default_factory=list)
    raw: str = ""  # the exact substring that was matched

    def arg(self, idx: int, default: str = "") -> str:
        if idx < 0 or idx >= len(self.args):
            return default
        return self.args[idx]

    def to_dict(self) -> dict[str, object]:
        return {"name": self.name, "args": list(self.args), "raw": self.raw}


def parse_action(text: str) -> tuple[str, ParsedAction | None]:
    """Strip an action tag from model output and return (clean_text, parsed).

    Rules:
    - Only the first valid action tag is honoured. Any subsequent tag is left
      as-is in the spoken text only after stripping the first one. We then
      re-run the cleanup pass to remove stray malformed brackets.
    - If the action name is not in :data:`KNOWN_ACTIONS`, the tag is removed
      from the spoken text and ``parsed`` is ``None``.
    - Never raises. Malformed input simply returns ``(text, None)``.
    """
    if not text:
        return "", None
    if not isinstance(text, str):
        try:
            text = str(text)
        except Exception:
            return "", None

    match = _ACTION_RE.search(text)
    if match is None:
        return _final_clean(text), None

    name = match.group("name").upper()
    payload = (match.group("payload") or "").strip()
    raw = match.group(0)

    # Strip *only the first* action tag from the spoken text.
    cleaned = (text[: match.start()] + " " + text[match.end():]).strip()

    if name not in KNOWN_ACTIONS:
        # Unknown action: drop tag, return clean text, no parsed action.
        return _final_clean(cleaned), None

    args = _split_args(payload)
    return _final_clean(cleaned), ParsedAction(name=name, args=args, raw=raw)


def _split_args(payload: str) -> list[str]:
    if not payload:
        return []
    parts = [p.strip() for p in payload.split(_SEP)]
    # Drop trailing empty pieces caused by `arg1 |||` etc. but preserve
    # earlier empties so positional args line up.
    while parts and parts[-1] == "":
        parts.pop()
    return parts


def _final_clean(text: str) -> str:
    """Tidy spoken text after action removal.

    - Collapse the whitespace gap left by tag removal.
    - Strip any obvious leftover brackets like ``[ACTION:FOO ...`` if the
      regex missed them due to malformed truncation.
    """
    if not text:
        return ""
    # Remove orphan opening brackets such as `[ACTION:XYZ` without a closing `]`
    text = re.sub(r"\[\s*ACTION\s*:\s*[^\]\n]*\]?", "", text, flags=re.IGNORECASE)
    # Collapse runs of whitespace caused by removal.
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"\s+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


__all__ = [
    "KNOWN_ACTIONS",
    "ParsedAction",
    "parse_action",
]
