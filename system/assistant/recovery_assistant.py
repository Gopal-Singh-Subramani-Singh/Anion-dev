#!/usr/bin/env python3
"""
assistant/recovery_assistant.py — Phase K: Time Travel / Recovery Assistant

Provides time-travel capabilities to the assistant:
  - Grounded answers about available snapshots
  - Snapshot creation for threads/workspaces
  - Diff/preview before restore
  - Safe restore with mandatory backup
"""

import logging
from typing import Any, Dict, List, Optional

logger = logging.getLogger("anion-recovery")


class RecoveryAssistant:
    """Time travel and recovery assistant integration."""

    def __init__(self, time_travel_engine=None):
        self._time_travel = time_travel_engine

    def handle_snapshot_query(self, context: Dict, memory: Dict) -> Dict[str, Any]:
        """Handle 'what snapshots do I have' style queries."""
        if not self._time_travel:
            return {
                "text": "Time travel snapshots are not available.",
                "refs": [],
                "confidence": 0.0,
            }

        snapshots = self._time_travel.list_snapshots()
        if not snapshots:
            return {
                "text": "No snapshots found. I can create one for your current workspace or thread.",
                "refs": ["time_travel"],
                "confidence": 0.7,
                "has_offer": True,
            }

        # Summarize snapshots
        count = len(snapshots)
        latest = snapshots[0] if snapshots else {}
        latest_label = latest.get("label", "unnamed")
        latest_ts = latest.get("created_at", "unknown")

        text = (
            f"You have {count} snapshot(s). "
            f"Latest: \"{latest_label}\" from {latest_ts}."
        )

        return {
            "text": text,
            "refs": ["time_travel_snapshots"],
            "confidence": 0.85,
            "has_offer": True,
            "snapshots": [
                {
                    "id": s.get("id"),
                    "label": s.get("label"),
                    "scope_type": s.get("scope_type"),
                    "created_at": s.get("created_at"),
                }
                for s in snapshots[:5]
            ],
        }

    def build_snapshot_plan(self, scope_type: str, scope_id: str,
                            label: str = "") -> Dict[str, Any]:
        """Build a snapshot plan for user approval."""
        return {
            "intent": f"Create {scope_type} snapshot",
            "intent_class": "time_travel",
            "steps": [
                {
                    "tool": "time_travel.snapshot",
                    "args": {
                        "scope_type": scope_type,
                        "scope_id": scope_id,
                        "label": label,
                    },
                    "description": f"Create a {scope_type} snapshot{' for ' + scope_id if scope_id else ''}",
                    "risk": "SAFE",
                }
            ],
            "summary": f"Create a snapshot of {scope_type} '{scope_id}'",
            "reversible": True,
        }

    def build_restore_plan(self, snapshot_id: str) -> Optional[Dict[str, Any]]:
        """Build a restore plan with diff preview."""
        if not self._time_travel:
            return None

        # Get diff
        diff_result = self._time_travel.diff_snapshot(snapshot_id)
        if not diff_result.get("ok"):
            return None

        diff = diff_result.get("diff", {})
        total_changes = diff_result.get("total_changes", 0)
        risk_level = diff_result.get("risk_level", "medium")

        steps = []

        # Step 1: Create safety backup
        steps.append({
            "tool": "time_travel.snapshot",
            "args": {"scope_type": "backup", "trigger": "restore_safety"},
            "description": "Create safety backup of current state",
            "risk": "SAFE",
        })

        # Step 2: Restore
        steps.append({
            "tool": "time_travel.restore",
            "args": {"snapshot_id": snapshot_id},
            "description": f"Restore {total_changes} changed file(s) from snapshot",
            "risk": risk_level.upper(),
        })

        return {
            "intent": "Restore from snapshot",
            "intent_class": "time_travel",
            "steps": steps,
            "summary": f"Restore from snapshot (label: {diff_result.get('label', 'unnamed')}). {total_changes} files changed.",
            "diff_preview": diff,
            "risk_level": risk_level,
            "reversible": True,
        }

    def get_ambient_snapshot_status(self) -> Optional[str]:
        """Get compact snapshot status for ambient bar."""
        if not self._time_travel:
            return None

        snapshots = self._time_travel.list_snapshots()
        if not snapshots:
            return None

        latest = snapshots[0]
        label = latest.get("label", "latest")
        return f"Last snapshot: {label}"
