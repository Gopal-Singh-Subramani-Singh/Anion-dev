"""anion_term.tools — terminal-facing tool-calling wrapper.

The terminal needs a way to:

  1. Send a chat turn to a model with a tool catalog.
  2. Receive the model's tool-call requests.
  3. Dispatch each call through a caller-supplied callable.
  4. Feed the results back to the model.
  5. Stop when the model produces a final natural-language answer
     OR when budget (iterations / wall clock) is exhausted.

This module is a *thin* wrapper around a model's ``chat(messages, tools)``
method. It deliberately does not own the tool catalog or the dispatcher:

  * Catalog is whatever the caller passes — the existing
    ``aria_tools.TOOL_SCHEMAS`` works, and so will future
    terminal-specific tools (``read_file``, ``search_files``,
    ``git_status``, ``run_shell_command_preview``, etc.).
  * Dispatch is whatever the caller passes — most callers will adapt
    ``aria_tools.dispatch`` for ARIA-style actions, but the terminal
    will register a dispatcher that integrates with
    ``anion_term.preview`` to gate destructive actions, with
    ``anion_term.recovery`` to handle errors, and so on.

This split keeps the wrapper tiny and lets the terminal evolve its tool
set without touching this module.

Public surface:

  ``chat_with_tools(messages, *, tools, dispatch, model=None,
                    max_iterations=3, deadline=15.0,
                    fallback=None) -> ChatTurnResult``

The function is bounded in three dimensions:
  * ``max_iterations`` caps the number of model→tools→model cycles.
  * ``deadline`` (seconds) caps the total wall clock for the turn.
  * ``per_call_timeout`` is derived as the time remaining at each
    chat call, so a chat that hangs cannot exceed the deadline.

When the model is unavailable (e.g. Ollama is down) and a ``fallback``
is provided, we return a ChatTurnResult with ``source="fallback"`` and
``final_text`` set from the fallback callable. Same pattern as
``ai_policy``: the system never wedges, the caller always gets a
useful answer.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

# Make sibling imports work when running tests that haven't put system/
# on sys.path (conftest.py does, but be defensive).
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_SYSTEM_DIR = os.path.dirname(_THIS_DIR)
if _SYSTEM_DIR not in sys.path:
    sys.path.insert(0, _SYSTEM_DIR)

logger = logging.getLogger("anion.term.tools")


# ── Public dataclasses ────────────────────────────────────────────────


@dataclass
class ToolCallRequest:
    """A single tool call requested by the model.

    ``id`` is the model-supplied identifier we must echo back when
    feeding the tool result. Some providers omit it; if so we
    synthesize one.
    """

    id: str
    name: str
    arguments: dict[str, Any]
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class ToolDispatchResult:
    """The structured outcome of dispatching one tool call.

    Fields mirror ``aria_tools.ToolResult`` so callers can map directly,
    but this is a separate dataclass so the terminal isn't forced to
    depend on the assistant package.
    """

    ok: bool
    tool_name: str
    output: dict[str, Any] = field(default_factory=dict)
    error: str = ""
    approval_required: bool = False
    risk: str = "low"
    elapsed_ms: int = 0

    def to_observation_text(self) -> str:
        """Compact JSON the model sees as the tool's observation."""
        if not self.ok:
            return json.dumps(
                {"ok": False, "tool": self.tool_name, "error": self.error},
                ensure_ascii=False,
                default=str,
            )
        return json.dumps(
            {"ok": True, "tool": self.tool_name, "output": self.output},
            ensure_ascii=False,
            default=str,
        )


@dataclass
class ChatTurnResult:
    """The outcome of one ``chat_with_tools`` call."""

    final_text: str
    tool_calls: list[ToolCallRequest] = field(default_factory=list)
    tool_results: list[ToolDispatchResult] = field(default_factory=list)
    iterations: int = 0
    timed_out: bool = False
    budget_exhausted: bool = False
    source: str = "llm"  # "llm" | "fallback"
    elapsed_ms: int = 0
    final_role: str = "assistant"
    # Trailing message list in case the caller wants to continue the
    # conversation (e.g. user asks a follow-up). Includes the original
    # messages plus every assistant + tool message we appended.
    messages: list[dict[str, Any]] = field(default_factory=list)


