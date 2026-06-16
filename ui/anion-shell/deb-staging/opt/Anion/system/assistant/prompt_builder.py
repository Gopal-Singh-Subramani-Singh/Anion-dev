#!/usr/bin/env python3
"""
assistant/prompt_builder.py — Phase C: Shared Enriched Prompt Builder

Single prompt-construction layer that injects current context, memory,
and retrieved knowledge into all assistant-facing LLM calls.

Phase A: Basic context, memory, retrieval injection.
Phase B: Live awareness signals — active window, session duration,
         idle state, CPU/RAM, time-of-day.
Phase C: Cross-session memory — last session summary, relevant memories,
         behavioral patterns.

All assistant entry points (conversation, greeting, suggestion, nudge,
plan_explanation) route through build_enriched_prompt().
"""

import json
from typing import Any

from assistant.personality import (
    ANION_COMPACT_SUFFIX,
    ANION_PLAN_SUFFIX,
    ANION_SYSTEM_PROMPT,
)

# Maximum prompt size (characters) to stay within model context windows
MAX_PROMPT_CHARS = 6000
MAX_CONTEXT_BLOCK_CHARS = 1800
MAX_MEMORY_BLOCK_CHARS = 1200
MAX_RETRIEVAL_BLOCK_CHARS = 800
MAX_CONTINUITY_BLOCK_CHARS = 600


def build_enriched_prompt(
    user_input: str,
    context: dict[str, Any],
    memory: dict[str, Any],
    mode: str = "conversation",
    retrieved_memories: list[dict] | None = None,
    plan_data: dict | None = None,
    continuity_context: dict[str, Any] | None = None,
    decision_context: dict[str, Any] | None = None,
) -> dict[str, str]:
    """Build a structured prompt for the LLM.

    Args:
        user_input: The user's message or query
        context: Current system context (workspace, files, events, etc.)
        memory: Session and long-term memory (facts, history, etc.)
        mode: One of 'conversation', 'greeting', 'suggestion', 'nudge', 'plan_explanation'
        retrieved_memories: RAG-retrieved memory items (from retrieval.py)
        plan_data: Structured plan data (for plan_explanation mode)
        continuity_context: Phase C cross-session memory (last_session_summary, patterns)

    Returns:
        Dict with 'system_prompt' and 'user_prompt' keys ready for LLM call.
    """
    system_prompt = ANION_SYSTEM_PROMPT
    blocks = []

    # 0. Phase VISIBILITY: DecisionContext "Right now" block — must be
    # first so the assistant grounds in real Anion state before any other
    # context. If a DecisionContext is provided, it dominates.
    if decision_context:
        rn_block = _format_decision_context_block(decision_context)
        if rn_block:
            blocks.append(rn_block)

    # 1. Context block — what's happening right now
    ctx_block = _format_context_block(context)
    if ctx_block:
        blocks.append(ctx_block)

    # 2. Memory block — what we know from the past
    mem_block = _format_memory_block(memory)
    if mem_block:
        blocks.append(mem_block)

    # 3. Phase C: Continuity block — cross-session memory + patterns
    if continuity_context:
        cont_block = _format_continuity_block(continuity_context)
        if cont_block:
            blocks.append(cont_block)

    # 4. Retrieved memories block — semantically relevant past knowledge
    if retrieved_memories:
        ret_block = _format_retrieval_block(retrieved_memories)
        if ret_block:
            blocks.append(ret_block)

    # 5. Phase Cx: Cross-device continuity context
    cd_block = _format_cross_device_block(context, continuity_context)
    if cd_block:
        blocks.append(cd_block)

    # 6. Phase K: Deep context — compressed accessibility/screen context
    deep_ctx_block = _format_deep_context_block(context)
    if deep_ctx_block:
        blocks.append(deep_ctx_block)

    # 7. Mode-specific behavioral hints
    hint_block = _format_mode_hints(mode, plan_data)
    if hint_block:
        blocks.append(hint_block)

    # 7. User request
    user_block = _format_user_block(user_input, mode)

    # Assemble final user prompt
    combined_blocks = "\n\n".join(blocks)
    user_prompt = f"{combined_blocks}\n\n{user_block}" if combined_blocks else user_block

    # Enforce size bound
    if len(user_prompt) > MAX_PROMPT_CHARS:
        user_prompt = user_prompt[:MAX_PROMPT_CHARS]

    return {
        "system_prompt": system_prompt,
        "user_prompt": user_prompt,
    }


