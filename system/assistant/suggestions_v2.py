#!/usr/bin/env python3
"""
assistant/suggestions_v2.py — Phase H++: Suggestion Engine v2 (COMPLETE REWRITE)

Goal: Suggestions must feel like "exactly what I needed"

Pipeline:
  insight → anticipation → memory → context → score → output

Scoring Formula:
  score = relevance * 0.4 + recency * 0.2 + repetition * 0.2 + anticipation_confidence * 0.2

Output Rules:
  - Only 1 suggestion visible at a time
  - Must be actionable
  - Must be grounded

BANNED Suggestions:
  - "Summarize file"
  - "Check system"
  - "Explore features"

GOOD Suggestions:
  - "Continue auth debugging"
  - "Trace failing test path"
  - "Review changes in main.py"

Suppression:
  if typing or flow_state or score < 0.6:
      return None
"""

import logging
import os
import time
from dataclasses import dataclass
from typing import Any, Optional

logger = logging.getLogger("anion-suggestions-v2")


# ── ai_policy migration ──
# When two or more candidate suggestions land within RANKING_AMBIGUITY
# of each other on score, ask ai_policy.decide() to pick the most
# context-relevant one. The deterministic max(score) rule remains the
# authoritative fallback for clear winners and for every failure mode
# of the policy call (no model, timeout, hallucination, raise).
# Set ANION_SUGGESTIONS_V2_RANKING_AMBIGUITY=0 to disable the AI tier
# entirely; set it to a value >=1 to always invoke the policy.

try:
    from ai_policy import decide as _ai_policy_decide  # noqa: F401
except Exception:  # pragma: no cover — defensive
    _ai_policy_decide = None  # type: ignore

try:
    RANKING_AMBIGUITY = float(
        os.environ.get("ANION_SUGGESTIONS_V2_RANKING_AMBIGUITY", "0.05")
    )
except Exception:
    RANKING_AMBIGUITY = 0.05


# Banned generic labels
BANNED_LABELS = frozenset({
    "summarize file",
    "check system",
    "explore features",
    "try a feature",
    "check settings",
    "view help",
    "open settings",
})

# Minimum score to surface a suggestion
MIN_SCORE = 0.6

# Debounce between suggestions
SUGGESTION_COOLDOWN_SEC = 15.0


@dataclass
class SuggestionV2:
    """A scored, actionable suggestion chip."""
    label: str
    action_type: str       # prefill, command, focus_file, resume_context
    payload: str
    score: float           # composite score 0.0-1.0
    source: str = ""       # which pipeline stage produced it
    grounding: str = ""    # evidence summary

    # Scoring breakdown
    relevance: float = 0.0
    recency: float = 0.0
    repetition: float = 0.0
    anticipation_boost: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "action_type": self.action_type,
            "payload": self.payload,
            "score": self.score,
            "source": self.source,
            "grounding": self.grounding,
        }


