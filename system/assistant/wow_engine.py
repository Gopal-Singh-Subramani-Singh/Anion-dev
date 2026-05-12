#!/usr/bin/env python3
"""
assistant/wow_engine.py — Phase H++: Forced Wow Moment Engine

Every session MUST have at least ONE moment where the user thinks:
  "wait… how did it know that?"

This engine synthesizes the single best "wow moment" per session from:
  1. Cross-session pattern recognition (you always do X before Y)
  2. Latent task detection (you keep returning to this but haven't resolved it)
  3. Perfect prediction timing (offering help exactly when frustration peaks)
  4. Environmental awareness (detecting build loops, stuck debugging, context drift)

Wow Moment Types:
  - "perfect_prediction"    → anticipated action matched what user did
  - "unexpected_insight"    → connected dots user didn't see
  - "memory_continuity"     → remembered something specific from days ago
  - "environmental_reading" → detected frustration/flow from system signals

HARD RULE: If no wow moment fires in first 5 minutes → force the best available.
HARD RULE: Generic observations are NOT wow moments.
"""

import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

logger = logging.getLogger("anion-wow-engine")


@dataclass
class WowMoment:
    """A single wow moment candidate."""
    kind: str               # perfect_prediction, unexpected_insight, memory_continuity, environmental_reading
    text: str               # user-facing text
    confidence: float       # 0.0-1.0
    surprise_factor: float  # 0.0-1.0, how unexpected this would feel to the user
    signals: List[str] = field(default_factory=list)  # contributing signals
    grounding: str = ""     # evidence summary
    timestamp: float = 0.0

    @property
    def wow_score(self) -> float:
        """Combined score: confidence × surprise weight."""
        return self.confidence * 0.5 + self.surprise_factor * 0.5

    def to_dict(self) -> Dict[str, Any]:
        return {
            "kind": self.kind,
            "text": self.text,
            "confidence": self.confidence,
            "surprise_factor": self.surprise_factor,
            "wow_score": round(self.wow_score, 3),
            "signals": self.signals,
            "grounding": self.grounding,
        }


# Forced wow deadline: if no wow moment fires naturally, force one
FORCED_WOW_DEADLINE_SEC = 300.0  # 5 minutes

# Minimum wow score to be considered genuine
MIN_WOW_SCORE = 0.5

# Banned wow texts — these are NOT surprising
BANNED_WOW_PATTERNS = frozenset({
    "you're in",
    "you have",
    "you can",
    "try using",
    "consider",
    "you might want to",
    "this is a",
})