def _format_context_block(context: dict[str, Any]) -> str:
    """Format current system context into a clean prompt block."""
    if not context:
        return ""

    lines = []

    workspace = context.get("workspace") or context.get("workspace_name", "")
    if workspace:
        lines.append(f"Workspace: {workspace}")

    # Phase B: Active window (from awareness engine)
    active_window = context.get("active_window") or context.get("active_app", "")
    active_title = context.get("active_window_title", "")
    if active_window:
        if active_title and active_title != active_window:
            lines.append(f"Focused: {active_window} ({active_title[:80]})")
        else:
            lines.append(f"Focused: {active_window}")
    elif context.get("active_app"):
        lines.append(f"Active app: {context['active_app']}")

    # Recent files — compact list
    files = context.get("recent_files") or context.get("files", [])
    if files:
        file_names = []
        for f in files[:5]:
            if isinstance(f, dict):
                name = f.get("path") or f.get("name", "")
            else:
                name = str(f)
            if name:
                # Use basename for readability
                short = name.rsplit("/", 1)[-1] if "/" in name else name
                file_names.append(short)
        if file_names:
            lines.append(f"Recent files: {', '.join(file_names)}")

    # Most-returned file
    most_returned = context.get("most_returned_file", "")
    if most_returned:
        short = most_returned.rsplit("/", 1)[-1] if "/" in most_returned else most_returned
        lines.append(f"Frequently accessed: {short}")

    # Phase B: Session duration (from awareness engine)
    session_duration = context.get("session_duration_minutes")
    if session_duration and session_duration > 0:
        if session_duration < 60:
            lines.append(f"Session: {int(session_duration)} min")
        else:
            hours = session_duration / 60
            lines.append(f"Session: {hours:.1f}h")

    # Phase B: Idle state (from awareness engine)
    idle_state = context.get("idle_state", False)
    idle_seconds = context.get("idle_seconds", 0)
    if idle_state and idle_seconds > 0:
        idle_min = idle_seconds // 60
        lines.append(f"Idle: {idle_min} min")
    elif idle_state is False and session_duration and session_duration > 0:
        lines.append("Idle: no")

    # Phase B: System resources (from awareness engine)
    cpu = context.get("cpu_percent") or context.get("cpu")
    ram = context.get("ram_percent") or context.get("ram")
    if cpu is not None or ram is not None:
        parts = []
        if cpu is not None:
            parts.append(f"CPU {cpu}%" if isinstance(cpu, (int, float)) else f"CPU {cpu}")
        if ram is not None:
            parts.append(f"RAM {ram}%" if isinstance(ram, (int, float)) else f"RAM {ram}")
        if parts:
            lines.append(f"System: {', '.join(parts)}")
    else:
        # Fallback to old system_metrics format
        metrics = context.get("system_metrics", {})
        if metrics:
            parts = []
            if metrics.get("cpu"):
                parts.append(f"CPU {metrics['cpu']}")
            if metrics.get("ram"):
                parts.append(f"RAM {metrics['ram']}")
            battery = metrics.get("battery")
            if battery and battery != "N/A":
                parts.append(f"Battery {battery}")
            if parts:
                lines.append(f"System: {', '.join(parts)}")

    # Phase B: Time of day (from awareness engine)
    tod = context.get("time_of_day", "")
    if tod:
        lines.append(f"Time: {tod}")

    # Recent activity (compact summary, not raw events)
    events = context.get("events") or context.get("recent_activity", [])
    if events:
        activity_summary = _summarize_events(events[:8])
        if activity_summary:
            lines.append(f"Recent activity: {activity_summary}")

    # Phase G: Desktop Environment State
    desktop = context.get("desktop", {})
    if desktop and desktop.get("desktop_available"):
        dt_lines = []
        if desktop.get("desktop_focused_workspace"):
            dt_lines.append(f"Focused WS: {desktop['desktop_focused_workspace']}")
        apps = desktop.get("desktop_active_apps", [])
        if apps:
            dt_lines.append(f"Open apps: {', '.join(apps[:6])}")
        if dt_lines:
            lines.append("Desktop: " + "; ".join(dt_lines))

    if not lines:
        return ""

    block = "Current context:\n" + "\n".join(f"- {l}" for l in lines)
    return block[:MAX_CONTEXT_BLOCK_CHARS]