class SuggestionEngineV2:
    """Phase H++ Suggestion Engine: high-signal, scored, grounded.

    Only surfaces suggestions that pass the scoring threshold.
    Suppresses during typing, flow states, or when confidence is low.
    """

    def __init__(self):
        self._last_time: float = 0.0
        self._last_label: str = ""
        self._dismissed: set = set()
        self._shown_count: int = 0

    def generate(
        self,
        context: dict[str, Any],
        memory: dict[str, Any],
        insight: Any = None,
        anticipation: dict | None = None,
        flow_state: str = "active",
        is_typing: bool = False,
        activations: list | None = None,
    ) -> SuggestionV2 | None:
        """Generate the single best suggestion or None.

        Pipeline: activation → insight → anticipation → memory → context → score → output

        Suppression:
          - typing active → return None
          - flow state strong → return None
          - score < 0.6 → return None
        """
        # Hard suppression checks
        if is_typing:
            return None
        if flow_state in ("focused", "strong"):
            return None

        now = time.time()
        if (now - self._last_time) < SUGGESTION_COOLDOWN_SEC:
            return None

        # Generate candidates from all sources
        candidates: list[SuggestionV2] = []

        # Source 0 (Phase R): Activation-driven suggestions — highest priority
        candidates.extend(self._from_activation(context, memory, activations))

        # Source 1: Insight-driven suggestions
        candidates.extend(self._from_insight(context, memory, insight))

        # Source 2: Anticipation-driven suggestions
        candidates.extend(self._from_anticipation(context, memory, anticipation))

        # Source 3: Context-driven suggestions
        candidates.extend(self._from_context(context, memory))

        # Source 4: Memory-driven suggestions
        candidates.extend(self._from_memory(context, memory))

        # Filter banned and dismissed
        candidates = [
            c for c in candidates
            if c.label.lower() not in BANNED_LABELS
            and c.label not in self._dismissed
        ]

        if not candidates:
            return None

        # Score all candidates
        for c in candidates:
            c.score = self._compute_score(c, anticipation)

        # Filter by minimum score
        candidates = [c for c in candidates if c.score >= MIN_SCORE]

        if not candidates:
            return None

        # Pick best — rule layer with optional ai_policy tie-break.
        best = self._pick_best(candidates, context, memory, anticipation)

        # Don't repeat same suggestion consecutively
        if best and best.label == self._last_label:
            others = [c for c in candidates if c.label != best.label]
            best = self._pick_best(others, context, memory, anticipation) if others else None

        if not best or best.score < MIN_SCORE:
            return None

        self._last_time = now
        self._last_label = best.label
        self._shown_count += 1
        return best

    def dismiss(self, label: str):
        """Dismiss a suggestion so it won't be shown again."""
        self._dismissed.add(label)

    def reset_dismissed(self):
        """Reset dismissed suggestions."""
        self._dismissed.clear()

    @property
    def shown_count(self) -> int:
        return self._shown_count

    # ── Selection: rule layer with optional ai_policy tie-break ─────────────

    def _pick_best(
        self,
        candidates: list["SuggestionV2"],
        context: dict,
        memory: dict,
        anticipation: dict | None = None,
    ) -> Optional["SuggestionV2"]:
        """Return the best candidate from ``candidates``.

        Two paths:

        1. **Rule (default).** If the top-scored candidate dominates by
           more than ``RANKING_AMBIGUITY`` over every other, return it.
           Same behaviour as the legacy ``max(score)`` had, just made
           explicit on the contested set.

        2. **ai_policy tie-break.** When two or more candidates are
           within ``RANKING_AMBIGUITY`` of the top, ask
           ``ai_policy.decide()`` which is most relevant to the current
           context. Bounded by a small timeout. The rule pick is the
           fallback for every failure mode (no model, timeout, bad
           output, raise). The returned chip is tagged with
           ``:llm`` / ``:cache`` / ``:fallback`` appended to its
           ``source`` so callers can audit how the pick was made.

        Never raises. Returns the rule pick on any failure.
        """
        if not candidates:
            return None
        if len(candidates) == 1:
            return candidates[0]

        # Sort candidates by score descending; rule pick is candidates[0].
        ordered = sorted(candidates, key=lambda c: c.score, reverse=True)
        rule_pick = ordered[0]

        # Disable: AMBIGUITY <= 0 means "always rule".
        if RANKING_AMBIGUITY <= 0 or _ai_policy_decide is None:
            return rule_pick

        # Identify the contested set (within AMBIGUITY of the top).
        top_score = rule_pick.score
        contested = [c for c in ordered if (top_score - c.score) <= RANKING_AMBIGUITY]

        # Clear winner: top dominates by more than AMBIGUITY.
        if len(contested) <= 1:
            return rule_pick

        labels = [c.label for c in contested]
        ws = (context or {}).get("workspace") or ""
        active = (context or {}).get("active_window_title", "") or ""
        cache_key = (
            "suggestions_v2:"
            + "|".join(sorted(labels))
            + f"|ws={ws}|af={active[:40]}"
        )

        situation = self._format_situation(context, memory, contested, anticipation)
        # Hint each option with its grounding/source so the model has
        # signal to pick from. Short on purpose to keep prompts cheap.
        hints = {
            c.label: ((c.grounding or c.source or "")[:160]) for c in contested
        }

        try:
            d = _ai_policy_decide(
                situation=situation,
                options=labels,
                fallback=lambda: (
                    rule_pick.label,
                    f"rule fallback (max score={rule_pick.score:.2f})",
                ),
                hints=hints,
                cache_key=cache_key,
                ttl=60.0,
                timeout=2.5,
            )
        except Exception:
            return rule_pick

        # Resolve the chosen label back to its candidate.
        for c in contested:
            if c.label == d.chosen:
                # Tag the source so callers can audit the pick.
                tagged_source = f"{c.source}:{d.source}" if c.source else d.source
                return SuggestionV2(
                    label=c.label,
                    action_type=c.action_type,
                    payload=c.payload,
                    score=c.score,
                    source=tagged_source,
                    grounding=c.grounding,
                    relevance=c.relevance,
                    recency=c.recency,
                    repetition=c.repetition,
                    anticipation_boost=c.anticipation_boost,
                )

        # Fallback returned something not in `contested`: prefer rule pick.
        return rule_pick

    @staticmethod
    def _format_situation(
        context: dict,
        memory: dict,
        contested: list["SuggestionV2"],
        anticipation: dict | None = None,
    ) -> str:
        """Build a small, deterministic situation string for ai_policy.

        Kept short on purpose — the model only needs enough signal to
        pick among labels, not a full session dump.
        """
        ctx = context or {}
        bits: list[str] = []
        ws = ctx.get("workspace") or ctx.get("workspace_name", "")
        if ws:
            bits.append(f"workspace={ws}")
        sm = ctx.get("session_duration_minutes")
        if sm is not None:
            bits.append(f"session_min={int(sm)}")
        tod = ctx.get("time_of_day")
        if tod:
            bits.append(f"tod={tod}")
        af = ctx.get("active_window_title")
        if af:
            bits.append(f"active={af[:40]}")
        if anticipation:
            kind = anticipation.get("prediction_kind")
            if kind:
                bits.append(f"anticipation={kind}")

        ctx_line = ", ".join(bits) if bits else "(no context)"

        candidates_line = "; ".join(
            f"{c.label} (score={c.score:.2f}, src={c.source})"
            for c in contested
        )

        return (
            "Pick the suggestion most relevant to the user's current "
            "context. Context: " + ctx_line + ". Candidates: " + candidates_line
        )

    # ── Scoring ─────────────────────────────────────────────────────────────

    def _compute_score(
        self,
        candidate: SuggestionV2,
        anticipation: dict | None = None,
    ) -> float:
        """Compute composite score:
        score = relevance * 0.4 + recency * 0.2 + repetition * 0.2 + anticipation_confidence * 0.2
        """
        relevance = candidate.relevance
        recency = candidate.recency
        repetition = candidate.repetition
        antic_confidence = 0.0

        if anticipation:
            antic_confidence = anticipation.get("confidence", 0.0)
            candidate.anticipation_boost = antic_confidence

        score = (
            relevance * 0.4 +
            recency * 0.2 +
            repetition * 0.2 +
            antic_confidence * 0.2
        )

        # 8.2 Suggestions Engine: Boost cross-device threads (+0.3)
        if "cross_device" in candidate.source:
            score += 0.3

        return min(1.0, max(0.0, score))

    # ── Source: Insight ──────────────────────────────────────────────────────

    def _from_insight(
        self,
        context: dict,
        memory: dict,
        insight: Any,
    ) -> list[SuggestionV2]:
        """Generate suggestions from insight engine output."""
        if not insight or not hasattr(insight, "kind"):
            return []

        results = []

        if insight.kind == "stuck_debugging":
            most_returned = context.get("most_returned_file", "")
            short = os.path.basename(most_returned) if most_returned else "the file"
            results.append(SuggestionV2(
                label=f"Continue debugging `{short}`",
                action_type="prefill",
                payload=f"Help me debug `{short}` — I've been stuck on it",
                score=0.0,
                source="insight_stuck",
                grounding=insight.text,
                relevance=0.9,
                recency=0.7,
                repetition=0.8,
            ))

        elif insight.kind == "build_pressure":
            results.append(SuggestionV2(
                label="Check what's consuming CPU",
                action_type="prefill",
                payload="What process is consuming CPU right now?",
                score=0.0,
                source="insight_build",
                grounding=insight.text,
                relevance=0.85,
                recency=0.9,
                repetition=0.3,
            ))

        elif insight.kind == "context_switching":
            results.append(SuggestionV2(
                label="Enter focus mode",
                action_type="command",
                payload="enter focus mode",
                score=0.0,
                source="insight_switching",
                grounding=insight.text,
                relevance=0.75,
                recency=0.8,
                repetition=0.5,
            ))

        elif insight.kind == "resume_ready":
            workspace = context.get("workspace", "")
            label = f"Resume {workspace} work" if workspace else "Resume last task"
            results.append(SuggestionV2(
                label=label,
                action_type="prefill",
                payload=f"Resume my work in {workspace}" if workspace else "Resume my previous task",
                score=0.0,
                source="insight_resume",
                grounding=insight.text,
                relevance=0.9,
                recency=0.8,
                repetition=0.6,
            ))

        return results

    # ── Source: Anticipation ─────────────────────────────────────────────────

    def _from_anticipation(
        self,
        context: dict,
        memory: dict,
        anticipation: dict | None,
    ) -> list[SuggestionV2]:
        """Generate suggestions from anticipation engine predictions."""
        if not anticipation:
            return []

        confidence = anticipation.get("confidence", 0.0)
        if confidence < 0.65:  # Hard rule from spec
            return []

        label = anticipation.get("suggestion_label", "")
        if not label:
            return []

        kind = anticipation.get("prediction_kind", "")

        return [SuggestionV2(
            label=label,
            action_type="prefill",
            payload=anticipation.get("user_facing_text", label),
            score=0.0,
            source=f"anticipation_{kind}",
            grounding=anticipation.get("reason", ""),
            relevance=confidence,
            recency=0.7,
            repetition=0.5,
        )]

    # ── Source: Context ──────────────────────────────────────────────────────

    def _from_context(
        self,
        context: dict,
        memory: dict,
    ) -> list[SuggestionV2]:
        """Generate suggestions from current system context."""
        results = []

        # Repeated file — strong signal
        most_returned = context.get("most_returned_file", "")
        if most_returned:
            short = os.path.basename(most_returned)
            session_min = context.get("session_duration_minutes", 0)
            if session_min >= 15:
                results.append(SuggestionV2(
                    label=f"Review changes in `{short}`",
                    action_type="prefill",
                    payload=f"Show me what changed recently in {most_returned}",
                    score=0.0,
                    source="context_repeated_file",
                    grounding=f"Accessed {short} repeatedly over {session_min:.0f}min session",
                    relevance=0.75,
                    recency=0.8,
                    repetition=0.9,
                ))

        # High CPU
        cpu = context.get("cpu_percent", 0)
        if isinstance(cpu, (int, float)) and cpu > 80:
            results.append(SuggestionV2(
                label="Investigate high CPU usage",
                action_type="prefill",
                payload="What's driving the CPU spike right now?",
                score=0.0,
                source="context_cpu",
                grounding=f"CPU at {cpu:.0f}%",
                relevance=0.8,
                recency=0.9,
                repetition=0.2,
            ))

        return results

    # ── Source: Memory ───────────────────────────────────────────────────────

    def _from_memory(
        self,
        context: dict,
        memory: dict,
    ) -> list[SuggestionV2]:
        """Generate suggestions from cross-session memory."""
        results = []

        # Continue unfinished work
        continuity = memory.get("continuity_context") or {}
        last_summary = continuity.get("last_session_summary", "")
        if last_summary:
            for line in last_summary.split("\n"):
                lower = line.lower()
                if any(w in lower for w in ["unfinish", "error", "failing", "stuck"]):
                    work = line.strip().lstrip("•- ").strip()
                    if work:
                        results.append(SuggestionV2(
                            label="Continue unfinished work",
                            action_type="prefill",
                            payload=f"Help me finish: {work}",
                            score=0.0,
                            source="memory_unfinished",
                            grounding=f"From last session: {work}",
                            relevance=0.85,
                            recency=0.6,
                            repetition=0.7,
                        ))
                        break

        # Workspace match — early session
        workspace = context.get("workspace", "")
        session_min = context.get("session_duration_minutes", 0)
        if workspace and session_min < 5 and last_summary:
            results.append(SuggestionV2(
                label=f"Recap {workspace} session",
                action_type="prefill",
                payload=f"What happened in my last {workspace} session?",
                score=0.0,
                source="memory_recap",
                grounding="Workspace match at session start",
                relevance=0.65,
                recency=0.9,
                repetition=0.4,
            ))

        return results

    # ── Source: Activation (Phase R) ─────────────────────────────────────────

    def _from_activation(
        self,
        context: dict,
        memory: dict,
        activations: list | None = None,
    ) -> list[SuggestionV2]:
        """Phase R: Generate suggestions from active feature activations.

        Activation-driven suggestions are the highest-signal suggestions.
        They only fire when the activation engine has identified a meaningful
        moment (debug_flow, stuck, resume, terminal, memory_inline).
        """
        if not activations:
            return []

        results = []

        for activation in activations:
            feature = activation.feature if hasattr(activation, "feature") else activation.get("active_feature", "")
            confidence = activation.confidence if hasattr(activation, "confidence") else activation.get("confidence", 0)
            payload = activation.payload if hasattr(activation, "payload") else activation.get("payload", {})

            if feature == "resume":
                workspace = payload.get("workspace", "")
                label = "Continue your last task" if not workspace else f"Resume {workspace} work"
                results.append(SuggestionV2(
                    label=label,
                    action_type="prefill",
                    payload="Resume my work" + (f" in {workspace}" if workspace else ""),
                    score=0.0,
                    source="activation_resume",
                    grounding=activation.trigger if hasattr(activation, "trigger") else "activation",
                    relevance=confidence,
                    recency=0.9,
                    repetition=0.7,
                ))

            elif feature == "stuck":
                results.append(SuggestionV2(
                    label="Trace where it's failing",
                    action_type="prefill",
                    payload="Help me figure out where I'm stuck",
                    score=0.0,
                    source="activation_stuck",
                    grounding=activation.trigger if hasattr(activation, "trigger") else "activation",
                    relevance=confidence,
                    recency=0.8,
                    repetition=0.6,
                ))

            elif feature == "debug_flow":
                file_short = payload.get("file_short", "the file")
                results.append(SuggestionV2(
                    label=f"Inspect recent changes in `{file_short}`",
                    action_type="prefill",
                    payload=f"Help me debug `{file_short}` — show recent changes",
                    score=0.0,
                    source="activation_debug",
                    grounding=activation.trigger if hasattr(activation, "trigger") else "activation",
                    relevance=confidence,
                    recency=0.85,
                    repetition=0.8,
                ))

            elif feature == "terminal":
                code_files = payload.get("code_files", [])
                files_str = ", ".join(code_files[:2]) if code_files else "your code"
                results.append(SuggestionV2(
                    label="Run tests in terminal?",
                    action_type="command",
                    payload=f"Run tests for {files_str}",
                    score=0.0,
                    source="activation_terminal",
                    grounding=activation.trigger if hasattr(activation, "trigger") else "activation",
                    relevance=confidence,
                    recency=0.7,
                    repetition=0.65,
                ))

            elif feature == "memory_inline":
                message = payload.get("message", "You hit this before")
                results.append(SuggestionV2(
                    label="You hit this yesterday too",
                    action_type="prefill",
                    payload=message,
                    score=0.0,
                    source="activation_memory",
                    grounding=activation.trigger if hasattr(activation, "trigger") else "activation",
                    relevance=confidence,
                    recency=0.75,
                    repetition=0.8,
                ))

            elif feature == "cross_device":
                other_device = payload.get("other_device", "your other device")
                file_name = payload.get("file", "this file")
                results.append(SuggestionV2(
                    label=f"Continue from {other_device}?",
                    action_type="prefill",
                    payload=f"Continue working on `{file_name}` from {other_device}",
                    score=0.0,
                    source="activation_cross_device",
                    grounding="same_file_other_device",
                    relevance=confidence,
                    recency=0.9,
                    repetition=0.3,
                ))

        return results

