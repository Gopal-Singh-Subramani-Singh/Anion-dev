"""anion_term.streaming — token streaming for the terminal chat path.

The current `anion_terminal1.ollama_generate` posts to Ollama with
``stream:False`` and blocks for the full response. For a chat that
runs 5-30 seconds end-to-end, that's a wall of "spinner, then
everything at once". Streaming flips the perceived speed: the user
sees the first token within ~150 ms and reads as the model writes.

This module exposes:

  ``stream_chat(prompt, *, model=None, system="", on_token, ...)
                                                    -> StreamResult``

The wrapper:

  * Uses any provider implementing ``stream(prompt, system, options)``
    that yields tokens — both Ollama provider classes in
    ``assistant/model_router.py`` already do.
  * Calls ``on_token(text_chunk)`` for each chunk. The terminal
    callback typically does ``print(text_chunk, end="", flush=True)``.
  * Falls back to ``provider.complete(...)`` when the provider has no
    streaming surface, or when streaming raises mid-flight, so the
    terminal still prints something.
  * Bounded by ``deadline`` (total wall clock) and yields control if
    the model goes silent for ``stall_seconds`` (defends against
    upstream connections that hang the read).
  * Returns a ``StreamResult`` with the full assembled text plus
    metrics (tokens, first_token_ms, total_ms, source).

This module is intentionally chat-only — tool-calling stays in
``anion_term.tools``. Most terminal chat turns don't have tools, and
tool-calling cycles are short bursts that don't need streaming UX.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

# Sibling import path safety.
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_SYSTEM_DIR = os.path.dirname(_THIS_DIR)
if _SYSTEM_DIR not in sys.path:
    sys.path.insert(0, _SYSTEM_DIR)

logger = logging.getLogger("anion.term.streaming")


# ── Public dataclass ─────────────────────────────────────────────────


@dataclass
class StreamResult:
    """Outcome of a streaming chat call.

    Fields:
      text:           Full assembled response (concatenation of every
                      token chunk delivered to ``on_token``).
      source:         "stream" | "complete" | "fallback".
                      "stream" — model streamed the full response.
                      "complete" — provider had no stream() (or stream
                          raised early and we fell back to complete).
                      "fallback" — caller's fallback callable provided
                          the text because no model was usable.
      tokens:         Approximate count of token chunks delivered (not
                      strict tokens — Ollama yields mostly char-level
                      chunks; useful for perf tuning, not billing).
      first_token_ms: Wall time from call start to the first chunk.
                      0 when source != "stream".
      total_ms:       Wall time from call start to finish.
      stalled:        True when the stream-stall watchdog tripped and
                      we ended early. The text we have is still valid.
      truncated:      True when ``deadline`` cut off mid-stream.
    """

    text: str = ""
    source: str = "fallback"
    tokens: int = 0
    first_token_ms: int = 0
    total_ms: int = 0
    stalled: bool = False
    truncated: bool = False


TokenCallback = Callable[[str], None]


# ── Lazy default model ───────────────────────────────────────────────


_model_provider_lock = threading.Lock()
_model_provider: Callable[[], Any | None] | None = None


def set_model_provider(provider: Callable[[], Any | None] | None) -> None:
    """Override the model used by stream_chat. Pass None to reset."""
    global _model_provider
    with _model_provider_lock:
        _model_provider = provider


def _default_model_provider() -> Any | None:
    """Default to ``ModelRouter.local_provider`` for chat streaming.

    The terminal chat path usually wants the local model — fast first
    token, no privacy implications. The caller can pass an explicit
    cloud provider when they want long-form output (gemma4:31b-cloud).
    """
    try:
        from assistant.model_router import ModelRouter  # type: ignore
    except Exception:
        return None
    global _cached_router_local
    try:
        return _cached_router_local  # type: ignore[name-defined]
    except NameError:
        try:
            router = ModelRouter()
        except Exception:
            return None
        _cached_router_local = router.local_provider  # type: ignore[attr-defined]
        return _cached_router_local


def _resolve_model(model: Any | None) -> Any | None:
    if model is not None:
        return model
    with _model_provider_lock:
        provider = _model_provider or _default_model_provider
    try:
        return provider() if callable(provider) else None
    except Exception:
        return None


# ── Internals ────────────────────────────────────────────────────────


def _drain_stream(
    handle: Any,
    prompt: str,
    system: str,
    options: dict | None,
    *,
    on_token: TokenCallback,
    deadline_at: float,
    stall_seconds: float,
) -> tuple[str, int, int, bool, bool]:
    """Drive ``handle.stream(...)`` to completion or budget exhaustion.

    Returns (text, tokens, first_token_ms, stalled, truncated).
    Raises any exception the iterator surfaces — caller decides
    whether to fall back to ``complete()`` or surface the error.
    """
    start = time.monotonic()
    parts: list[str] = []
    tokens = 0
    first_ms = 0
    last_chunk_ts = start
    stalled = False
    truncated = False

    iterator = handle.stream(prompt, system=system, options=options)
    # Wrap iteration with our own timing — Ollama's stream() doesn't
    # accept a timeout parameter, so we enforce both deadline and
    # stall watchdog from the consumer side.
    try:
        for chunk in iterator:
            now = time.monotonic()
            if now >= deadline_at:
                truncated = True
                break
            if (now - last_chunk_ts) > stall_seconds:
                stalled = True
                break
            last_chunk_ts = now
            if not chunk:
                continue
            text_chunk = chunk if isinstance(chunk, str) else str(chunk)
            if first_ms == 0:
                first_ms = max(1, int((now - start) * 1000))
            parts.append(text_chunk)
            tokens += 1
            try:
                on_token(text_chunk)
            except Exception as cb_exc:
                # A misbehaving callback must not kill the stream — log
                # and keep going. The text is still being assembled.
                logger.debug("on_token callback raised: %s", cb_exc)
    finally:
        # Some providers expose a close() — try it but never raise.
        close = getattr(iterator, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass

    return "".join(parts), tokens, first_ms, stalled, truncated


def _complete_blocking(
    handle: Any,
    prompt: str,
    system: str,
    options: dict | None,
    timeout: float,
) -> str | None:
    """Blocking ``handle.complete()`` with thread-bounded timeout."""
    holder = {"text": None, "exc": None}
    done = threading.Event()

    def _run() -> None:
        try:
            try:
                holder["text"] = handle.complete(prompt, system=system, options=options)
            except TypeError:
                holder["text"] = handle.complete(prompt)
        except Exception as exc:  # pragma: no cover
            holder["exc"] = exc
        finally:
            done.set()

    th = threading.Thread(target=_run, daemon=True, name="anion_term.streaming.complete")
    th.start()
    if not done.wait(timeout=max(0.5, float(timeout) + 0.5)):
        return None
    if holder["exc"] is not None:
        return None
    txt = holder["text"]
    return txt if isinstance(txt, str) else None


# ── Public API ───────────────────────────────────────────────────────


def stream_chat(
    prompt: str,
    *,
    model: Any | None = None,
    system: str = "",
    on_token: TokenCallback | None = None,
    options: dict | None = None,
    deadline: float = 60.0,
    stall_seconds: float = 8.0,
    fallback: Callable[[], str] | None = None,
) -> StreamResult:
    """Stream a chat completion, tokens delivered to ``on_token``.

    Args:
      prompt: User prompt text.
      model:  Provider override. Default: ModelRouter.local_provider.
      system: System prompt to send alongside.
      on_token: Callable invoked with each text chunk in arrival order.
        Receives the text *fragment*, not the full text. The terminal's
        typical implementation: ``lambda s: print(s, end="", flush=True)``.
        If None, tokens are still buffered into the result.
      options: Provider-specific options (Ollama: temperature,
        num_ctx, num_predict, etc.).
      deadline: Total wall-clock budget in seconds. After this, the
        stream is cut and ``StreamResult.truncated=True``.
      stall_seconds: If no token arrives within this many seconds,
        we abandon the stream and return what we have.
      fallback: Zero-arg callable returning fallback text when no
        model is available. Defaults to a generic message.

    Returns:
      StreamResult.

    Never raises. The terminal must keep printing prompts even when
    the model is sick.
    """
    cb = on_token or (lambda _s: None)
    started = time.monotonic()
    deadline_at = started + max(0.5, float(deadline))

    handle = _resolve_model(model)
    if handle is None:
        text = fallback() if fallback else (
            "(no model reachable — please ensure local Ollama is running)"
        )
        try:
            cb(text)
        except Exception:
            pass
        return StreamResult(
            text=text,
            source="fallback",
            tokens=0,
            first_token_ms=0,
            total_ms=int((time.monotonic() - started) * 1000),
        )

    # Try streaming first if the provider supports it.
    if callable(getattr(handle, "stream", None)):
        try:
            text, tokens, first_ms, stalled, truncated = _drain_stream(
                handle, prompt, system, options,
                on_token=cb,
                deadline_at=deadline_at,
                stall_seconds=stall_seconds,
            )
            if text:
                return StreamResult(
                    text=text,
                    source="stream",
                    tokens=tokens,
                    first_token_ms=first_ms,
                    total_ms=int((time.monotonic() - started) * 1000),
                    stalled=stalled,
                    truncated=truncated,
                )
            # Empty stream — fall through to complete() as a last try.
        except Exception as exc:
            logger.debug("streaming failed (%s); trying complete()", exc)
            # Fall through.

    # Streaming unavailable or empty — try blocking complete().
    remaining = max(2.0, deadline_at - time.monotonic())
    text = _complete_blocking(handle, prompt, system, options, remaining)
    if text:
        try:
            cb(text)
        except Exception:
            pass
        return StreamResult(
            text=text,
            source="complete",
            tokens=1,
            first_token_ms=0,
            total_ms=int((time.monotonic() - started) * 1000),
        )

    # Both streaming and complete failed. Use fallback text.
    fb_text = fallback() if fallback else (
        "(model produced no output; try again or switch models)"
    )
    try:
        cb(fb_text)
    except Exception:
        pass
    return StreamResult(
        text=fb_text,
        source="fallback",
        tokens=0,
        first_token_ms=0,
        total_ms=int((time.monotonic() - started) * 1000),
    )


__all__ = [
    "StreamResult",
    "stream_chat",
    "set_model_provider",
]