def _format_memory_block(memory: dict[str, Any]) -> str:
    """Format memory/facts into a clean prompt block."""
    if not memory:
        return ""

    lines = []

    # Last session summary
    last_session = memory.get("last_session_summary", "")
    if last_session:
        lines.append(f"Last session: {_truncate(last_session, 200)}")

    # Relevant facts
    facts = memory.get("facts") or memory.get("relevant_facts", [])
    if facts:
        for fact in facts[:5]:
            if isinstance(fact, dict):
                key = fact.get("key", "")
                val = fact.get("value_json", "")
                if key:
                    # Parse value_json if compact
                    try:
                        parsed = json.loads(val) if isinstance(val, str) else val
                        if isinstance(parsed, dict):
                            val = ", ".join(f"{k}: {v}" for k, v in list(parsed.items())[:3])
                        elif isinstance(parsed, list):
                            val = f"{len(parsed)} items"
                    except (json.JSONDecodeError, TypeError):
                        pass
                    lines.append(f"{key}: {_truncate(str(val), 120)}")
            elif isinstance(fact, str):
                lines.append(_truncate(fact, 120))

    # Chat history (compact)
    history = memory.get("chat_history", [])
    if history:
        recent = history[-3:]
        for h in recent:
            role = h.get("role", "")
            text = _truncate(h.get("text", ""), 100)
            if role and text:
                lines.append(f"[{role}] {text}")

    if not lines:
        return ""

    block = "Memory:\n" + "\n".join(f"- {l}" for l in lines)
    return block[:MAX_MEMORY_BLOCK_CHARS]


def _format_retrieval_block(retrieved: list[dict]) -> str:
    """Format retrieved memory items into a compact prompt block."""
    if not retrieved:
        return ""

    lines = []
    for item in retrieved[:5]:
        text = item.get("text", "")
        kind = item.get("kind", "")
        if text:
            prefix = f"[{kind}] " if kind else ""
            lines.append(f"{prefix}{_truncate(text, 150)}")

    if not lines:
        return ""

    block = "Relevant memory:\n" + "\n".join(f"- {l}" for l in lines)
    return block[:MAX_RETRIEVAL_BLOCK_CHARS]


def _format_continuity_block(continuity_context: dict[str, Any]) -> str:
    """Phase C: Format cross-session memory into a clean prompt block.

    Includes:
      - Last session summary (condensed)
      - Relevant retrieved memories
      - Behavioral patterns (max 3)
    """
    if not continuity_context:
        return ""

    lines = []

    # Last session summary
    last_summary = continuity_context.get("last_session_summary", "")
    if last_summary:
        # Take first 2 bullet points
        bullets = [l.strip() for l in last_summary.split("\n") if l.strip()][:2]
        condensed = "; ".join(b.lstrip("•- ").strip() for b in bullets)
        lines.append(f"Last session: {_truncate(condensed, 200)}")

    # Relevant memories (from retrieval)
    memories = continuity_context.get("relevant_memories", [])
    for m in memories[:3]:
        text = m.get("text", "")
        kind = m.get("kind", "")
        if text and kind != "session_summary":  # avoid duplication
            lines.append(f"Relevant: {_truncate(text, 120)}")

    # Behavioral patterns
    patterns = continuity_context.get("patterns", [])
    for p in patterns[:3]:
        lines.append(_truncate(p, 120))

    if not lines:
        return ""

    block = "Memory:\n" + "\n".join(f"- {l}" for l in lines[:5])
    return block[:MAX_CONTINUITY_BLOCK_CHARS]


