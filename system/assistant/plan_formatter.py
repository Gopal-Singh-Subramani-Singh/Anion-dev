#!/usr/bin/env python3
"""
assistant/plan_formatter.py — Phase A: Conversational Plan Wording

Transforms dry step-by-step plans into collaborative natural language
while preserving the underlying structured plan for execution/safety.
"""

import json
import logging
from typing import Any, Dict, List, Optional

logger = logging.getLogger("anion-plan-formatter")


def format_plan_conversational(plan_data: Dict[str, Any]) -> str:
    """Convert a structured execution plan into conversational wording.

    The underlying plan structure remains unchanged — this only produces
    the human-facing text. Approval controls are still required.

    Args:
        plan_data: Structured plan dict with 'intent'/'goal' and 'steps'/'plan'

    Returns:
        Human-friendly plan description string.
    """
    goal = str(plan_data.get("intent") or plan_data.get("goal") or "")
    steps = plan_data.get("steps") or plan_data.get("plan") or []
    risk = str(plan_data.get("risk") or "SAFE").upper()

    if not steps and not goal:
        return "No action plan available."

    # Extract step descriptions
    step_descriptions = []
    for s in steps[:6]:
        if isinstance(s, dict):
            desc = (s.get("intent") or s.get("tool") or
                    s.get("command") or s.get("action_content") or "")
            action_type = s.get("action_type") or s.get("type", "")
            step_risk = s.get("risk", "SAFE")
            step_descriptions.append({
                "desc": str(desc),
                "type": str(action_type),
                "risk": str(step_risk),
            })
        elif isinstance(s, str):
            step_descriptions.append({"desc": s, "type": "", "risk": "SAFE"})

    # Build conversational text
    if len(step_descriptions) == 0:
        return f"I'll {_lowercase_first(goal)}. Ready to proceed?"

    if len(step_descriptions) == 1:
        desc = step_descriptions[0]["desc"]
        text = f"I'll {_action_to_natural(desc)}."
        if risk == "MODERATE":
            text += " This changes files on disk."
        elif risk == "DANGEROUS":
            text += " ⚠ This is a significant system change."
        text += " Ready to proceed?"
        return text

    # Multi-step plan
    parts = []

    # Opening
    if goal:
        parts.append(f"Here's what I'd do to {_lowercase_first(goal)}:")
    else:
        parts.append("Here's the plan:")

    # Steps as natural bullets
    for i, s in enumerate(step_descriptions):
        natural = _action_to_natural(s["desc"])
        if s["risk"] == "DANGEROUS":
            parts.append(f"  {i+1}. {natural} ⚠")
        else:
            parts.append(f"  {i+1}. {natural}")

    # Risk notice
    if risk == "DANGEROUS" or any(s["risk"] == "DANGEROUS" for s in step_descriptions):
        parts.append("\n⚠ Some steps modify the system significantly.")
    elif risk == "MODERATE":
        parts.append("\nThis will modify files.")

    parts.append("\nWant to go ahead?")

    return "\n".join(parts)


def format_plan_for_llm(plan_data: Dict[str, Any], gateway=None) -> str:
    """Use LLM to rephrase a plan in natural language.

    Falls back to deterministic formatting if LLM is unavailable.
    """
    if not gateway:
        return format_plan_conversational(plan_data)

    from assistant.prompt_builder import build_enriched_prompt

    prompt_parts = build_enriched_prompt(
        user_input="",
        context={},
        memory={},
        mode="plan_explanation",
        plan_data=plan_data,
    )

    try:
        result = gateway.generate(
            prompt=prompt_parts["user_prompt"],
            system_prompt=prompt_parts["system_prompt"],
            options={"temperature": 0.3, "num_predict": 150},
            timeout=8.0,
        )
        if result.ok and not result.fallback_used:
            text = result.output.strip()
            if len(text) > 20:
                return text
    except Exception as e:
        logger.warning(f"LLM plan formatting failed: {e}")

    return format_plan_conversational(plan_data)


def _action_to_natural(action_desc: str) -> str:
    """Convert a technical action description to natural language."""
    desc = (action_desc or "").strip()
    if not desc:
        return "perform an action"

    # Handle common shell commands
    lower = desc.lower()
    if lower.startswith("mkdir"):
        path = desc.split(None, 1)[-1] if " " in desc else "the directory"
        return f"create the folder `{path.strip()}`"
    elif lower.startswith("touch"):
        path = desc.split(None, 1)[-1] if " " in desc else "the file"
        return f"create `{path.strip()}`"
    elif lower.startswith("mv ") or lower.startswith("rename"):
        return f"move/rename: {desc}"
    elif lower.startswith("rm "):
        return f"remove {desc[3:].strip()}"
    elif lower.startswith("git init"):
        return "initialize a git repository"
    elif lower.startswith("git "):
        return f"run `{desc}`"
    elif lower.startswith("ls ") or lower == "ls":
        return "list the directory contents"
    elif lower.startswith("cat "):
        return f"display {desc[4:].strip()}"
    elif "xdg-open" in lower:
        path = desc.replace("xdg-open", "").strip()
        return f"open `{path}`"

    # Phase G: Environment action translations
    if lower == "focus_window" or lower.startswith("focus window"):
        return "switch focus to the window"
    elif lower == "move_window" or lower.startswith("move window"):
        return "move the window"
    elif lower == "switch_workspace":
        return "switch workspace"
    elif lower == "launch_app":
        return "launch the application"
    elif lower == "focus_mode_enter":
        return "enter focus mode"
    elif lower == "focus_mode_exit":
        return "exit focus mode"
    elif lower == "analyze_layout":
        return "analyze current window layout"
    elif lower == "suggest_layout":
        return "suggest an optimal window arrangement"

    # If it's already fairly readable, just lowercase the first letter
    if len(desc) > 5 and desc[0].isupper() and " " in desc:
        return _lowercase_first(desc)

    return desc


def _lowercase_first(text: str) -> str:
    """Lowercase the first character of a string."""
    if not text:
        return text
    return text[0].lower() + text[1:]
