#!/usr/bin/env python3
"""
assistant/suggestions.py — Phase C: Suggestion Chip Logic

Phase A suggestions:
  - Resume work from last session
  - Summarize long session
  - Review repeated file
  - Switch workspace

Phase B suggestions (using real awareness signals):
  - File-focused suggestion (active file awareness)
  - Time-of-day aware suggestion
  - Idle recovery suggestion
  - Session milestone suggestion

Phase C suggestions (using cross-session memory):
  - Continue unfinished work
  - Revisit important file from last session
  - Review yesterday's changes
"""

import logging
import time
from dataclasses import dataclass
from typing import Optional

logger = logging.getLogger("anion-suggestions")

# ── ai_policy migration (Week-3+ canary follow-up) ──
# When two or more candidate suggestions land within RANKING_AMBIGUITY
# of each other on confidence, ask ai_policy.decide() to pick the most
# context-relevant one. The deterministic max(confidence) rule remains
# the authoritative fallback for clear winners and for every failure
# mode of the policy call (no model, timeout, hallucination, raise).
# Set ANION_SUGGESTIONS_RANKING_AMBIGUITY=0 to disable the AI tier
# entirely; set it to a value >=1 to always invoke the policy.
import os as _os  # noqa: E402

try:
    from ai_policy import decide as _ai_policy_decide  # noqa: F401
except Exception:  # pragma: no cover — defensive
    _ai_policy_decide = None  # type: ignore

try:
    RANKING_AMBIGUITY = float(
        _os.environ.get("ANION_SUGGESTIONS_RANKING_AMBIGUITY", "0.05")
    )
except Exception:
    RANKING_AMBIGUITY = 0.05

@dataclass
class SuggestionChip:
    label: str
    action_type: str  # prefill, plan_preview, action_request
    payload: str
    confidence: float
    source: str = ""

MIN_CONFIDENCE = 0.5
SUGGESTION_DEBOUNCE = 10.0

