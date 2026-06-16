"""anion_term — the AI-layered terminal package.

This package is the canonical home for terminal logic. It is being
built incrementally to absorb the three existing terminal modules
without breaking the curated test suite:

  - `anion_terminal1.py` (140 KB) — user-facing rich shell, kept as-is.
  - `anion_super_terminal.py` (41 KB) — Phase T regex intent layer,
    being superseded module-by-module.
  - `anion_terminal_phaseT.py` (11 KB) — monkey-patch mixin, will be
    deleted once `anion_term.shell` exists.

Migration sequence (one PR each, each testable in isolation):

  Step 1 — `anion_term.intent` (THIS COMMIT)
    The first AI-layered control-plane decision point. Replaces the
    pure-regex `anion_super_terminal.classify_intent` with a routing
    function that asks the LLM via `ai_policy.decide()` and falls back
    to the same regex rules if the model is unavailable. Existing
    callers can keep using `anion_super_terminal.classify_intent` until
    they're flipped to `anion_term.intent.classify`.

  Step 2 — `anion_term.tools`
    Lift `aria_tools` catalog into the terminal chat path so NL input
    routes through tool-calling rather than regex.

  Step 3 — `anion_term.preview`
    Risk-aware preview gate before destructive commands.

  Step 4 — `anion_term.recovery`
    Auto-suggest fix on non-zero exit (hooks `recovery_assistant`).

  Step 5 — `anion_term.history`
    Persist file-search results across restarts.

  Step 6 — `anion_term.shell`
    The canonical entry point. Replaces the monkey-patch mixin.

Public surface:

  from anion_term.intent import classify, IntentResult, IntentType

The package intentionally has no top-level imports beyond what's needed
for `intent` so that adding it to the import path is a no-op for the
existing terminal.
"""

from .intent import IntentResult, IntentType, classify

__all__ = ["classify", "IntentResult", "IntentType"]