class WowEngine:
    """Forced Wow Moment Engine.

    Guarantees at least one "how did it know?" moment per session.
    Integrates with InsightEngine, AnticipationEngine, and memory
    to produce the single best surprising observation.
    """

    def __init__(self):
        self._session_start: float = 0.0
        self._wow_delivered: bool = False
        self._wow_moment: Optional[WowMoment] = None
        self._candidates: List[WowMoment] = []
        self._forced: bool = False

    def on_session_start(self):
        """Reset for new session."""
        self._session_start = time.time()
        self._wow_delivered = False
        self._wow_moment = None
        self._candidates.clear()
        self._forced = False

    @property
    def delivered(self) -> bool:
        return self._wow_delivered

    @property
    def moment(self) -> Optional[WowMoment]:
        return self._wow_moment

    def evaluate(
        self,
        context: Dict[str, Any],
        memory: Dict[str, Any],
        continuity: Optional[Dict[str, Any]] = None,
        anticipation: Optional[Dict[str, Any]] = None,
        insight: Any = None,
    ) -> Optional[WowMoment]:
        """Evaluate for wow moment opportunities.

        Called periodically. Returns a WowMoment if one should be surfaced.
        Returns None if no wow is needed right now.
        """
        if self._wow_delivered:
            return None

        now = time.time()
        elapsed = now - self._session_start if self._session_start > 0 else 0

        # Generate candidates from all signals
        new_candidates = []
        new_candidates.extend(self._from_anticipation(context, memory, anticipation))
        new_candidates.extend(self._from_memory_continuity(context, memory, continuity))
        new_candidates.extend(self._from_environmental(context, memory, continuity))
        new_candidates.extend(self._from_pattern_recognition(context, memory, continuity))

        # Filter banned patterns
        for c in new_candidates:
            lower = c.text.lower()
            if not any(banned in lower for banned in BANNED_WOW_PATTERNS):
                self._candidates.append(c)

        # Check if any candidate is strong enough to surface naturally
        for c in self._candidates:
            if c.wow_score >= 0.7:
                return self._deliver(c, forced=False)

        # Force deadline: if 5 minutes passed and no wow, force the best
        if elapsed >= FORCED_WOW_DEADLINE_SEC and self._candidates:
            best = max(self._candidates, key=lambda c: c.wow_score)
            if best.wow_score >= MIN_WOW_SCORE:
                return self._deliver(best, forced=True)

        return None

    def force_best_available(self) -> Optional[WowMoment]:
        """Force the best available wow moment regardless of timing."""
        if self._wow_delivered:
            return None
        if self._candidates:
            best = max(self._candidates, key=lambda c: c.wow_score)
            if best.wow_score >= MIN_WOW_SCORE:
                return self._deliver(best, forced=True)
        return None

    def _deliver(self, moment: WowMoment, forced: bool) -> WowMoment:
        """Mark a wow moment as delivered."""
        moment.timestamp = time.time()
        self._wow_delivered = True
        self._wow_moment = moment
        self._forced = forced
        logger.info(
            "WOW moment delivered: kind=%s score=%.2f forced=%s text='%s'",
            moment.kind, moment.wow_score, forced, moment.text[:80],
        )
        return moment

    # ── Wow Source: Anticipation Match ────────────────────────────────────────

    def _from_anticipation(
        self,
        context: Dict,
        memory: Dict,
        anticipation: Optional[Dict],
    ) -> List[WowMoment]:
        """Perfect prediction: anticipation engine predicted correctly."""
        if not anticipation:
            return []

        confidence = anticipation.get("confidence", 0)
        if confidence < 0.75:
            return []

        kind = anticipation.get("prediction_kind", "")
        text = anticipation.get("user_facing_text", "")
        if not text:
            return []

        # High-confidence anticipation with specific context is a wow moment
        return [WowMoment(
            kind="perfect_prediction",
            text=text,
            confidence=confidence,
            surprise_factor=0.7 if confidence > 0.8 else 0.5,
            signals=[f"anticipation_{kind}"],
            grounding=anticipation.get("reason", ""),
        )]

    # ── Wow Source: Memory Continuity ─────────────────────────────────────────

    def _from_memory_continuity(
        self,
        context: Dict,
        memory: Dict,
        continuity: Optional[Dict],
    ) -> List[WowMoment]:
        """Cross-session memory: remembering specific details from past sessions."""
        results = []
        cont = continuity or {}

        last_summary = cont.get("last_session_summary", "")
        workspace = context.get("workspace", "")
        most_returned = context.get("most_returned_file", "")

        if not last_summary:
            return []

        # Detect: user returns to exact file they left unfinished
        if most_returned:
            short = os.path.basename(most_returned)
            if short.lower() in last_summary.lower():
                # Check for unfinished markers
                lines = last_summary.split("\n")
                for line in lines:
                    lower = line.lower()
                    if short.lower() in lower and any(
                        w in lower for w in ["error", "failing", "unfinish", "stuck"]
                    ):
                        clean = line.strip().lstrip("•- ").strip()
                        text = f"You left `{short}` in a broken state last session — {clean.rstrip('.')}."
                        results.append(WowMoment(
                            kind="memory_continuity",
                            text=text,
                            confidence=0.85,
                            surprise_factor=0.8,
                            signals=["file_match", "unfinished_marker", "cross_session"],
                            grounding=f"From last session summary: {clean}",
                        ))
                        return results

        # Detect: pattern from past sessions that applies now
        patterns = cont.get("patterns", [])
        for pattern in patterns[:3]:
            if workspace and workspace.lower() in pattern.lower():
                results.append(WowMoment(
                    kind="memory_continuity",
                    text=pattern.rstrip(".") + ".",
                    confidence=0.65,
                    surprise_factor=0.6,
                    signals=["pattern_match", "workspace_match"],
                    grounding=f"Pattern from history: {pattern}",
                ))
                break

        return results

    # ── Wow Source: Environmental Reading ─────────────────────────────────────

    def _from_environmental(
        self,
        context: Dict,
        memory: Dict,
        continuity: Optional[Dict],
    ) -> List[WowMoment]:
        """Environmental awareness: detecting system-level patterns."""
        results = []

        # Detect: user is stuck in debugging loop
        most_returned = context.get("most_returned_file", "")
        session_min = context.get("session_duration_minutes", 0)
        cpu = context.get("cpu_percent", 0)

        if most_returned and session_min >= 30:
            short = os.path.basename(most_returned)
            file_counts = context.get("file_access_counts", {})

            # Derive counts if needed
            if not file_counts:
                recent = context.get("recent_files", [])
                counts: Dict[str, int] = {}
                for f in recent:
                    path = f.get("path", f) if isinstance(f, dict) else str(f)
                    if path:
                        counts[path] = counts.get(path, 0) + 1
                file_counts = counts

            top_count = file_counts.get(most_returned, 0)
            if top_count >= 5:
                results.append(WowMoment(
                    kind="environmental_reading",
                    text=f"You've visited `{short}` {top_count} times in {session_min:.0f} minutes without resolving it. You might be circling the same issue.",
                    confidence=0.78,
                    surprise_factor=0.7,
                    signals=["repeated_file", "long_session", "no_resolution"],
                    grounding=f"File accessed {top_count}x in {session_min:.0f}min session",
                ))

        # Detect: build pressure that's NOT just random CPU
        if isinstance(cpu, (int, float)) and cpu > 75:
            active_app = (context.get("active_window") or "").lower()
            build_apps = {"terminal", "konsole", "alacritty", "kitty", "cargo", "make", "npm", "gcc"}
            if any(app in active_app for app in build_apps):
                results.append(WowMoment(
                    kind="environmental_reading",
                    text=f"This CPU spike ({cpu:.0f}%) correlates with your dev build, not random system load.",
                    confidence=0.8,
                    surprise_factor=0.6,
                    signals=["cpu_spike", "build_context"],
                    grounding=f"CPU {cpu:.0f}% + build tool active",
                ))

        return results

    # ── Wow Source: Pattern Recognition ───────────────────────────────────────

    def _from_pattern_recognition(
        self,
        context: Dict,
        memory: Dict,
        continuity: Optional[Dict],
    ) -> List[WowMoment]:
        """Cross-session pattern: detecting behavioral sequences."""
        results = []

        # Detect: context drift — user is spreading attention too thin
        switch_count = context.get("window_switch_count", 0)
        recent_files = context.get("recent_files", [])
        distinct_files = set()
        for f in recent_files:
            path = f.get("path", f) if isinstance(f, dict) else str(f)
            if path:
                distinct_files.add(path)

        if switch_count >= 8 and len(distinct_files) >= 5:
            results.append(WowMoment(
                kind="unexpected_insight",
                text=f"You've touched {len(distinct_files)} different files with {switch_count} window switches — this looks like exploration, not focused work.",
                confidence=0.72,
                surprise_factor=0.65,
                signals=["high_switching", "many_files", "no_focus"],
                grounding=f"{switch_count} switches across {len(distinct_files)} files",
            ))

        # Detect: session timing anomaly (working at unusual hours)
        import datetime
        now_hour = datetime.datetime.now().hour
        workspace_patterns = context.get("workspace_time_patterns", {})
        workspace = context.get("workspace", "")
        if workspace and workspace in workspace_patterns:
            usual_hours = workspace_patterns[workspace]
            if isinstance(usual_hours, list) and now_hour not in usual_hours and usual_hours:
                results.append(WowMoment(
                    kind="unexpected_insight",
                    text=f"You don't usually work in {workspace} at this hour. Late push?",
                    confidence=0.6,
                    surprise_factor=0.75,
                    signals=["unusual_timing", "workspace_pattern"],
                    grounding=f"Usual hours: {usual_hours}, current: {now_hour}",
                ))

        return results