# ── Dispatcher signature ──────────────────────────────────────────────


# A dispatcher is any callable that takes (name, arguments) and returns
# a ToolDispatchResult. Adapters for existing systems are easy:
#
#   def aria_adapter(name, args):
#       r = aria_tools.dispatch(name, args, action_engine, route="local")
#       return ToolDispatchResult(
#           ok=r.ok, tool_name=r.name, output=r.output, error=r.error,
#           approval_required=r.approval_required, risk=r.risk,
#       )
Dispatcher = Callable[[str, dict[str, Any]], ToolDispatchResult]


# ── Helpers ───────────────────────────────────────────────────────────


def _normalise_tool_call(raw: dict[str, Any], idx: int) -> ToolCallRequest:
    """Coerce a model's tool_call entry to ToolCallRequest.

    Ollama returns ``{"id": "...", "function": {"name": ..., "arguments": {...}}}``.
    Some local fine-tunes return different shapes; we tolerate them
    rather than failing the whole turn.
    """
    fn = raw.get("function") or {}
    args = fn.get("arguments")
    # Ollama recently parses arguments to dict; older flows return a JSON
    # string. Support both.
    if isinstance(args, str):
        try:
            args = json.loads(args) if args.strip() else {}
        except Exception:
            args = {"_raw_arguments": args}
    if not isinstance(args, dict):
        args = {}

    return ToolCallRequest(
        id=str(raw.get("id") or f"call_{idx}"),
        name=str(fn.get("name") or "").strip(),
        arguments=args,
        raw=raw,
    )


def _dispatch_safely(
    dispatch: Dispatcher, name: str, args: dict[str, Any]
) -> ToolDispatchResult:
    """Run ``dispatch`` with hard exception capture.

    A misbehaving dispatcher must not crash the whole chat turn;
    instead the model gets an honest error observation and can retry
    with different arguments or give up gracefully.
    """
    started = time.monotonic()
    if not name:
        return ToolDispatchResult(
            ok=False,
            tool_name="",
            error="model returned a tool_call with no function name",
            risk="high",
            elapsed_ms=int((time.monotonic() - started) * 1000),
        )
    try:
        result = dispatch(name, args)
    except Exception as exc:
        logger.warning("dispatcher raised on %s: %s", name, exc)
        return ToolDispatchResult(
            ok=False,
            tool_name=name,
            error=f"dispatcher error: {type(exc).__name__}: {exc}",
            risk="high",
            elapsed_ms=int((time.monotonic() - started) * 1000),
        )
    if not isinstance(result, ToolDispatchResult):
        # Be tolerant of duck-typed returns from adapters.
        try:
            result = ToolDispatchResult(
                ok=bool(getattr(result, "ok", False)),
                tool_name=str(getattr(result, "name", name) or name),
                output=dict(getattr(result, "output", {}) or {}),
                error=str(getattr(result, "error", "") or ""),
                approval_required=bool(getattr(result, "approval_required", False)),
                risk=str(getattr(result, "risk", "low") or "low"),
            )
        except Exception:
            return ToolDispatchResult(
                ok=False,
                tool_name=name,
                error="dispatcher returned an unsupported value",
                risk="high",
                elapsed_ms=int((time.monotonic() - started) * 1000),
            )
    result.elapsed_ms = int((time.monotonic() - started) * 1000)
    return result


# ── Model handle (lazy, swappable) — same pattern as ai_policy ────────


_model_provider_lock = threading.Lock()
_model_provider: Callable[[], Any | None] | None = None


def set_model_provider(provider: Callable[[], Any | None] | None) -> None:
    """Override the model used by ``chat_with_tools``.

    Pass None to reset. The callable should return an object with
    ``.chat(messages, tools, options, timeout)`` matching the Ollama
    provider interface, or None to indicate no model is currently
    usable.
    """
    global _model_provider
    with _model_provider_lock:
        _model_provider = provider


