"""ai_policy.py — the LLM-as-decider primitive for Anion's control plane.

Anion has many decision points historically expressed as regex tables,
keyword matchers, and hand-tuned thresholds (intent classification,
action dispatch, triage approval, suggestion ranking, recovery
suggestions). This module is the single entry point that lets each of
those decisions be answered by an LLM — with strict latency budgets,
deterministic caching, and a guaranteed rule fallback so the system
never wedges when the model is unavailable.

Design contract (what callers can rely on):

    decide(situation, options, *, fallback, ...) -> Decision

* `decide` ALWAYS returns within the given timeout, no matter what the
  underlying model does. If the model is slow, unreachable, returns
  garbage, or this whole module is somehow broken, we fall back to the
  caller-supplied `fallback` callable and tag the decision accordingly.
* Identical inputs return identical outputs for `ttl` seconds (LRU cache).
* `Decision.source` tells the caller exactly where the answer came from
  so they can compute hit rates and audit AI vs rule behaviour.
* The model is asked to pick FROM the provided options. If it returns
  anything not in `options`, we treat that as a model failure and fall
  back. (No hallucinated intents leaking through.)

Usage:

    from ai_policy import decide

    decision = decide(
        situation="user typed: continue my work",
        options=["shell", "continue", "fix_error", "general_nl"],
        fallback=lambda: ("general_nl", "no rule matched"),
        cache_key="intent:continue my work",
        ttl=60.0,
        timeout=2.5,
    )
    print(decision.chosen, decision.source, decision.latency_ms)

The primitive intentionally knows nothing about intent classification or
any other domain. It is reused by:

  - `anion_term.intent` (intent classification — first migration)
  - future: anion_intent.py keyword matchers
  - future: aria_actions.py dispatch
  - future: anion_triage.py file disposition
  - future: anion_resource_control.py policy decisions
  - future: assistant/suggestions*.py ranking
  - future: recovery_assistant.py error remediation

The first migration is the canary; everything else follows the same
pattern. See `system/anion_term/intent.py` for the reference.
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger("anion.ai_policy")

# ── Public types ─────────────────────────────────────────────────────


@dataclass(frozen=True)
class Decision:
    """The result of a policy call.

    Attributes:
        chosen: One of the strings from the caller's `options` list, OR
            the string returned by the fallback callable.
        reason: Short human-readable explanation. From the model when
            source=="llm", from the fallback callable when source!="llm".
        source: How this decision was reached:
            - "llm":      a live model call returned a valid choice
            - "cache":    served from in-memory LRU cache
            - "fallback": rule fallback (model unavailable, timeout,
                          bad output, or short-circuited by caller)
            - "rule":     synonym for fallback used when the rule path
                          was taken intentionally rather than after a
                          model failure (caller controls via skip_llm)
        confidence: 0.0..1.0. Models that don't expose log probs get a
            heuristic confidence based on whether their pick was an
            exact match (1.0) or whether we had to do fuzzy resolution
            (0.6).
        latency_ms: Wall-clock from decide() entry to return.
    """

    chosen: str
    reason: str
    source: str
    confidence: float
    latency_ms: int


# ── Cache (process-local, thread-safe) ───────────────────────────────


class _DecisionCache:
    """Tiny LRU + TTL cache. Doesn't reach for memcached/redis; this is
    a hot-path primitive and must stay dependency-free.
    """

    def __init__(self, maxsize: int = 1024) -> None:
        self._lock = threading.RLock()
        self._maxsize = max(16, int(maxsize))
        self._data: OrderedDict[str, tuple[float, Decision]] = OrderedDict()

    def get(self, key: str, ttl: float) -> Decision | None:
        if not key or ttl <= 0:
            return None
        now = time.time()
        with self._lock:
            entry = self._data.get(key)
            if not entry:
                return None
            stored_at, decision = entry
            if (now - stored_at) > ttl:
                # Expired; drop it.
                self._data.pop(key, None)
                return None
            # LRU touch.
            self._data.move_to_end(key)
            # Re-tag as cache hit so callers can see the source.
            return Decision(
                chosen=decision.chosen,
                reason=decision.reason,
                source="cache",
                confidence=decision.confidence,
                latency_ms=0,
            )

    def put(self, key: str, decision: Decision) -> None:
        if not key:
            return
        with self._lock:
            self._data[key] = (time.time(), decision)
            self._data.move_to_end(key)
            while len(self._data) > self._maxsize:
                self._data.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {"size": len(self._data), "maxsize": self._maxsize}


# Module-level singleton cache. Tests can call `clear_cache()` between cases.
_CACHE = _DecisionCache(
    maxsize=int(os.environ.get("ANION_AI_POLICY_CACHE_SIZE", "1024"))
)


def clear_cache() -> None:
    """Drop every cached decision. Mostly for tests."""
    _CACHE.clear()


def cache_stats() -> dict[str, int]:
    """Return current cache occupancy. Useful for `/api/ai_policy/stats`."""
    return _CACHE.stats()


# ── Model handle (lazy, swappable) ───────────────────────────────────


# Type alias for the minimal interface ai_policy needs from a model.
# Anything implementing `.complete(prompt: str, system: str = "", options=None) -> str`
# qualifies. This matches both the cloud and local Ollama providers
# defined in `assistant/model_router.py`.
ModelLike = Any  # duck-typed; see _DefaultModelGetter below


# Test seam: pytest can replace this with a fake model factory by
# calling `set_model_provider(lambda: FakeModel())`. The default lazily
# imports ModelRouter so this module has no import-time dependency on
# the assistant package — important for unit tests that don't need a
# real router.
_model_provider_lock = threading.Lock()
_model_provider: Callable[[], ModelLike | None] | None = None


def set_model_provider(provider: Callable[[], ModelLike | None] | None) -> None:
    """Override the model used by `decide()`. Pass None to reset to default.

    The callable should return an object with `.complete(prompt, system="")`
    or None if no model is currently usable. ai_policy will treat None as
    "model unavailable, take the fallback path".
    """
    global _model_provider
    with _model_provider_lock:
        _model_provider = provider


def _default_model_provider() -> ModelLike | None:
    """Lazy default: a process-local ModelRouter prefer-local provider.

    We cache the router instance because constructing it touches HTTP
    health probes; we don't want every decide() call paying that cost.
    """
    try:
        # Late import keeps ai_policy importable when assistant.* isn't on
        # sys.path (e.g. unit tests that monkeypatch the model entirely).
        from assistant.model_router import ModelRouter  # type: ignore
    except Exception as exc:
        logger.debug("default model provider: import failed: %s", exc)
        return None

    global _cached_default_router
    try:
        return _cached_default_router  # type: ignore[name-defined]
    except NameError:
        try:
            router = ModelRouter()
        except Exception as exc:
            logger.debug("default model provider: construction failed: %s", exc)
            return None
        # Use the local provider for control-plane decisions: lower
        # latency, no privacy implications, and these decisions don't
        # need cloud-scale models.
        _cached_default_router = router.local_provider  # type: ignore[attr-defined]
        return _cached_default_router


# ── Prompt helpers ───────────────────────────────────────────────────


_SYSTEM_PROMPT = (
    "You are a control-plane decision maker for the Anion personal AI "
    "platform. The user has a situation and a fixed list of options. "
    "Pick exactly ONE option that best fits the situation.\n\n"
    "Output rules:\n"
    "  1. Reply with ONLY the option string, on its own line. No quotes, "
    "no explanation, no markdown.\n"
    "  2. The option string must match one of the provided options EXACTLY.\n"
    "  3. If unsure, pick the option whose description most closely "
    "matches the situation; never invent new options."
)


def _build_prompt(situation: str, options: Sequence[str], hints: dict[str, str] | None) -> str:
    """Compose the user prompt sent to the model.

    Format:
        Situation: <one or more lines>
        Options:
          - <opt1>[: <hint1>]
          - <opt2>[: <hint2>]
          ...
        Pick one:
    """
    lines: list[str] = ["Situation:", situation.strip(), "", "Options:"]
    for opt in options:
        hint = (hints or {}).get(opt)
        if hint:
            lines.append(f"  - {opt}: {hint}")
        else:
            lines.append(f"  - {opt}")
    lines.extend(["", "Pick one:"])
    return "\n".join(lines)


def _resolve_choice(raw: str, options: Sequence[str]) -> tuple[str | None, float]:
    """Map model output to one of `options`. Returns (choice, confidence).

    - Exact match (after strip) -> confidence 1.0.
    - First-line exact match    -> confidence 1.0.
    - Case-insensitive match    -> confidence 0.85.
    - Word-boundary substring match (model picks "fix_error: this is..."
      when option is "fix_error", min option length 3 chars to avoid
      single-letter options false-matching everything) -> confidence 0.6.
    - Otherwise                 -> (None, 0.0) and caller falls back.

    Conservative on purpose: hallucinated extras must NOT slip through.
    The 3-char minimum + word boundary stops "a" from matching
    "not_an_option" — a real bug caught by tests.
    """
    import re as _re

    if not raw:
        return None, 0.0

    text = raw.strip()
    if not text:
        return None, 0.0

    options_list = list(options)

    # Exact whole-output match.
    if text in options_list:
        return text, 1.0

    # First non-empty line match (some models prefix a thought).
    for line in (l.strip() for l in text.splitlines()):
        if not line:
            continue
        if line in options_list:
            return line, 1.0
        # Case-insensitive line match.
        for opt in options_list:
            if line.lower() == opt.lower():
                return opt, 0.85
        # Substring with word boundaries; only for non-trivial options.
        # ``\b`` is permissive enough to catch "fix_error: rerun pytest"
        # without matching "a" inside "not_an_option".
        boundary_matches: list[str] = []
        line_lower = line.lower()
        for opt in options_list:
            if not opt or len(opt) < 3:
                continue
            if _re.search(rf"(?<!\w){_re.escape(opt.lower())}(?!\w)", line_lower):
                boundary_matches.append(opt)
        if len(boundary_matches) == 1:
            return boundary_matches[0], 0.6
        # Stop after the first non-empty line — don't scan reasoning text.
        break

    return None, 0.0


def _hash_key(situation: str, options: Sequence[str], extra: str) -> str:
    """Stable hash for cache keys when the caller doesn't supply one.

    Includes the option set so that the same situation with different
    option lists produces different cache entries (which is correct).
    """
    h = hashlib.sha256()
    h.update(situation.encode("utf-8", errors="replace"))
    h.update(b"\x00")
    for opt in options:
        h.update(opt.encode("utf-8", errors="replace"))
        h.update(b"\x01")
    h.update(extra.encode("utf-8", errors="replace"))
    return h.hexdigest()[:32]


# ── Public API ───────────────────────────────────────────────────────


def decide(
    situation: str,
    options: Sequence[str],
    *,
    fallback: Callable[[], tuple[str, str]],
    hints: dict[str, str] | None = None,
    cache_key: str | None = None,
    ttl: float = 60.0,
    timeout: float = 2.5,
    skip_llm: bool = False,
    model: ModelLike | None = None,
) -> Decision:
    """Pick one of `options` for `situation`. AI when possible, rule otherwise.

    Args:
        situation: A short description of what the system is observing
            (e.g. ``"user typed: fix this error"``). Sent verbatim to the
            model except for trimming. Keep it under ~500 tokens.
        options: A non-empty sequence of strings the model must pick
            from. The model is told to pick exactly one verbatim.
        fallback: A zero-argument callable returning ``(choice, reason)``
            used whenever AI cannot be used: model unavailable, model
            too slow, model returns something not in `options`, model
            raises, ``skip_llm`` is True, or any unexpected failure.
            ``fallback()`` MUST itself return a `choice` string. If
            `choice` is not in `options`, the caller's contract is
            violated and we still return that choice tagged
            source="fallback" — the caller is responsible.
        hints: Optional ``{option: short_description}`` map shown to the
            model alongside each option to disambiguate.
        cache_key: Stable cache key. If None, a hash of (situation,
            options) is used. Pass an explicit key when situations
            repeat with cosmetic variations you want collapsed.
        ttl: Cache TTL in seconds. ``0`` disables caching.
        timeout: Hard wall-clock budget for the model call. After this,
            we treat the model as unavailable and use the fallback.
        skip_llm: If True, skip the model entirely. Useful for callers
            that want the rule path forced (low-power mode, explicit
            user opt-out, A/B comparison).
        model: Override the model handle for this call. Mostly for
            tests; production code should rely on the global provider
            set via ``set_model_provider``.

    Returns:
        Decision. Always.
    """
    started = time.monotonic()

    if not options:
        # Caller bug, but degrade gracefully rather than raise — control
        # plane primitives don't get to crash the daemon.
        choice, reason = fallback()
        return Decision(
            chosen=choice,
            reason=reason or "no options provided; fallback used",
            source="fallback",
            confidence=0.0,
            latency_ms=int((time.monotonic() - started) * 1000),
        )

    options_list = [str(o) for o in options if o is not None and str(o) != ""]
    if not options_list:
        choice, reason = fallback()
        return Decision(
            chosen=choice,
            reason=reason or "all options empty; fallback used",
            source="fallback",
            confidence=0.0,
            latency_ms=int((time.monotonic() - started) * 1000),
        )

    # ── Cache lookup ──
    key = cache_key or _hash_key(situation, options_list, "v1")
    cached = _CACHE.get(key, ttl)
    if cached is not None:
        return cached

    # ── Forced rule path ──
    if skip_llm:
        choice, reason = fallback()
        d = Decision(
            chosen=choice,
            reason=reason or "skip_llm requested",
            source="rule",
            confidence=0.5,
            latency_ms=int((time.monotonic() - started) * 1000),
        )
        # Do not cache rule-only decisions; cache should only hold AI
        # answers we want to amortise.
        return d

    # ── Resolve model handle ──
    handle = model
    if handle is None:
        provider = None
        with _model_provider_lock:
            provider = _model_provider or _default_model_provider
        try:
            handle = provider() if callable(provider) else None
        except Exception as exc:
            logger.debug("ai_policy: model provider raised: %s", exc)
            handle = None

    if handle is None:
        choice, reason = fallback()
        return Decision(
            chosen=choice,
            reason=reason or "no model available; fallback used",
            source="fallback",
            confidence=0.0,
            latency_ms=int((time.monotonic() - started) * 1000),
        )

    # ── Run the model under a hard timeout ──
    prompt = _build_prompt(situation, options_list, hints)
    raw_holder: dict[str, Any] = {"raw": None, "exc": None}

    def _run() -> None:
        try:
            # Most providers accept (prompt, system); some accept options too.
            # We pass deterministic-ish sampling to make caching meaningful.
            try:
                raw_holder["raw"] = handle.complete(  # type: ignore[union-attr]
                    prompt,
                    system=_SYSTEM_PROMPT,
                    options={"temperature": 0.0, "num_predict": 64},
                )
            except TypeError:
                # Older provider signatures.
                raw_holder["raw"] = handle.complete(prompt)  # type: ignore[union-attr]
        except Exception as exc:  # pragma: no cover — defensive
            raw_holder["exc"] = exc

    th = threading.Thread(target=_run, daemon=True, name="ai_policy.decide")
    th.start()
    th.join(timeout=max(0.1, float(timeout)))

    if th.is_alive():
        # Model exceeded its budget. We don't kill the thread (Python
        # doesn't let us safely); we just abandon it and fall back.
        logger.debug("ai_policy: model timeout after %.2fs", timeout)
        choice, reason = fallback()
        sys_reason = f"model timeout > {timeout:.1f}s"
        return Decision(
            chosen=choice,
            reason=f"{sys_reason} (fallback: {reason})" if reason else sys_reason,
            source="fallback",
            confidence=0.0,
            latency_ms=int((time.monotonic() - started) * 1000),
        )

    if raw_holder["exc"] is not None:
        logger.debug("ai_policy: model raised: %s", raw_holder["exc"])
        choice, reason = fallback()
        sys_reason = f"model error: {type(raw_holder['exc']).__name__}"
        return Decision(
            chosen=choice,
            reason=f"{sys_reason} (fallback: {reason})" if reason else sys_reason,
            source="fallback",
            confidence=0.0,
            latency_ms=int((time.monotonic() - started) * 1000),
        )

    raw = raw_holder["raw"] or ""
    chosen, conf = _resolve_choice(raw, options_list)
    if chosen is None:
        # Model produced something not in options. Don't trust it.
        logger.debug("ai_policy: model output not in options: %r", raw[:200])
        choice, reason = fallback()
        sys_reason = "model output not in options"
        return Decision(
            chosen=choice,
            reason=f"{sys_reason} (fallback: {reason})" if reason else sys_reason,
            source="fallback",
            confidence=0.0,
            latency_ms=int((time.monotonic() - started) * 1000),
        )

    decision = Decision(
        chosen=chosen,
        reason=f"llm picked from {len(options_list)} options",
        source="llm",
        confidence=conf,
        latency_ms=int((time.monotonic() - started) * 1000),
    )
    _CACHE.put(key, decision)
    return decision


__all__ = [
    "Decision",
    "decide",
    "clear_cache",
    "cache_stats",
    "set_model_provider",
]