class SuggestionEngine:
    def __init__(self):
        self._last_time: float = 0.0
        self._last_label: str = ""
        self._dismissed: set = set()

    def generate(self, context: dict, memory: dict,
                 retrieved: list[dict] | None = None,
                 insight=None) -> SuggestionChip | None:
        now = time.time()
        if (now - self._last_time) < SUGGESTION_DEBOUNCE:
            return None
        candidates = []
        for fn in [
            self._resume,
            self._summarize,
            self._repeated_file,
            self._ws_switch,
            # Phase B: new suggestion generators
            self._active_file_suggest,
            self._time_of_day_suggest,
            self._session_milestone,
            # Phase C: memory-driven suggestion generators
            self._continue_unfinished,
            self._revisit_file_from_memory,
            self._review_changes,
        ]:
            c = fn(context, memory, retrieved)
            if c and c.confidence >= MIN_CONFIDENCE and c.label not in self._dismissed:
                candidates.append(c)

        # Phase F: Insight-driven grounded suggestions
        for fn in [
            self._grounded_review_changes,
            self._grounded_resume_debugging,
            self._grounded_check_cpu,
            self._grounded_compare_sessions,
            self._grounded_workspace_summary,
            self._grounded_focus_mode,  # Phase G
        ]:
            c = fn(context, memory, retrieved, insight)
            if c and c.confidence >= MIN_CONFIDENCE and c.label not in self._dismissed:
                candidates.append(c)

        if not candidates:
            return None
        best = self._pick_best(candidates, context, memory)
        if best is None:
            return None
        if best.label == self._last_label:
            others = [c for c in candidates if c.label != best.label]
            best = (
                self._pick_best(others, context, memory) if others else None
            )
        if not best:
            return None
        self._last_time = now
        self._last_label = best.label
        return best

    def dismiss(self, label: str):
        self._dismissed.add(label)

    def reset_dismissed(self):
        self._dismissed.clear()

    # ── Selection: rule layer with optional ai_policy tie-break ──

    def _pick_best(
        self,
        candidates: list["SuggestionChip"],
        context: dict,
        memory: dict,
    ) -> Optional["SuggestionChip"]:
        """Return the best chip from `candidates`.

        Two paths:

        1. **Rule (default).** If there is a clear winner — the top
           candidate's confidence exceeds every other by more than
           ``RANKING_AMBIGUITY`` — return it directly. No model call.
           This is the same behaviour the legacy ``max(confidence)``
           had, but applied to the *contested* set explicitly.

        2. **ai_policy tie-break.** When two or more candidates are
           within ``RANKING_AMBIGUITY`` of the top, ask
           ``ai_policy.decide()`` which is most relevant to the current
           context. The model is bounded by a small timeout and the
           rule is the fallback for every failure mode (no model,
           timeout, hallucinated label, raise). The returned chip is
           tagged with ``:llm`` / ``:cache`` / ``:fallback`` appended
           to its ``source`` so callers can audit how the pick was
           made.

        Never raises. Returns the rule pick on any failure.
        """
        if not candidates:
            return None
        if len(candidates) == 1:
            return candidates[0]

        # Sort candidates by confidence descending; rule pick is always
        # candidates[0] in this view.
        ordered = sorted(candidates, key=lambda c: c.confidence, reverse=True)
        rule_pick = ordered[0]

        # Disable: AMBIGUITY <= 0 means "always rule".
        if RANKING_AMBIGUITY <= 0 or _ai_policy_decide is None:
            return rule_pick

        # Identify the contested set (within AMBIGUITY of the top).
        top_conf = rule_pick.confidence
        contested = [
            c
            for c in ordered
            if (top_conf - c.confidence) <= RANKING_AMBIGUITY
        ]

        # Clear winner: top dominates by more than AMBIGUITY.
        if len(contested) <= 1:
            return rule_pick

        # AI tie-break. Build a labels list so the policy can only
        # return one of our candidates' labels (hallucination guard
        # is enforced by ai_policy itself).
        labels = [c.label for c in contested]
        # Stable per-bundle cache key so the same set of candidates +
        # workspace + active file collapse to a single LLM hit.
        ws = (context or {}).get("workspace") or ""
        active = (context or {}).get("active_window_title", "") or ""
        cache_key = "suggestions:" + "|".join(sorted(labels)) + f"|ws={ws}|af={active[:40]}"

        situation = self._format_situation(context, memory, contested)
        hints = {c.label: (c.payload or "")[:160] for c in contested}

        try:
            d = _ai_policy_decide(
                situation=situation,
                options=labels,
                fallback=lambda: (
                    rule_pick.label,
                    f"rule fallback (max confidence={rule_pick.confidence:.2f})",
                ),
                hints=hints,
                cache_key=cache_key,
                ttl=60.0,
                timeout=2.5,
            )
        except Exception:
            return rule_pick

        # Resolve the chosen label back to its chip. ai_policy's
        # hallucination guard means d.chosen should be in labels, but
        # be defensive for the fallback() path.
        for c in contested:
            if c.label == d.chosen:
                # Tag the source so callers can audit how the pick
                # was made. Preserve the chip's original source as
                # a prefix.
                tagged = SuggestionChip(
                    label=c.label,
                    action_type=c.action_type,
                    payload=c.payload,
                    confidence=c.confidence,
                    source=f"{c.source}:{d.source}" if c.source else d.source,
                )
                return tagged

        # Fallback returned something not in `contested` (caller bug
        # or extreme edge case): defer to the rule pick rather than
        # returning a chip we never built.
        return rule_pick

    @staticmethod
    def _format_situation(
        context: dict, memory: dict, contested: list["SuggestionChip"]
    ) -> str:
        """Build a tiny, deterministic situation string for ai_policy.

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
        af = ctx.get("active_window_title", "") or ""
        if af:
            bits.append(f"active={af[:60]}")
        mr = ctx.get("most_returned_file", "") or ""
        if mr:
            bits.append(f"focus_file={mr.rsplit('/', 1)[-1]}")
        cont = (memory or {}).get("continuity_context") or {}
        if cont.get("last_session_summary"):
            bits.append("has_last_session_summary=yes")

        ctx_line = ", ".join(bits) if bits else "no extra signals"
        cand_lines = "\n".join(
            f"  - {c.label} (conf={c.confidence:.2f}, src={c.source})"
            for c in contested
        )
        return (
            "Pick the most useful suggestion for the user right now.\n"
            f"Context: {ctx_line}\n"
            "Candidates:\n"
            f"{cand_lines}"
        )

    # ── Phase A suggestion generators ──

    def _resume(self, ctx, mem, ret) -> SuggestionChip | None:
        ws = ctx.get("workspace") or ctx.get("workspace_name", "")
        if mem.get("last_session_summary") and ws:
            return SuggestionChip(f"Resume {ws} work", "prefill",
                                  f"Resume my work in {ws}", 0.8, "last_session")
        if ret:
            for m in ret[:3]:
                if m.get("kind") == "session_summary" and m.get("workspace"):
                    return SuggestionChip(f"Resume {m['workspace']} work", "prefill",
                                          f"Resume my work in {m['workspace']}", 0.7, "retrieved")
        return None

    def _summarize(self, ctx, mem, ret) -> SuggestionChip | None:
        if ctx.get("session_duration_minutes", 0) >= 30:
            return SuggestionChip("Summarize this session", "prefill",
                                  "Summarize what I've done this session", 0.55, "duration")
        return None

    def _repeated_file(self, ctx, mem, ret) -> SuggestionChip | None:
        f = ctx.get("most_returned_file", "")
        if not f:
            return None
        short = f.rsplit("/", 1)[-1] if "/" in f else f
        return SuggestionChip(f"Review {short}", "prefill",
                              f"Show me recent changes to {f}", 0.6, "repeated_file")

    def _ws_switch(self, ctx, mem, ret) -> SuggestionChip | None:
        ws_list = ctx.get("available_workspaces", [])
        current = ctx.get("workspace") or ""
        for ws in ws_list:
            name = ws.get("name", "") if isinstance(ws, dict) else str(ws)
            if name and name != current:
                return SuggestionChip(f"Switch to {name}", "action_request",
                                      f"Switch to the {name} workspace", 0.5, "ws_list")
        return None

    # ── Phase B suggestion generators (real awareness signals) ──

    def _active_file_suggest(self, ctx, mem, ret) -> SuggestionChip | None:
        """Suggest actions based on the active file being worked on."""
        # Get active window title — often contains file being edited
        title = ctx.get("active_window_title", "")
        active_window = ctx.get("active_window", "")
        session_min = ctx.get("session_duration_minutes", 0)

        if not title or session_min < 10:
            return None

        # Extract file name from window title
        file_name = ""
        for sep in [" - ", " — ", " – "]:
            if sep in title:
                candidate = title.split(sep)[0].strip()
                if "." in candidate and len(candidate) < 100:
                    file_name = candidate
                    break

        if not file_name:
            return None

        short = file_name.rsplit("/", 1)[-1] if "/" in file_name else file_name

        # Only suggest if they've been on this file a while
        if session_min >= 60:
            return SuggestionChip(
                f"Summarize {short}",
                "prefill",
                f"You've been in {short} a while. Want a quick summary?",
                0.62,
                "active_file",
            )
        return None

    def _time_of_day_suggest(self, ctx, mem, ret) -> SuggestionChip | None:
        """Generate suggestions based on time of day."""
        tod = ctx.get("time_of_day", "")
        session_min = ctx.get("session_duration_minutes", 0)

        if not tod or session_min < 5:
            return None

        if tod == "night" and session_min > 120:
            return SuggestionChip(
                "Save & wind down",
                "prefill",
                "It's late and you've been working over 2 hours. Save progress?",
                0.58,
                "time_night",
            )

        if tod == "morning" and session_min < 15:
            ws = ctx.get("workspace") or ""
            if ws:
                return SuggestionChip(
                    f"Morning in {ws}",
                    "prefill",
                    f"Good morning! Want a recap of your last session in {ws}?",
                    0.52,
                    "time_morning",
                )

        return None

    def _session_milestone(self, ctx, mem, ret) -> SuggestionChip | None:
        """Suggest session summary at milestones."""
        session_min = ctx.get("session_duration_minutes", 0)

        # At 60, 120, 180 minute marks
        if session_min >= 60 and int(session_min) % 60 < 5:
            hours = int(session_min / 60)
            return SuggestionChip(
                f"Session check ({hours}h)",
                "prefill",
                f"You've been working for {hours} hour{'s' if hours > 1 else ''}. Want a session summary?",
                0.53,
                "session_milestone",
            )
        return None

    # ── Phase C suggestion generators (cross-session memory) ──

    def _continue_unfinished(self, ctx, mem, ret) -> SuggestionChip | None:
        """Suggest continuing unfinished work from last session."""
        continuity = mem.get("continuity_context") or {}
        last_summary = continuity.get("last_session_summary", "")
        if not last_summary:
            return None

        # Look for unfinished work signals
        for line in last_summary.split("\n"):
            lower = line.lower()
            if any(w in lower for w in ["unfinish", "error", "not finish", "did not", "failing"]):
                work = line.strip().lstrip("•- ").strip()
                if work:
                    return SuggestionChip(
                        "Continue unfinished work",
                        "prefill",
                        f"Last session had unfinished work: {work}. Want to continue?",
                        0.78,
                        "continuity_unfinished",
                    )
        return None

    def _revisit_file_from_memory(self, ctx, mem, ret) -> SuggestionChip | None:
        """Suggest revisiting a file that was important in last session."""
        continuity = mem.get("continuity_context") or {}
        patterns = continuity.get("patterns", [])
        if not patterns:
            return None

        for p in patterns:
            if "edits" in p.lower() or "frequently" in p.lower():
                # Extract file name from pattern text
                import re
                match = re.search(r"`([^`]+)`", p)
                if match:
                    filename = match.group(1)
                    return SuggestionChip(
                        f"Revisit {filename}",
                        "prefill",
                        f"You've been frequently editing {filename}. Want to open it?",
                        0.65,
                        "continuity_revisit",
                    )
        return None

    def _review_changes(self, ctx, mem, ret) -> SuggestionChip | None:
        """Suggest reviewing changes from the last session."""
        continuity = mem.get("continuity_context") or {}
        last_summary = continuity.get("last_session_summary", "")
        if not last_summary:
            return None

        ws = ctx.get("workspace") or ""
        session_min = ctx.get("session_duration_minutes", 0)

        # Only suggest at session start (first 5 minutes)
        if session_min > 5:
            return None

        if ws:
            return SuggestionChip(
                "Review last session",
                "prefill",
                f"Review what happened in {ws} during the last session.",
                0.58,
                "continuity_review",
            )
        return None

    # ── Phase F: Grounded insight-driven suggestion generators ──

    def _grounded_review_changes(self, ctx, mem, ret, insight) -> SuggestionChip | None:
        """Suggest reviewing recent changes in a specific file."""
        import os
        most_returned = ctx.get("most_returned_file", "")
        if not most_returned:
            return None
        short = os.path.basename(most_returned)
        session_min = ctx.get("session_duration_minutes", 0)
        if session_min < 10:
            return None
        return SuggestionChip(
            f"Review recent changes in `{short}`",
            "prefill",
            f"Show me what changed in {most_returned} recently",
            0.72,
            "grounded_review",
        )

    def _grounded_resume_debugging(self, ctx, mem, ret, insight) -> SuggestionChip | None:
        """Suggest resuming debugging when insight detects stuck pattern."""
        if not insight or not hasattr(insight, "kind"):
            return None
        if insight.kind != "stuck_debugging":
            return None
        import os
        most_returned = ctx.get("most_returned_file", "")
        short = os.path.basename(most_returned) if most_returned else "the file"
        return SuggestionChip(
            "Resume unfinished debugging",
            "prefill",
            f"Help me debug `{short}` — I've been stuck on it",
            0.82,
            "grounded_debug_resume",
        )

    def _grounded_check_cpu(self, ctx, mem, ret, insight) -> SuggestionChip | None:
        """Suggest checking CPU usage when build pressure detected."""
        cpu = ctx.get("cpu_percent", 0)
        if not isinstance(cpu, (int, float)) or cpu < 70:
            return None
        return SuggestionChip(
            "Check the process driving CPU usage",
            "prefill",
            "What's consuming CPU right now?",
            0.68,
            "grounded_cpu_check",
        )

    def _grounded_compare_sessions(self, ctx, mem, ret, insight) -> SuggestionChip | None:
        """Suggest comparing today's edits with last session."""
        continuity = mem.get("continuity_context") or {}
        last_summary = continuity.get("last_session_summary", "")
        if not last_summary:
            return None
        session_min = ctx.get("session_duration_minutes", 0)
        if session_min < 20:
            return None
        return SuggestionChip(
            "Compare today's edits with last session",
            "prefill",
            "Compare what I've done today with my last session",
            0.60,
            "grounded_compare",
        )

    def _grounded_workspace_summary(self, ctx, mem, ret, insight) -> SuggestionChip | None:
        """Suggest summarizing workspace changes."""
        ws = ctx.get("workspace") or ""
        recent = ctx.get("recent_files") or []
        if not ws or len(recent) < 3:
            return None
        session_min = ctx.get("session_duration_minutes", 0)
        if session_min < 30:
            return None
        return SuggestionChip(
            f"Summarize what changed in {ws}",
            "prefill",
            f"Summarize all changes in the {ws} workspace this session",
            0.62,
            "grounded_ws_summary",
        )

    # ── Phase G: Environment-driven suggestions ──

    def _grounded_focus_mode(
        self, ctx, mem, ret, insight,
    ) -> SuggestionChip | None:
        """Suggest Focus Mode when high window count + context switching."""
        desktop = ctx.get("desktop", {})
        if not desktop or not desktop.get("desktop_available"):
            return None

        window_count = desktop.get("desktop_window_count", 0)
        workspace_count = desktop.get("desktop_workspace_count", 0)
        switch_count = ctx.get("window_switch_count", 0)

        if window_count > 6 and workspace_count == 1 and switch_count > 5:
            return SuggestionChip(
                "Enter Focus Mode",
                "command",
                "enter focus mode",
                0.85,
                "grounded_layout",
            )
        return None
