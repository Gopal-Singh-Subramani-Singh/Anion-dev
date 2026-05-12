#!/usr/bin/env python3
"""
assistant/trust_guard.py — Phase H++: Trust Protection Layer

From the user simulation:
  "One bad moment — hallucination, wrong suggestion, vague answer
   → trust drops fast"

This module wraps response output with trust-preserving guardrails:

1. Hallucination Detection — checks if response references things not in context
2. Vagueness Detection — catches generic filler that the Skeptic would punish
3. Uncertainty Enforcement — ensures "I don't know" when evidence is thin
4. Grounding Verification — confirms response references real system state

HARD RULE: It's better to say nothing than to say something wrong.
HARD RULE: Admitting uncertainty is TRUST-POSITIVE. The Skeptic respects honesty.
"""

import logging
import re
from typing import Any, Dict, List, Optional, Set

logger = logging.getLogger("anion-trust-guard")


# Phrases that indicate vagueness / generic AI filler
VAGUE_INDICATORS = [
    "you might want to",
    "consider checking",
    "it could be",
    "perhaps you should",
    "try looking at",
    "you may want to explore",
    "it seems like",
    "this could potentially",
    "you should probably",
    "i recommend trying",
    "generally speaking",
    "in general",
    "it's possible that",
    "you could try",
    "there might be",
]

# Phrases that are forbidden (from personality.py, reinforced here)
FORBIDDEN_PHRASES = [
    "certainly",
    "of course",
    "great question",
    "as an ai",
    "i'd be happy to",
    "absolutely",
    "sure thing",
    "let me help you with that",
    "i hope this helps",
]

# Phrases that indicate proper uncertainty admission (GOOD)
UNCERTAINTY_MARKERS = [
    "i'm not sure",
    "i don't see evidence",
    "i don't have enough context",
    "based on available data",
    "i can't confirm",
    "no matching records",
    "not enough information",
]


class TrustVerdict:
    """Result of trust analysis on a response."""

    def __init__(self):
        self.is_grounded: bool = True
        self.is_vague: bool = False
        self.has_hallucination_risk: bool = False
        self.admits_uncertainty: bool = False
        self.has_forbidden_phrases: bool = False
        self.trust_impact: float = 0.0  # positive = trust-building, negative = trust-damaging
        self.issues: List[str] = []
        self.vague_phrases_found: List[str] = []
        self.forbidden_found: List[str] = []

    def to_dict(self) -> Dict[str, Any]:
        return {
            "is_grounded": self.is_grounded,
            "is_vague": self.is_vague,
            "has_hallucination_risk": self.has_hallucination_risk,
            "admits_uncertainty": self.admits_uncertainty,
            "has_forbidden_phrases": self.has_forbidden_phrases,
            "trust_impact": round(self.trust_impact, 3),
            "issues": self.issues,
        }


