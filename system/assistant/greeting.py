#!/usr/bin/env python3
"""
assistant/greeting.py — Phase C: Memory-Aware Session Greeting

Generates a natural, context-aware greeting when the assistant opens.
Uses the shared prompt builder, unified system prompt, and cross-session
memory to reference previous work and suggest continuation.

Phase A: Basic context-based greeting
Phase C: Last session summary, patterns, continuity suggestions
"""

import logging
from typing import Any, Dict, List, Optional

logger = logging.getLogger("anion-greeting")


def build_session_greeting(
    context: Dict[str, Any],
    memory: Dict[str, Any],
    retrieved_memories: Optional[List[Dict]] = None,
    continuity_context: Optional[Dict[str, Any]] = None,
) -> str:
    """Build a context-aware session greeting.

    Uses real context when available, falls back to a minimal non-awkward
    greeting when context is empty.

    Args:
        context: Current system context (workspace, files, etc.)
        memory: Session/long-term memory
        retrieved_memories: RAG-retrieved relevant memories
        continuity_context: Phase C memory (last_session_summary, patterns)

    Returns:
        A short, natural greeting string (under 2 sentences).
    """
    # Phase C: Try continuity-aware greeting first
    if continuity_context:
        greeting = _build_continuity_greeting(context, continuity_context)
        if greeting:
            return greeting

    # Try to build a specific greeting from context
    greeting = _build_specific_greeting(context, memory, retrieved_memories)
    if greeting:
        return greeting

    # Minimal fallback — not awkward, not robotic
    return "Ready when you are."


def _build_specific_greeting(
    context: Dict[str, Any],
    memory: Dict[str, Any],
    retrieved_memories: Optional[List[Dict]] = None,
) -> Optional[str]:
    """Attempt to build a specific greeting from available data.

    Returns None if insufficient context for a meaningful greeting.
    """
    parts = []

    # 1. Check for last session info
    last_session = memory.get("last_session_summary", "")
    workspace = context.get("workspace") or context.get("workspace_name", "")

    # 2. Check for recent files
    recent_files = context.get("recent_files") or context.get("files", [])
    file_names = []
    for f in (recent_files or [])[:3]:
        if isinstance(f, dict):
            name = f.get("path") or f.get("name", "")
        else:
            name = str(f)
        if name:
            short = name.rsplit("/", 1)[-1] if "/" in name else name
            file_names.append(short)

    # 3. Check for most-returned file
    most_returned = context.get("most_returned_file", "")
    if most_returned:
        most_returned = most_returned.rsplit("/", 1)[-1] if "/" in most_returned else most_returned

    # 4. Check retrieved memories for continuity
    memory_hint = ""
    if retrieved_memories:
        for m in retrieved_memories[:2]:
            text = m.get("text", "")
            kind = m.get("kind", "")
            if kind == "session_summary" and text:
                memory_hint = text[:120]
                break

    # Build greeting based on what we have
    if last_session and workspace:
        parts.append(f"Welcome back. Last session ended in the {workspace} workspace")
        if file_names:
            parts[-1] += f" — you were working on {', '.join(file_names[:2])}"
        parts[-1] += "."
    elif workspace and file_names:
        parts.append(f"You're in the {workspace} workspace.")
        if most_returned:
            parts.append(f"You've been returning to `{most_returned}` often.")
    elif workspace:
        parts.append(f"You're in the {workspace} workspace.")
    elif last_session:
        parts.append("Welcome back.")
        if memory_hint:
            parts.append(memory_hint.rstrip(".") + ".")
    elif file_names:
        if most_returned:
            parts.append(f"You've been working on `{most_returned}` frequently.")
        else:
            parts.append(f"Recent files: {', '.join(file_names[:2])}.")
    elif memory_hint:
        parts.append(memory_hint.rstrip(".") + ".")
    else:
        return None

    # Session duration hint
    duration = context.get("session_duration_minutes")
    if duration and duration > 90:
        hours = duration / 60
        parts.append(f"You've been at it for {hours:.0f}+ hours.")

    greeting = " ".join(parts)

    # Enforce 2-sentence max
    sentences = greeting.split(". ")
    if len(sentences) > 2:
        greeting = ". ".join(sentences[:2]) + "."

    return greeting if greeting else None


def _build_continuity_greeting(
    context: Dict[str, Any],
    continuity_context: Dict[str, Any],
) -> Optional[str]:
    """Build a greeting from Phase C continuity memory.

    Uses last session summary to suggest continuation.
    Max 2 sentences, natural tone.
    """
    last_summary = continuity_context.get("last_session_summary", "")
    patterns = continuity_context.get("patterns", [])
    workspace = context.get("workspace") or context.get("workspace_name", "")

    if not last_summary and not patterns:
        return None

    parts = []

    if last_summary:
        # Extract the first bullet point as a continuity hint
        lines = [l.strip().lstrip("•-").strip() for l in last_summary.split("\n") if l.strip()]
        if lines:
            first_work = lines[0]
            # Check for unfinished work
            unfinished = ""
            for line in lines:
                lower = line.lower()
                if any(w in lower for w in ["unfinish", "error", "not finish", "did not", "failing"]):
                    unfinished = line
                    break

            if unfinished and workspace:
                parts.append(f"Last time in {workspace} you had unfinished work: {unfinished.rstrip('.')}. Want to pick up there?")
            elif workspace:
                parts.append(f"You were {first_work.rstrip('.').lower()} last time. Want to continue?")
            else:
                parts.append(f"Last session: {first_work.rstrip('.')}. Ready to continue?")
    elif patterns:
        # Use a behavioral pattern
        parts.append(patterns[0].rstrip(".") + ".")

    if not parts:
        return None

    greeting = " ".join(parts)

    # Enforce 2-sentence max
    sentences = greeting.split(". ")
    if len(sentences) > 2:
        greeting = ". ".join(sentences[:2]) + "."

    return greeting if len(greeting) < 300 else greeting[:297] + "..."


def build_greeting_with_llm(
    context: Dict[str, Any],
    memory: Dict[str, Any],
    retrieved_memories: Optional[List[Dict]] = None,
    gateway=None,
) -> str:
    """Generate a greeting using the LLM for more natural phrasing.

    Falls back to the deterministic greeting if LLM is unavailable.
    """
    from assistant.prompt_builder import build_enriched_prompt

    prompt_parts = build_enriched_prompt(
        user_input="",
        context=context,
        memory=memory,
        mode="greeting",
        retrieved_memories=retrieved_memories,
    )

    if gateway:
        try:
            result = gateway.generate(
                prompt=prompt_parts["user_prompt"],
                system_prompt=prompt_parts["system_prompt"],
                options={"temperature": 0.3, "num_predict": 80},
                timeout=8.0,
            )
            if result.ok and not result.fallback_used:
                greeting = result.output.strip()
                # Enforce length limit
                if len(greeting) < 200:
                    return greeting
        except Exception as e:
            logger.warning(f"LLM greeting failed, using deterministic: {e}")

    # Fallback to deterministic
    return build_session_greeting(context, memory, retrieved_memories)
