#!/usr/bin/env python3
"""
assistant/triage_suggestions.py — Phase K: Triage Assistant Integration

Generates high-signal triage suggestions for the assistant:
  - Review duplicate files
  - Clean stale downloads
  - Organize misplaced files
  - Snapshot before cleanup
"""

import logging
import os
from typing import Any, Dict, List, Optional

logger = logging.getLogger("anion-triage-suggestions")


class TriageSuggestionEngine:
    """Generate triage-related suggestions for the assistant and ambient bar."""

    def __init__(self, event_logger=None):
        self._event_logger = event_logger

    def generate_triage_suggestions(self, context: Dict, memory: Dict) -> List[Dict]:
        """Generate Phase K triage suggestions based on context."""
        suggestions = []

        # Check for triage data in context
        triage_data = context.get("triage", {})

        dup_count = triage_data.get("duplicate_groups", 0)
        if dup_count > 0:
            total_files = triage_data.get("duplicate_files", dup_count * 2)
            suggestions.append({
                "label": f"Review {total_files} duplicate files",
                "action_type": "prefill",
                "payload": "find duplicates",
                "confidence": 0.85,
                "source": "triage_duplicates",
                "category": "triage",
            })

        stale_count = triage_data.get("stale_downloads", 0)
        if stale_count > 0:
            suggestions.append({
                "label": f"Review {stale_count} stale downloads",
                "action_type": "prefill",
                "payload": "clean downloads",
                "confidence": 0.75,
                "source": "triage_stale",
                "category": "triage",
            })

        misplaced_count = triage_data.get("misplaced_files", 0)
        if misplaced_count > 0:
            suggestions.append({
                "label": f"Organize {misplaced_count} misplaced files",
                "action_type": "prefill",
                "payload": "organize files",
                "confidence": 0.70,
                "source": "triage_misplaced",
                "category": "triage",
            })

        return suggestions

    def get_ambient_triage_status(self, context: Dict) -> Optional[str]:
        """Get a compact status for the ambient bar."""
        triage_data = context.get("triage", {})
        total = (
            triage_data.get("duplicate_groups", 0) +
            triage_data.get("stale_downloads", 0) +
            triage_data.get("misplaced_files", 0)
        )
        if total > 0:
            return f"Cleanup opportunity: {total} items"
        return None
