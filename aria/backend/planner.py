"""Planning / clarification helper.

Before kicking off a long ``RUN_SKILL`` workflow on a vague request, ARIA can
call :func:`needs_clarification` to decide whether to ask the user a quick
follow-up. This keeps the assistant from generating a 10-file project when
the user only wanted a one-paragraph summary.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True)
class ClarificationPlan:
    needed: bool
    questions: tuple[str, ...]
    reason: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "needed": self.needed,
            "questions": list(self.questions),
            "reason": self.reason,
        }


_VAGUE_TRIGGERS = (
    re.compile(r"\bbuild\b", re.IGNORECASE),
    re.compile(r"\bcreate (?:a|an)\b", re.IGNORECASE),
    re.compile(r"\bmake (?:a|an)\b", re.IGNORECASE),
    re.compile(r"\bgenerate\b", re.IGNORECASE),
    re.compile(r"\bnew (?:site|website|app|project)\b", re.IGNORECASE),
)

_SPECIFICITY_HINTS = (
    "landing page", "dashboard", "marketing", "portfolio", "ecommerce",
    "react", "vue", "svelte", "nextjs", "next.js", "tailwind",
    "minimal", "dark", "light", "playful", "professional",
    "blue", "red", "purple", "monochrome",
)


def needs_clarification(brief: str) -> ClarificationPlan:
    """Decide whether to ask the user clarifying questions before building."""
    text = (brief or "").strip()
    if not text:
        return ClarificationPlan(
            needed=True,
            questions=("What would you like me to build?",),
            reason="empty brief",
        )

    matched_trigger = any(rx.search(text) for rx in _VAGUE_TRIGGERS)
    if not matched_trigger:
        return ClarificationPlan(needed=False, questions=())

    lowered = text.lower()
    hits = sum(1 for hint in _SPECIFICITY_HINTS if hint in lowered)
    if hits >= 2 and len(text) >= 80:
        return ClarificationPlan(needed=False, questions=(),
                                 reason="brief is specific enough")

    questions: list[str] = []
    if "site" in lowered or "website" in lowered or "page" in lowered:
        if "landing" not in lowered and "dashboard" not in lowered:
            questions.append("Should this be a simple landing page or a full app?")
        questions.append("What style should the website have?")
        questions.append("Do you want files generated, or just a plan?")
    elif "app" in lowered:
        questions.append("Web app, mobile, or CLI?")
        questions.append("What features must it have on day one?")
    else:
        questions.append("Could you describe the goal in one or two sentences?")
        questions.append("Should I generate files, or just a plan first?")

    return ClarificationPlan(
        needed=True,
        questions=tuple(_dedupe(questions))[:3],
        reason="vague build request",
    )


def _dedupe(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for it in items:
        key = it.strip().lower()
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(it)
    return out