def _format_cross_device_block(
    context: dict[str, Any], continuity_context: dict[str, Any] | None = None,
) -> str:
    """Phase Cx: Format cross-device continuity into a prompt block.

    Keeps it to one compact line so the assistant can naturally reference
    the other device without being instructed to.
    """
    # Check if context has thread_id and a conn reference
    thread_id = ""
    if context:
        thread_id = context.get("thread_id", "")
    if not thread_id and continuity_context:
        thread_id = continuity_context.get("thread_id", "")

    if not thread_id:
        return ""

    try:
        import sqlite3

        from assistant.cross_device import CrossDeviceEngine

        # Look for a conn in continuity_context or global
        conn = None
        if continuity_context and hasattr(continuity_context, '_conn'):
            conn = continuity_context._conn
        if not conn:
            # Try to open the shared db
            import os
            db_path = os.path.expanduser("~/.anion/anion_ct.db")
            if os.path.exists(db_path):
                conn = sqlite3.connect(db_path, check_same_thread=False)

        if not conn:
            return ""

        cd = CrossDeviceEngine(conn)
        line = cd.get_cross_device_prompt_context(thread_id)
        if line:
            return f"Cross-device:\n- {line}"
    except Exception:
        pass

    return ""


def _format_mode_hints(mode: str, plan_data: dict | None = None) -> str:
    """Add mode-specific behavioral instructions."""
    if mode == "greeting":
        return (
            "Task: Generate a short greeting for the user.\n"
            + ANION_COMPACT_SUFFIX
        )
    elif mode == "suggestion":
        return (
            "Task: Suggest one relevant action the user might want to take.\n"
            + ANION_COMPACT_SUFFIX
        )
    elif mode == "nudge":
        return (
            "Task: Generate a brief, relevant proactive message.\n"
            + ANION_COMPACT_SUFFIX
        )
    elif mode == "plan_explanation":
        plan_text = ""
        if plan_data:
            steps = plan_data.get("steps") or plan_data.get("plan", [])
            goal = plan_data.get("intent") or plan_data.get("goal", "action")
            plan_text = f"Goal: {goal}\nSteps:\n"
            for i, s in enumerate(steps[:6]):
                if isinstance(s, dict):
                    desc = s.get("intent") or s.get("tool") or s.get("command", "")
                    plan_text += f"  {i+1}. {desc}\n"
                else:
                    plan_text += f"  {i+1}. {s}\n"
        return f"Plan to explain:\n{plan_text}\n{ANION_PLAN_SUFFIX}"
    elif mode == "conversation":
        return ""
    return ""


def _format_user_block(user_input: str, mode: str) -> str:
    """Format the user's input/request."""
    if mode == "greeting":
        return "Generate the greeting now."
    elif mode == "suggestion":
        return "Generate one suggestion chip now."
    elif mode == "nudge":
        return "Generate the nudge message now."
    elif mode == "plan_explanation":
        return "Rephrase the plan now."

    return f"User: {user_input}" if user_input else ""


def _summarize_events(events: list) -> str:
    """Create a compact summary of recent events including metadata."""
    if not events:
        return ""
    summaries = []
    for ev in events[:15]:
        if isinstance(ev, dict):
            event_name = ev.get("event", "")
            meta = ev.get("meta", {})
            if event_name:
                clean = event_name.replace(".", " ").replace("_", " ")
                if meta and isinstance(meta, dict):
                    # Try to extract useful info like path, process, or query
                    target = meta.get("path") or meta.get("query") or meta.get("process") or meta.get("window")
                    if target:
                        clean += f" ({_truncate(str(target), 40)})"
                summaries.append(clean)
        elif isinstance(ev, str):
            summaries.append(ev[:60])
    return "; ".join(summaries) if summaries else ""


