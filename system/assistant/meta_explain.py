#!/usr/bin/env python3
"""
assistant/meta_explain.py — Phase F: Meta Transparency Handlers

Handles user queries about Anion's own behavior:
  - "Why did you suggest that?"
  - "Why did you say that?"
  - "What are you tracking?"
  - "What do you remember?"
  - "How do you know that?"

Answers from real internal state — recent insight sources, nudge sources,
handler sources, memory API, and awareness context. Never fabricates
explanations.
"""

import logging
from typing import Any, Dict, List, Optional

logger = logging.getLogger("anion-meta-explain")


class MetaExplainer:
    """Explains Anion's recent behavior and data sources."""

    def __init__(
        self,
        insight_engine=None,
        awareness=None,
        continuity_engine=None,
        event_logger=None,
    ):
        self._insights = insight_engine
        self._awareness = awareness
        self._continuity = continuity_engine
        self._event_logger = event_logger

    def explain(
        self,
        sub_type: str,
        message: str,
        context: Dict[str, Any],
        continuity: Optional[Dict[str, Any]] = None,
        last_route=None,
    ) -> Optional[Dict[str, Any]]:
        """Generate an explanation for a meta query.

        Args:
            sub_type: The meta query sub-type (capabilities, explain_behavior, etc.)
            message: The original user message
            context: Current system context
            continuity: Continuity context if available
            last_route: Last request routing metadata (RequestMeta)

        Returns:
            Dict with 'text' and 'confidence', or None.
        """
        handler_map = {
            "capabilities": self._explain_capabilities,
            "explain_behavior": self._explain_behavior,
            "explain_tracking": self._explain_tracking,
            "explain_memory": self._explain_memory,
            "explain_source": self._explain_source,
        }

        handler = handler_map.get(sub_type)
        if not handler:
            return None

        try:
            return handler(message, context, continuity, last_route)
        except Exception as e:
            logger.error("Meta explain failed for %s: %s", sub_type, e)
            return None

    # ── Handlers ────────────────────────────────────────────────────────────

    def _explain_capabilities(
        self, message: str, context: Dict,
        continuity: Optional[Dict], last_route,
    ) -> Dict[str, Any]:
        """What can you do?"""
        capabilities = [
            "Track your active window, workspace, and session duration",
            "Monitor CPU and RAM usage in real-time",
            "Remember what you worked on across sessions",
            "Detect patterns like repeated file access or context switching",
            "Answer questions about recent file changes and system state",
            "Generate insights from combined system signals",
            "Create and execute action plans with your approval",
            "Provide grounded suggestions based on your actual activity",
        ]

        text = "Here's what I can do:\n" + "\n".join(f"• {c}" for c in capabilities)
        text += "\n\nAll of this runs locally on your machine — nothing leaves your system."

        return {"text": text, "confidence": 1.0}

    def _explain_behavior(
        self, message: str, context: Dict,
        continuity: Optional[Dict], last_route,
    ) -> Dict[str, Any]:
        """Why did you say/suggest that?"""
        parts = []

        # Check last insight
        if self._insights and self._insights.last_insight:
            insight = self._insights.last_insight
            parts.append(f"My last observation was based on: {', '.join(insight.signals)}")
            parts.append(f"Pattern detected: {insight.kind} (confidence: {insight.confidence:.0%})")

        # Check last routing metadata
        if last_route:
            if hasattr(last_route, "request_class"):
                parts.append(f"Your last query was classified as: {last_route.request_class}")
            if hasattr(last_route, "handler_name") and last_route.handler_name:
                parts.append(f"Handled by: {last_route.handler_name}")
            if hasattr(last_route, "used_deterministic_handler") and last_route.used_deterministic_handler:
                parts.append("I answered from real system data, not an LLM guess")
            elif hasattr(last_route, "used_llm") and last_route.used_llm:
                parts.append("I used the language model to generate that response")

        if not parts:
            return {
                "text": "I don't have enough context about my last suggestion to explain it right now.",
                "confidence": 0.3,
            }

        text = " ".join(parts) + "."
        return {"text": text, "confidence": 0.8}

    def _explain_tracking(
        self, message: str, context: Dict,
        continuity: Optional[Dict], last_route,
    ) -> Dict[str, Any]:
        """What are you tracking?"""
        tracking = []

        if context.get("active_window"):
            tracking.append(f"Active window: {context['active_window']}")
        if context.get("workspace"):
            tracking.append(f"Workspace: {context['workspace']}")
        if context.get("session_duration_minutes"):
            tracking.append(f"Session duration: {context['session_duration_minutes']:.0f} minutes")
        if context.get("cpu_percent") is not None:
            tracking.append(f"CPU: {context['cpu_percent']:.0f}%")
        if context.get("ram_percent") is not None:
            tracking.append(f"RAM: {context['ram_percent']:.0f}%")
        if context.get("idle_state") is not None:
            tracking.append(f"Idle: {'yes' if context['idle_state'] else 'no'}")
        if context.get("window_switch_count"):
            tracking.append(f"Recent window switches: {context['window_switch_count']}")

        recent = context.get("recent_files") or []
        if recent:
            count = len(recent)
            tracking.append(f"Recent files: {count} tracked")

        if not tracking:
            return {
                "text": "I'm not actively tracking anything right now — the awareness engine may not be running.",
                "confidence": 0.5,
            }

        text = "Currently tracking:\n" + "\n".join(f"• {t}" for t in tracking)
        text += "\n\nAll data stays local. Nothing is sent externally."
        return {"text": text, "confidence": 0.9}

    def _explain_memory(
        self, message: str, context: Dict,
        continuity: Optional[Dict], last_route,
    ) -> Dict[str, Any]:
        """What do you remember?"""
        parts = []

        if continuity:
            summary = continuity.get("last_session_summary", "")
            if summary:
                lines = [l.strip().lstrip("•- ").strip() for l in summary.split("\n") if l.strip()]
                if lines:
                    parts.append("From last session: " + "; ".join(lines[:3]))

            patterns = continuity.get("patterns", [])
            if patterns:
                parts.append("Patterns noticed: " + "; ".join(patterns[:3]))

            memories = continuity.get("relevant_memories", [])
            if memories:
                parts.append(f"{len(memories)} relevant memory items stored")

        # Check memory summary from continuity engine
        if self._continuity:
            try:
                summary = self._continuity.get_memory_summary()
                total = summary.get("total_items", 0)
                if total > 0:
                    kinds = summary.get("kinds", {})
                    kind_str = ", ".join(f"{v} {k}" for k, v in kinds.items())
                    parts.append(f"Memory store: {total} items ({kind_str})")
            except Exception:
                pass

        if not parts:
            return {
                "text": "I don't have stored memories yet. Memory builds up over sessions.",
                "confidence": 0.5,
            }

        text = "\n".join(f"• {p}" for p in parts)
        return {"text": text, "confidence": 0.8}

    def _explain_source(
        self, message: str, context: Dict,
        continuity: Optional[Dict], last_route,
    ) -> Dict[str, Any]:
        """How do you know that?"""
        sources = []

        if last_route:
            if hasattr(last_route, "used_deterministic_handler") and last_route.used_deterministic_handler:
                sources.append("Direct system data (deterministic handler)")
                if hasattr(last_route, "handler_name") and last_route.handler_name:
                    sources.append(f"Specific handler: {last_route.handler_name}")
            if hasattr(last_route, "used_retrieval") and last_route.used_retrieval:
                sources.append("Retrieved from stored memories")
            if hasattr(last_route, "used_llm") and last_route.used_llm:
                sources.append("Language model interpretation")

        if self._insights and self._insights.last_insight:
            insight = self._insights.last_insight
            sources.append(f"Insight signals: {', '.join(insight.signals)}")

        if not sources:
            return {
                "text": "I don't have clear provenance for my last statement. It may have come from general context.",
                "confidence": 0.4,
            }

        text = "My sources for that:\n" + "\n".join(f"• {s}" for s in sources)
        return {"text": text, "confidence": 0.8}
