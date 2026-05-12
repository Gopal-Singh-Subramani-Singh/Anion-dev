#!/usr/bin/env python3
"""
assistant/response_composer.py — Phase F: Grounded Response Composition

Standardizes how grounded answers are phrased so deterministic responses
still sound like Anion — natural, concise, and evidence-backed.

Response structure (in order):
  1. Observed fact — what the system knows
  2. Optional interpretation — what it likely means
  3. Optional offer — what Anion can do next

No speculation beyond evidence. No robotic data dumps.
"""

import logging
from typing import Optional

logger = logging.getLogger("anion-response-composer")


def compose_grounded_response(
    observation: str,
    interpretation: Optional[str] = None,
    offer: Optional[str] = None,
) -> str:
    """Compose a grounded response in Anion's voice.

    Args:
        observation: The factual observation (required)
        interpretation: Optional brief interpretation of the observation
        offer: Optional offer of further help

    Returns:
        Natural-sounding response string in Anion's voice.

    Examples:
        compose_grounded_response(
            "Recently changed files: `main.py`, `prompt_builder.py`",
            "Most activity is around assistant routing",
            "Want me to summarize the changes?"
        )
        → "Recently changed files: `main.py`, `prompt_builder.py`. Most activity
           is around assistant routing. Want me to summarize the changes?"
    """
    if not observation:
        return ""

    parts = []

    # 1. Observation — always present
    obs = observation.rstrip(".")
    parts.append(obs + ".")

    # 2. Interpretation — optional, brief
    if interpretation:
        interp = interpretation.strip().rstrip(".")
        # Ensure it flows naturally — don't capitalize if it's a continuation
        if interp and interp[0].islower():
            parts[-1] = parts[-1].rstrip(".")  # remove period for flow
            parts.append("— " + interp + ".")
        else:
            parts.append(interp + ".")

    # 3. Offer — optional, always a question or suggestion
    if offer:
        offer_text = offer.strip()
        if not offer_text.endswith("?") and not offer_text.endswith("."):
            offer_text += "?"
        parts.append(offer_text)

    return " ".join(parts)


def compose_fallback_response(topic: str) -> str:
    """Compose a grounded unavailability response.

    Used when deterministic data is insufficient. Never returns a generic
    LLM-style speculative answer.

    Args:
        topic: What data was being sought (e.g., "file changes", "errors")

    Returns:
        Explicit, grounded statement about data unavailability.
    """
    topic_clean = topic.strip().rstrip(".")

    templates = {
        "file changes": "I don't have recent file-change data available from this session right now.",
        "active context": "I don't have active context data available right now.",
        "resources": "I don't have system resource data available right now.",
        "errors": "No recent errors or failures found in this session.",
        "session history": "I don't have session history available right now.",
        "continuity": "I don't have session continuity data available. This might be your first session.",
    }

    for key, response in templates.items():
        if key in topic_clean.lower():
            return response

    return f"I don't have {topic_clean} data available right now."


def compose_insight_text(
    pattern: str,
    evidence: str,
    suggestion: Optional[str] = None,
) -> str:
    """Compose an insight message from synthesized signals.

    Args:
        pattern: The identified pattern name
        evidence: Brief evidence summary
        suggestion: Optional action suggestion

    Returns:
        Natural insight text suitable for nudges or ambient preview.
    """
    if not evidence:
        return ""

    text = evidence.rstrip(".")
    if suggestion:
        text += ". " + suggestion.strip()

    return text
