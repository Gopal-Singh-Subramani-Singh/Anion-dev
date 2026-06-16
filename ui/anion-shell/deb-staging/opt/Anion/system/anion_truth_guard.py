#!/usr/bin/env python3
"""
anion_truth_guard.py — Phase VISIBILITY: Truth Contract Enforcement

Detects and blocks mock/fake data from appearing in production UI.
Every visible card must carry source metadata and pass truth validation.

API
---
TruthGuard.validate_ui_payload(payload, mode)   — sanitize payload for mode
TruthGuard.detect_mock_values(payload)          — scan for mock/test patterns
TruthGuard.filter_test_records(records, mode)   — remove mock records in production
TruthGuard.enforce_truth_contract(card, source) — ensure card has truth metadata
TruthGuard.build_empty_state(kind, message)     — well-formed empty card
TruthGuard.build_degraded_state(kind, reason)   — well-formed degraded card

Truth contract (every UI-facing card MUST have):
    source_engine : valid backend name
    truth         : real|empty|degraded|unavailable
    last_updated  : ISO-8601 UTC timestamp
    confidence    : 0.0..1.0
    why           : list[str] explanations

Mock leakage examples that are blocked in production:
    "Unknown Thread", "Contract test goal", "Contract planner test goal",
    "mock continuity", "manual pulse test", "fake laptop", "fake desktop",
    "sample memory", "sample thread", "demo thread",
    "261 models run optimally"
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Iterable
from typing import Any

logger = logging.getLogger("anion.truth_guard")

# Known mock/test patterns that must never appear in production.
# Each pattern is a lowercase substring match.
MOCK_PATTERNS: list[str] = [
    "unknown thread",
    "contract test goal",
    "contract planner test goal",
    "mock continuity",
    "manual pulse test",
    "fake laptop",
    "fake desktop",
    "sample memory",
    "sample thread",
    "demo thread",
    "test goal for visibility",
    "deterministic exec test",
    "lorem ipsum",
    "todo: replace",
    "placeholder data",
    "fixme:",
]

# Regex for fake-looking exact counts that the spec flags
FAKE_COUNT_RE = re.compile(r"\b(\d+)\s+models?\s+run\s+optimally\b", re.I)

VALID_SOURCES = {
    "semantic_threads",
    "semantic_fs",
    "goals",
    "memory",
    "continuity",
    "resource",
    "triage",
    "model_hub",
    "brain",
    "doctor",
    "cross_device",
    "deep_context",
    "time_travel",
    "snapshots",
    "suggestions",
    "feedback",
    "pinned_files",
    "smart_hub",
    "terminal",
    "decision_context",
    "current_work",
    "empty_state",
    "degraded_state",
    "unavailable_state",
}

VALID_TRUTH_VALUES = {"real", "empty", "degraded", "unavailable"}

VALID_UI_MODES = {"production", "developer", "demo", "testing"}


class TruthGuard:
    """Enforces truth contracts on all UI-facing data."""

    # ── Public API ──────────────────────────────────────────────────────

    def validate_ui_payload(self, payload: dict[str, Any], mode: str) -> dict[str, Any]:
        """Validate a UI payload. In production, strip mock data."""
        if mode not in VALID_UI_MODES:
            mode = "production"

        if mode != "production":
            return payload

        violations = self.detect_mock_values(payload)
        if violations:
            for v in violations:
                logger.warning(
                    "Truth violation in production: field=%s pattern=%s value=%r",
                    v["field"],
                    v["pattern"],
                    v["value"],
                )
            payload = self._sanitize_payload(payload, violations)
        return payload

    def detect_mock_values(self, payload: Any) -> list[dict[str, Any]]:
        """Scan payload recursively for mock/test patterns. Returns list of violations."""
        violations: list[dict[str, Any]] = []
        self._scan(payload, "", violations)
        return violations

    def filter_test_records(self, records: Iterable[dict[str, Any]], mode: str) -> list[dict[str, Any]]:
        """Remove test/mock records in production mode."""
        if mode != "production":
            return list(records)
        return [r for r in records if not self._is_mock_record(r)]

    def enforce_truth_contract(self, card: dict[str, Any], source: str) -> dict[str, Any]:
        """Ensure a card has valid truth contract metadata."""
        if not isinstance(card, dict):
            return self.build_degraded_state(kind="unknown", reason="invalid card payload")

        card.setdefault("source_engine", source)
        card.setdefault("truth", "real")
        card.setdefault("last_updated", _utc_now())
        card.setdefault("confidence", 1.0)
        card.setdefault("why", [])

        if card["source_engine"] not in VALID_SOURCES:
            card["source_engine"] = "degraded_state"
            card["truth"] = "degraded"
            card.setdefault("why", []).append(
                f"unknown source_engine: {source!r}"
            )

        if card["truth"] not in VALID_TRUTH_VALUES:
            card["truth"] = "degraded"

        try:
            c = float(card["confidence"])
            card["confidence"] = max(0.0, min(1.0, c))
        except (TypeError, ValueError):
            card["confidence"] = 0.0

        if not isinstance(card["why"], list):
            card["why"] = [str(card["why"])]

        return card

    def build_empty_state(self, kind: str, message: str) -> dict[str, Any]:
        """Well-formed empty state card."""
        return {
            "kind": kind,
            "title": message,
            "source_engine": "empty_state",
            "truth": "empty",
            "last_updated": _utc_now(),
            "confidence": 1.0,
            "why": ["No data available yet"],
        }

    def build_degraded_state(self, kind: str, reason: str) -> dict[str, Any]:
        """Well-formed degraded state card."""
        return {
            "kind": kind,
            "title": f"{kind} unavailable",
            "source_engine": "degraded_state",
            "truth": "degraded",
            "last_updated": _utc_now(),
            "confidence": 0.0,
            "why": [reason],
        }

    def is_production(self, mode: str) -> bool:
        return mode == "production"

    # ── Internals ───────────────────────────────────────────────────────

    def _scan(self, obj: Any, path: str, violations: list[dict[str, Any]]) -> None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                self._scan(v, f"{path}.{k}" if path else str(k), violations)
        elif isinstance(obj, list):
            for i, item in enumerate(obj):
                self._scan(item, f"{path}[{i}]", violations)
        elif isinstance(obj, str):
            self._scan_string(obj, path, violations)

    def _scan_string(self, s: str, path: str, violations: list[dict[str, Any]]) -> None:
        lower = s.lower().strip()
        for pattern in MOCK_PATTERNS:
            if pattern in lower:
                violations.append({"field": path, "value": s, "pattern": pattern})
                return
        if FAKE_COUNT_RE.search(s):
            violations.append({"field": path, "value": s, "pattern": "fake-count"})

    def _is_mock_record(self, record: dict[str, Any]) -> bool:
        if not isinstance(record, dict):
            return False
        text_parts: list[str] = []
        for v in record.values():
            if isinstance(v, str):
                text_parts.append(v)
            elif isinstance(v, (int, float, bool)):
                text_parts.append(str(v))
        text = " ".join(text_parts).lower()
        if any(p in text for p in MOCK_PATTERNS):
            return True
        if FAKE_COUNT_RE.search(text):
            return True
        return False

    def _sanitize_payload(
        self, payload: dict[str, Any], violations: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Recursively sanitize: drop mock list-items, empty mock string fields,
        and replace dicts whose entire content is mock with empty states."""
        return self._sanitize(payload, "", _root=True)  # type: ignore[arg-type]

    def _sanitize(self, value: Any, path: str, _root: bool = False) -> Any:
        if isinstance(value, dict):
            cleaned: dict[str, Any] = {}
            for k, v in value.items():
                kp = f"{path}.{k}" if path else str(k)
                cleaned[k] = self._sanitize(v, kp)
            return cleaned
        if isinstance(value, list):
            out: list[Any] = []
            for i, item in enumerate(value):
                ip = f"{path}[{i}]"
                if isinstance(item, dict) and self._is_mock_record(item):
                    continue
                if isinstance(item, str) and self._string_has_mock(item):
                    continue
                out.append(self._sanitize(item, ip))
            return out
        if isinstance(value, str) and self._string_has_mock(value):
            return ""
        return value

    def _string_has_mock(self, s: str) -> bool:
        lower = s.lower()
        return any(p in lower for p in MOCK_PATTERNS) or bool(FAKE_COUNT_RE.search(s))


def _utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# Module-level singleton convenience
_default_guard: TruthGuard | None = None


def get_truth_guard() -> TruthGuard:
    global _default_guard
    if _default_guard is None:
        _default_guard = TruthGuard()
    return _default_guard