def _default_model_provider() -> Any | None:
    """Lazy default: ``ModelRouter.local_provider``.

    The terminal's tool-calling defaults to local Ollama because:
      * Most terminal tools are local-only (read_file, run_command).
      * Latency matters for an interactive shell.
      * The user's privacy expectation in a dev terminal is "stays here".

    Cached because constructing ModelRouter touches HTTP health probes.
    """
    try:
        from assistant.model_router import ModelRouter  # type: ignore
    except Exception as exc:
        logger.debug("default tools model provider: import failed: %s", exc)
        return None

    global _cached_router_local
    try:
        return _cached_router_local  # type: ignore[name-defined]
    except NameError:
        try:
            router = ModelRouter()
        except Exception as exc:
            logger.debug("default tools model provider: ctor failed: %s", exc)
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
    except Exception as exc:
        logger.debug("tools: model provider raised: %s", exc)
        return None


# ── Core: chat_with_tools ─────────────────────────────────────────────


def _model_chat(
    handle: Any,
    messages: list[dict[str, Any]],
    tools: Sequence[dict[str, Any]],
    timeout: float,
) -> dict[str, Any] | None:
    """Call the model's chat() with a hard wall-clock timeout.

    Returns the parsed message dict, or None on timeout / error.
    Uses a thread + Event because some providers don't expose
    cancellation. We don't kill the thread — Python doesn't let us
    safely — we just abandon it as a daemon.
    """
    holder: dict[str, Any] = {"resp": None, "exc": None}
    done = threading.Event()

    def _run() -> None:
        try:
            holder["resp"] = handle.chat(
                messages=list(messages),
                tools=list(tools) if tools else None,
                options={"temperature": 0.1, "num_predict": 512},
                timeout=max(0.1, float(timeout)),
            )
        except Exception as exc:  # pragma: no cover — any exc is a chat fail
            holder["exc"] = exc
        finally:
            done.set()

    th = threading.Thread(target=_run, daemon=True, name="anion_term.tools.chat")
    th.start()
    if not done.wait(timeout=max(0.1, float(timeout) + 0.5)):
        # The daemon will keep running but we abandon it.
        logger.debug("tools._model_chat: timeout after %.2fs", timeout)
        return None
    if holder["exc"] is not None:
        logger.debug("tools._model_chat: error %s", holder["exc"])
        return None
    return holder["resp"]