def _truncate(text: str, max_len: int) -> str:
    """Truncate text with ellipsis if too long."""
    text = (text or "").strip()
    if len(text) <= max_len:
        return text
    return text[:max_len - 3] + "..."


def _format_deep_context_block(context: dict[str, Any]) -> str:
    """Phase K: Format deep context into a compressed prompt block.

    Injects accessibility/screen context when available.
    Never dumps raw UI text — always compressed.
    """
    deep = context.get("deep_context", {})
    if not deep or not deep.get("deep_context_available"):
        return ""

    lines = []

    visible = deep.get("visible_task", "")
    if visible:
        lines.append(f"Visible: {_truncate(visible, 120)}")

    selected = deep.get("selected_text", "")
    if selected:
        lines.append(f"Selected: {_truncate(selected, 100)}")

    app = deep.get("app", "")
    if app and not visible:
        lines.append(f"App: {app}")

    if not lines:
        return ""

    block = "[Deep context]\n" + "\n".join(lines)
    return block[:400]



def _format_decision_context_block(decision_context: dict[str, Any]) -> str:
    """Phase VISIBILITY: Render DecisionContext as a compact 'Right now' block.

    DecisionContext is the unified context that every assistant-facing
    prompt must be built from. We render the most ground-truth fields
    first so the assistant naturally references them.
    """
    if not decision_context:
        return ""

    lines: list[str] = ["Right now:"]

    thread = decision_context.get("active_thread") or {}
    if thread.get("name"):
        tline = f"- Active thread: {thread['name']}"
        if thread.get("summary"):
            tline += f" — {_truncate(thread['summary'], 140)}"
        lines.append(tline)

    goal = decision_context.get("active_goal") or {}
    if goal.get("title"):
        gline = f"- Active goal: {goal['title']}"
        if goal.get("next_step"):
            gline += f" (next: {_truncate(goal['next_step'], 80)})"
        lines.append(gline)

    cont = decision_context.get("continuity") or {}
    last = cont.get("last_session") or cont.get("summary")
    if last:
        lines.append(f"- Last session: {_truncate(last, 160)}")

    summaries = decision_context.get("generated_summaries") or []
    for s in summaries[:2]:
        if isinstance(s, dict) and s.get("text"):
            kind = s.get("kind", "summary")
            lines.append(f"- {kind}: {_truncate(s['text'], 140)}")

    deep = decision_context.get("deep_context") or {}
    deep_summary = deep.get("summary") or deep.get("visible_task")
    if deep_summary:
        lines.append(f"- Visible context: {_truncate(deep_summary, 140)}")

    cd = decision_context.get("cross_device") or {}
    cd_hint = cd.get("resume_hint") or cd.get("message")
    if cd_hint and cd.get("configured"):
        lines.append(f"- Cross-device: {_truncate(cd_hint, 140)}")

    rs = decision_context.get("resource_state") or {}
    if rs.get("level") and rs.get("level") != "normal":
        lines.append(f"- System pressure: {rs['level']}")

    pinned = decision_context.get("pinned_files") or {}
    if pinned.get("paths"):
        names = [p.rsplit("/", 1)[-1] for p in pinned["paths"][:6]]
        lines.append(f"- Pinned files: {', '.join(names)}")
        snippet = pinned.get("snippet", "")
        if snippet:
            lines.append(_truncate(snippet, 800))

    sugs = decision_context.get("suggestions") or []
    if sugs:
        top = sugs[0]
        if isinstance(top, dict) and top.get("label"):
            lines.append(f"- Suggestion: {top['label']}")

    if len(lines) == 1:
        return ""
    return "\n".join(lines)[:2000]
