#!/usr/bin/env python3
"""
assistant/resource_policy.py — Phase K: Resource Policy Assistant Integration

Provides resource management capabilities to the assistant:
  - Grounded answers about resource state
  - Policy plan generation
  - Focus compute suggestions
"""

import logging
from typing import Any, Dict, Optional

logger = logging.getLogger("anion-resource-policy")


class ResourcePolicyAssistant:
    """Resource policy assistant integration."""

    def __init__(self, resource_monitor=None, policy_engine=None, policy_tracker=None):
        self._monitor = resource_monitor
        self._policy = policy_engine
        self._tracker = policy_tracker

    def handle_resource_query(self, context: Dict, memory: Dict) -> Dict[str, Any]:
        """Handle 'why is system slow' / 'what is using CPU' queries."""
        if not self._monitor:
            return {
                "text": "Resource monitoring is not available.",
                "refs": [],
                "confidence": 0.0,
            }

        pressure = self._monitor.detect_pressure()
        top = self._monitor.top_processes(5)
        stats = self._monitor.snapshot()

        if not pressure:
            cpu = stats.get("cpu_percent", 0)
            mem = stats.get("memory_percent", 0)
            return {
                "text": f"System looks healthy. CPU: {cpu:.0f}%, Memory: {mem:.0f}%.",
                "refs": ["resource_monitor"],
                "confidence": 0.9,
                "has_offer": False,
            }

        # Build response
        severity = pressure.get("severity", "")
        pressures = pressure.get("pressures", [])

        lines = []
        for p in pressures:
            lines.append(p["message"])

        if top:
            top_str = ", ".join(f"{p['name']} ({p['cpu_percent']}% CPU)" for p in top[:3])
            lines.append(f"Top processes: {top_str}")

        text = " ".join(lines)

        # Check if we can suggest a policy
        has_offer = False
        if self._policy:
            suggestion = self._policy.suggest_policy(context)
            if suggestion:
                text += f"\n\n{suggestion.get('description', '')}"
                has_offer = True

        return {
            "text": text,
            "refs": ["resource_monitor", "process_analysis"],
            "confidence": 0.9,
            "has_offer": has_offer,
            "pressure": pressure,
        }

    def build_focus_plan(self, context: Dict) -> Optional[Dict[str, Any]]:
        """Build a resource focus plan if applicable."""
        if not self._policy:
            return None
        return self._policy.suggest_policy(context)

    def get_ambient_resource_status(self) -> Optional[str]:
        """Get a compact resource status for the ambient bar."""
        if not self._tracker:
            return None
        return self._tracker.get_ambient_status()