def chat_with_tools(
    messages: list[dict[str, Any]],
    *,
    tools: Sequence[dict[str, Any]],
    dispatch: Dispatcher,
    model: Any | None = None,
    max_iterations: int = 3,
    deadline: float = 15.0,
    fallback: Callable[[], str] | None = None,
) -> ChatTurnResult:
    """Run a bounded model→tools→model loop and return the result.

    Args:
      messages: Standard chat messages list. Caller is responsible for
        the system prompt — we don't add one because the terminal owns
        its own personality / continuity context (see anion_term.continuity).
      tools: Ollama-format tool schemas (the same format aria_tools
        produces). Must be non-empty if you want tool-calling at all;
        passing [] turns this into a plain chat call.
      dispatch: Callable that takes (name, arguments) and returns a
        ToolDispatchResult. The caller controls what tools exist; this
        wrapper just routes calls.
      model: Optional model override. Defaults to ModelRouter.local_provider.
      max_iterations: Hard cap on model→tools cycles. After this we
        return whatever the last assistant text was, marked
        budget_exhausted=True.
      deadline: Total wall-clock budget. Each chat call is timed
        against the remaining budget so a stuck chat cannot blow past
        the deadline.
      fallback: Optional zero-arg callable returning a string used as
        ``final_text`` when the model is unavailable. If None and the
        model is unavailable, ``final_text`` is a generic message and
        ``source="fallback"``.

    Returns:
      ChatTurnResult.

    Never raises. The terminal is interactive; exceptions on every
    keystroke are unacceptable.
    """
    started = time.monotonic()
    convo: list[dict[str, Any]] = list(messages)

    # ── Resolve model ──
    handle = _resolve_model(model)
    if handle is None:
        text = (
            fallback() if fallback else
            "(no model available; tool-calling disabled — try again "
            "when the local model is reachable)"
        )
        return ChatTurnResult(
            final_text=text,
            source="fallback",
            elapsed_ms=int((time.monotonic() - started) * 1000),
            messages=convo,
        )

    iterations = 0
    timed_out = False
    budget_exhausted = False
    last_assistant_text = ""
    all_tool_calls: list[ToolCallRequest] = []
    all_tool_results: list[ToolDispatchResult] = []

    while iterations < max_iterations:
        iterations += 1

        remaining = deadline - (time.monotonic() - started)
        if remaining <= 0.05:
            timed_out = True
            break

        per_call = max(0.5, min(remaining, deadline / max(1, max_iterations - iterations + 1)))
        # The above scaling reserves time for subsequent iterations so
        # we don't spend the whole budget on one chat call.

        msg = _model_chat(handle, convo, tools, per_call)
        if msg is None:
            # Model timed out or errored. Surface what we have.
            timed_out = True
            break

        last_assistant_text = (msg.get("content") or "").strip()
        raw_tool_calls = list(msg.get("tool_calls") or [])

        # Append the assistant turn to the conversation so subsequent
        # tool-result messages have proper provenance for the model.
        assistant_entry: dict[str, Any] = {"role": "assistant"}
        if last_assistant_text:
            assistant_entry["content"] = last_assistant_text
        if raw_tool_calls:
            assistant_entry["tool_calls"] = raw_tool_calls
        convo.append(assistant_entry)

        if not raw_tool_calls:
            # Model is done — no more tools to call.
            break

        # Dispatch each tool call.
        for idx, raw in enumerate(raw_tool_calls):
            req = _normalise_tool_call(raw, idx=idx)
            all_tool_calls.append(req)
            result = _dispatch_safely(dispatch, req.name, req.arguments)
            all_tool_results.append(result)
            convo.append({
                "role": "tool",
                "tool_call_id": req.id,
                "name": req.name,
                "content": result.to_observation_text(),
            })

            # Approval-required: stop the loop and let the caller surface
            # the approval card. Still return what we have.
            if result.approval_required:
                budget_exhausted = False
                return ChatTurnResult(
                    final_text=last_assistant_text or
                        f"Tool '{req.name}' requires explicit approval.",
                    tool_calls=all_tool_calls,
                    tool_results=all_tool_results,
                    iterations=iterations,
                    timed_out=False,
                    budget_exhausted=False,
                    source="llm",
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                    messages=convo,
                )

    if iterations >= max_iterations and not timed_out:
        # We hit the iteration cap with the model still wanting to call
        # tools. Mark exhaustion so the caller can decide whether to
        # surface a "task incomplete" indicator.
        budget_exhausted = True

    return ChatTurnResult(
        final_text=last_assistant_text,
        tool_calls=all_tool_calls,
        tool_results=all_tool_results,
        iterations=iterations,
        timed_out=timed_out,
        budget_exhausted=budget_exhausted,
        source="llm",
        elapsed_ms=int((time.monotonic() - started) * 1000),
        messages=convo,
    )


# ── Adapter for the ARIA tool catalog ─────────────────────────────────


def aria_dispatcher(action_engine: Any, *, route: str = "local",
                    pinned_provider: Callable[[], list[str]] | None = None
                    ) -> Dispatcher:
    """Build a Dispatcher backed by ``aria_tools.dispatch``.

    The terminal can use this when it wants to expose the ARIA tools
    (timers, reminders, todos, weather, open_app, …) via tool-calling.
    Most terminal-specific tools (read_file, search, git_status) will
    have their own dispatcher instead.

    Returns a callable suitable for ``chat_with_tools(dispatch=...)``.
    """
    from assistant import (
        aria_tools,  # local import keeps anion_term importable without assistant
    )

    def _adapter(name: str, args: dict[str, Any]) -> ToolDispatchResult:
        ok, validated = aria_tools.validate_args(name, args or {})
        if not ok:
            return ToolDispatchResult(
                ok=False,
                tool_name=name,
                error=str(validated),
                risk=aria_tools.RISK_TIERS.get(name, "low"),
            )
        result = aria_tools.dispatch(
            name,
            validated if isinstance(validated, dict) else (args or {}),
            action_engine,
            route=route,
            pinned_provider=pinned_provider,
        )
        return ToolDispatchResult(
            ok=bool(result.ok),
            tool_name=result.name,
            output=dict(result.output or {}),
            error=str(result.error or ""),
            approval_required=bool(result.approval_required),
            risk=str(result.risk or "low"),
        )

    return _adapter


__all__ = [
    "ToolCallRequest",
    "ToolDispatchResult",
    "ChatTurnResult",
    "Dispatcher",
    "chat_with_tools",
    "set_model_provider",
    "aria_dispatcher",
]