class TrustGuard:
    """Trust Protection Layer.

    Analyzes responses before they reach the user to prevent trust-damaging
    moments. Can modify, suppress, or flag responses.

    Usage:
        guard = TrustGuard()
        verdict = guard.analyze(response_text, available_context)
        if verdict.has_hallucination_risk:
            response_text = guard.add_uncertainty_marker(response_text)
    """

    def __init__(self):
        self._context_entities: Set[str] = set()  # known real entities from context

    def update_context(self, context: Dict[str, Any]):
        """Update known entities from current system context.

        These are the real file names, app names, workspace names that
        the system actually has evidence for.
        """
        entities: Set[str] = set()

        # Files
        for key in ["most_returned_file", "active_file"]:
            val = context.get(key, "")
            if val:
                entities.add(val)
                # Also add basename
                if "/" in val:
                    entities.add(val.rsplit("/", 1)[-1])

        # Recent files
        for f in context.get("recent_files", []):
            path = f.get("path", f) if isinstance(f, dict) else str(f)
            if path:
                entities.add(path)
                if "/" in path:
                    entities.add(path.rsplit("/", 1)[-1])

        # Workspace
        ws = context.get("workspace", "")
        if ws:
            entities.add(ws)

        # Active window
        win = context.get("active_window", "")
        if win:
            entities.add(win)

        title = context.get("active_window_title", "")
        if title:
            entities.add(title)

        self._context_entities = entities

    def analyze(
        self,
        response: str,
        context: Optional[Dict[str, Any]] = None,
        user_query: str = "",
    ) -> TrustVerdict:
        """Analyze a response for trust-impacting issues.

        Args:
            response: The response text to analyze
            context: Current system context (for grounding check)
            user_query: The original user query (for relevance check)

        Returns:
            TrustVerdict with analysis results
        """
        verdict = TrustVerdict()
        lower = response.lower()

        if context:
            self.update_context(context)

        # Check 1: Vagueness detection
        vague_found = []
        for phrase in VAGUE_INDICATORS:
            if phrase in lower:
                vague_found.append(phrase)
        if len(vague_found) >= 2:  # Multiple vague phrases = clearly vague
            verdict.is_vague = True
            verdict.vague_phrases_found = vague_found
            verdict.trust_impact -= 0.15
            verdict.issues.append(f"Response contains {len(vague_found)} vague phrases")

        # Check 2: Forbidden phrases
        forbidden_found = []
        for phrase in FORBIDDEN_PHRASES:
            if phrase in lower:
                forbidden_found.append(phrase)
        if forbidden_found:
            verdict.has_forbidden_phrases = True
            verdict.forbidden_found = forbidden_found
            verdict.trust_impact -= 0.05
            verdict.issues.append(f"Contains forbidden phrases: {', '.join(forbidden_found)}")

        # Check 3: Uncertainty admission (GOOD for trust)
        for marker in UNCERTAINTY_MARKERS:
            if marker in lower:
                verdict.admits_uncertainty = True
                verdict.trust_impact += 0.1
                break

        # Check 4: Hallucination risk — file names not in context
        if self._context_entities:
            hallucination_risk = self._check_file_references(response)
            if hallucination_risk:
                verdict.has_hallucination_risk = True
                verdict.is_grounded = False
                verdict.trust_impact -= 0.35
                verdict.issues.extend(hallucination_risk)

        # Check 5: Grounding — does the response reference real entities?
        if self._context_entities and not verdict.admits_uncertainty:
            references_real = False
            for entity in self._context_entities:
                if entity.lower() in lower:
                    references_real = True
                    break
            if references_real:
                verdict.is_grounded = True
                verdict.trust_impact += 0.1
            else:
                # Not necessarily bad — depends on the query
                if user_query and any(
                    kw in user_query.lower()
                    for kw in ["file", "what", "show", "which", "where", "log", "change"]
                ):
                    # Query expects specific context but response doesn't reference any
                    verdict.is_grounded = False
                    verdict.trust_impact -= 0.1
                    verdict.issues.append("Response doesn't reference any known context entities")

        # Check 6: Empty or near-empty response
        if len(response.strip()) < 10:
            verdict.is_grounded = False
            verdict.trust_impact -= 0.2
            verdict.issues.append("Response too short to be useful")

        return verdict

    def add_uncertainty_marker(self, response: str, reason: str = "") -> str:
        """Prepend an uncertainty marker to a response.

        Used when hallucination risk is detected.
        """
        prefix = "I'm not sure about this"
        if reason:
            prefix += f" ({reason})"
        return f"{prefix}, but: {response}"

    def suggest_suppression(self, verdict: TrustVerdict) -> bool:
        """Whether the response should be suppressed entirely.

        Returns True if the response would damage trust more than help.
        """
        if verdict.has_hallucination_risk and verdict.is_vague:
            return True  # Vague AND potentially hallucinated → suppress
        if verdict.trust_impact < -0.4:
            return True  # Severe trust damage
        return False

    def clean_response(self, response: str) -> str:
        """Remove forbidden phrases from a response.

        Light touch — just removes the most egregious filler.
        """
        cleaned = response
        for phrase in FORBIDDEN_PHRASES:
            # Case-insensitive replacement
            pattern = re.compile(re.escape(phrase), re.IGNORECASE)
            cleaned = pattern.sub("", cleaned)

        # Clean up double spaces/periods
        cleaned = re.sub(r"\s{2,}", " ", cleaned)
        cleaned = re.sub(r"\.\s*\.", ".", cleaned)
        return cleaned.strip()

    # ── Internal ─────────────────────────────────────────────────────────────

    def _check_file_references(self, response: str) -> List[str]:
        """Check if response mentions file paths/names not in context."""
        issues = []

        # Find file-like references in response: backtick-wrapped or path-like
        # Pattern: `filename.ext` or /path/to/file
        backtick_files = re.findall(r"`([^`]+\.\w{1,5})`", response)
        path_files = re.findall(r"(?:^|\s)(/[\w/.-]+\.\w{1,5})\b", response)

        all_referenced = set(backtick_files + path_files)
        if not all_referenced:
            return []

        known_lower = {e.lower() for e in self._context_entities}

        for ref in all_referenced:
            ref_lower = ref.lower()
            basename = ref.rsplit("/", 1)[-1].lower() if "/" in ref else ref_lower

            # Check if this file is known
            if ref_lower not in known_lower and basename not in known_lower:
                # This file reference doesn't match anything in context
                issues.append(f"References unknown file: {ref}")

        return issues
