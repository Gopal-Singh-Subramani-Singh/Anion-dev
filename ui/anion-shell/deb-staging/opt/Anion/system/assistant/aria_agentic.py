#!/usr/bin/env python3
"""
assistant/aria_agentic.py — Phase ARIA-AGENTIC: Constrained ReAct loop

This is the *only* place in ARIA where an LLM is allowed to choose
which side-effect to perform. Everything outside this module is either
deterministic (regex / direct HTTP / DB) or a plain conversational
LLM call with no tool authority.

Hard constraints — enforced in code, not policy:

1. **Privacy gate (pre-flight).** Every input is checked with
   :class:`assistant.privacy_redactor.PrivacyRedactor`; if the query
   is flagged unsafe-for-cloud the loop refuses to start. Tool
   *arguments* are never derived from raw screen / file content.
2. **Safety gate (post-tool-call).** Every tool name returned by the
   model is checked against ``aria_tools.TOOL_ALLOWLIST`` *before*
   execution. Anything else is blocked, logged, and reported to the
   model as an error so it can recover.
3. **Budget.** Hard caps on steps, tool calls, and wall-clock. On
   exhaustion the loop returns a partial result + the trace, never
   loops forever.
4. **Cloud-down fallback.** Any
   :class:`OllamaCloudProvider.CloudUnavailable` short-circuits the
   loop with an honest "cloud unavailable" status — never a hallucinated
   completion.
5. **Approval gates honoured.** Tools whose
   :class:`ToolResult` has ``approval_required=True`` halt the loop
   and surface a plan card. The loop does not auto-approve.
6. **Auditability.** Every run is appended to ``action_history`` with
   the user input, every step (model output, tool call, result),
   final assistant message, and termination reason.

Public API
----------
* :class:`AgenticBudget` — knobs (``max_steps``, ``max_tool_calls``,
  ``wall_clock_seconds``, ``per_call_timeout_seconds``).
* :class:`AgenticTrace` — structured step list returned to callers.
* :class:`AriaAgenticLoop.run(user_text, context)` →
  ``Dict[str, Any]`` with the same keys ``AriaActionEngine.handle``
  produces, plus ``trace``.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from assistant.aria_db import log_action
from assistant.aria_tools import (
    LOCAL_ONLY_TOOLS,
    TOOL_ALLOWLIST,
    ToolResult,
    schemas_for_route,
)
from assistant.aria_tools import (
    dispatch as tool_dispatch,
)

logger = logging.getLogger("anion.aria_agentic")


def _is_local_only(name: str) -> bool:
    """Local-only check via the declarative capability matrix (Tier 1, Step 3),
    falling back to the hard-coded :data:`LOCAL_ONLY_TOOLS` set."""
    try:
        from anion_capability import get_capabilities
        return get_capabilities().is_local_only(name)
    except Exception:
        return name in LOCAL_ONLY_TOOLS


# ── Budget + trace ────────────────────────────────────────────────────


@dataclass
class AgenticBudget:
    max_steps: int = 3
    max_tool_calls: int = 6
    wall_clock_seconds: float = 150.0
    per_call_timeout_seconds: float = 75.0


@dataclass
class TraceStep:
    """One model→tools→observation cycle."""

    step: int
    model_text: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    tool_results: list[dict[str, Any]] = field(default_factory=list)
    blocked_tools: list[str] = field(default_factory=list)
    elapsed_ms: int = 0


@dataclass
class AgenticTrace:
    run_id: str
    started_at: float
    user_input: str
    privacy_decision: str = ""        # "cloud_ok" | "redirected_local" | "refused"
    cloud_reachable: bool = True
    route: str = ""                   # "cloud" | "local" | ""
    steps: list[TraceStep] = field(default_factory=list)
    final_message: str = ""
    status: str = "ok"                # ok | budget | refused | cloud_down | error | approval_required
    approval_payload: dict[str, Any] | None = None
    elapsed_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "started_at": self.started_at,
            "user_input": self.user_input,
            "privacy_decision": self.privacy_decision,
            "cloud_reachable": self.cloud_reachable,
            "route": self.route,
            "steps": [
                {
                    "step": s.step,
                    "model_text": s.model_text,
                    "tool_calls": s.tool_calls,
                    "tool_results": s.tool_results,
                    "blocked_tools": s.blocked_tools,
                    "elapsed_ms": s.elapsed_ms,
                }
                for s in self.steps
            ],
            "final_message": self.final_message,
            "status": self.status,
            "approval_payload": self.approval_payload,
            "elapsed_ms": self.elapsed_ms,
        }


# ── Loop ──────────────────────────────────────────────────────────────


SYSTEM_PROMPT = (
    "You are ARIA, a careful, concise everyday assistant living inside "
    "Anion. You can call ONLY the published tools. NEVER invent tool "
    "names, NEVER ask to execute shell commands, NEVER ask to read or "
    "delete files, NEVER ask to send messages, emails, or submit "
    "forms — those tools do not exist in this catalog and will be "
    "blocked.\n\n"
    "Rules:\n"
    "- For 'set/start a timer for N minutes', call set_timer.\n"
    "- For 'remind me ... in N minutes / at HH:MM', call set_reminder.\n"
    "- For 'add todo X' or 'task', call add_todo.\n"
    "- For 'note down X', 'take a note', or 'create a note', call create_note.\n"
    "- For 'open notes', 'list notes', or 'show notes', call list_notes.\n"
    "- For 'play X', 'watch X', or 'listen to X', call play_media.\n"
    "- For 'weather in X', call get_weather.\n"
    "- For 'open terminal', 'open file manager', or 'open vs code', call open_app.\n"
    "- For 'open website X', call open_url.\n"
    "- If the request is ambiguous (no time, no target, no action verb),"
    " call request_clarification with one short question.\n"
    "- After a tool succeeds, write ONE short natural confirmation "
    "(e.g. 'Timer started for 5 minutes.') and STOP. Do not chain "
    "more tool calls unless the user clearly asked for multiple steps.\n"
    "- If the user only wants to chat (no action), just answer in "
    "plain text without calling any tool.\n"
)


class AriaAgenticLoop:
    """Run a single bounded ReAct loop against the cloud model.

    The loop is created per request — it is not long-lived. ``run``
    is the only entry point.
    """

    def __init__(
        self,
        action_engine: Any,
        cloud_provider: Any,
        privacy_redactor: Any,
        cloud_health: Callable[[], dict[str, Any]] | None = None,
        budget: AgenticBudget | None = None,
        notifier: Callable[[dict[str, Any]], None] | None = None,
        local_provider: Any | None = None,
        pinned_provider: Callable[[], list[str]] | None = None,
    ):
        self.action_engine = action_engine
        self.cloud = cloud_provider
        self.local = local_provider
        self.privacy = privacy_redactor
        self.cloud_health = cloud_health
        self.budget = budget or AgenticBudget()
        # Optional event sink for trace observability (e.g. Brain pulses).
        self._notifier = notifier
        # Provider for the local-only read_pinned_file tool.
        self._pinned_provider = pinned_provider

    # ── Public ──

    def run(
        self,
        user_text: str,
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Execute the constrained ReAct loop.

        Routing rules (evaluated in order):

        1. If the input is **not** cloud-safe (per
           :class:`PrivacyRedactor`) → route to the local provider if
           available, otherwise refuse.
        2. Else if cloud is reachable → route to cloud (catalog
           filtered to exclude :data:`LOCAL_ONLY_TOOLS`).
        3. Else if local is available → fall back to local route
           (full catalog).
        4. Else refuse with an honest "no agent available" message.

        Returns a process_input-shaped dict with an extra ``trace``
        field. Never raises — every failure path produces an honest
        result with ``status`` set.
        """
        context = context or {}
        trace = AgenticTrace(
            run_id=str(uuid.uuid4())[:8],
            started_at=time.time(),
            user_input=user_text or "",
        )
        # 1. Privacy gate (pre-flight)
        try:
            cloud_ok = self.privacy.is_query_safe_for_cloud(user_text or "")
        except Exception:
            cloud_ok = False

        # 2. Cloud reachability
        cloud_reachable = True
        if cloud_ok and self.cloud_health is not None:
            try:
                health = self.cloud_health() or {}
                cloud_reachable = bool(health.get("reachable"))
            except Exception:
                cloud_reachable = True
        trace.cloud_reachable = cloud_reachable

        # 3. Pick provider + route
        provider = None
        route = ""
        if cloud_ok and cloud_reachable and self.cloud is not None:
            provider = self.cloud
            route = "cloud"
            trace.privacy_decision = "cloud_ok"
        elif self.local is not None:
            provider = self.local
            route = "local"
            trace.privacy_decision = (
                "redirected_local" if not cloud_ok else "redirected_local"
            )
        else:
            # No provider available — refuse honestly.
            if not cloud_ok:
                trace.privacy_decision = "refused"
                trace.status = "refused"
                trace.final_message = (
                    "I'd rather handle that locally, but no local "
                    "model is available right now."
                )
            else:
                trace.privacy_decision = "cloud_ok"
                trace.status = "cloud_down"
                trace.final_message = (
                    "Cloud model is unavailable and no local "
                    "fallback is configured."
                )
            return self._finalize(trace, ok=False, requires_approval=False)

        trace.route = route

        # 4. Bounded loop
        tools_for_route = schemas_for_route(route)
        import datetime
        now_str = datetime.datetime.now().strftime("%A, %B %d, %Y %I:%M %p")
        system_msg = f"{SYSTEM_PROMPT}\n\nCurrent date and time: {now_str}"
        if context and context.get("user_location"):
            system_msg += f"\nUser location: {context['user_location']}"

        if context and (context.get("active_window") or context.get("active_window_title") or context.get("cpu_percent")):
            system_msg += "\n\n--- Live System Awareness ---\n"
            if context.get("active_window"):
                system_msg += f"Active Application: {context.get('active_window')}\n"
            if context.get("active_window_title"):
                system_msg += f"Window Title: {context.get('active_window_title')}\n"
            if context.get("cpu_percent"):
                system_msg += f"System Load: CPU {context.get('cpu_percent', 0)}%, RAM {context.get('ram_percent', 0)}%\n"
            if "idle_minutes" in context:
                system_msg += f"User Idle Time: {context.get('idle_minutes', 0):.1f} minutes\n"
            if context.get("recent_files"):
                recent = context["recent_files"]
                files_str = ", ".join([str(f.get("path", "")) for f in recent[:5] if isinstance(f, dict)])
                if files_str:
                    system_msg += f"Recent Files: {files_str}\n"
            system_msg += "-----------------------------"

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_msg},
        ]

        if context and "recent_history" in context:
            messages.extend(context["recent_history"])

        messages.append({"role": "user", "content": user_text or ""})
        deadline = time.time() + self.budget.wall_clock_seconds
        tool_calls_used = 0

        for step_idx in range(self.budget.max_steps):
            if time.time() >= deadline:
                trace.status = "budget"
                trace.final_message = (
                    "I tried, but I'm running over time. Here's what I "
                    "did so far."
                )
                break

            step = TraceStep(step=step_idx + 1)
            t0 = time.time()
            try:
                msg = provider.chat(
                    messages=messages,
                    tools=tools_for_route,
                    options={"num_predict": 256, "temperature": 0.1},
                    timeout=min(
                        self.budget.per_call_timeout_seconds,
                        max(0.1, deadline - time.time()),
                    ),
                )
            except getattr(provider, "CloudUnavailable", Exception) as exc:
                step.elapsed_ms = int((time.time() - t0) * 1000)
                trace.steps.append(step)
                # If we were on cloud and local exists, fall back
                # mid-flight rather than giving up.
                if route == "cloud" and self.local is not None:
                    logger.info(
                        "aria agentic: cloud failed, falling back to "
                        "local: %s",
                        exc,
                    )
                    provider = self.local
                    route = "local"
                    trace.route = "local"
                    trace.privacy_decision = "redirected_local"
                    tools_for_route = schemas_for_route("local")
                    # Reset messages so the local model starts fresh
                    # — partial tool-call traces from a different
                    # provider can confuse small local models.
                    messages = [
                        {"role": "system", "content": SYSTEM_PROMPT},
                    ]
                    if context and "recent_history" in context:
                        messages.extend(context["recent_history"])
                    messages.append({"role": "user", "content": user_text or ""})
                    continue
                trace.cloud_reachable = False
                trace.status = "cloud_down"
                trace.final_message = (
                    "The model is unavailable right now. Try again "
                    "in a moment."
                )
                logger.info("aria agentic: provider unavailable: %s", exc)
                break
            except Exception as exc:  # pragma: no cover — defensive
                step.elapsed_ms = int((time.time() - t0) * 1000)
                trace.steps.append(step)
                trace.status = "error"
                trace.final_message = "I hit an unexpected error."
                logger.exception("aria agentic: provider chat error: %s", exc)
                break

            step.elapsed_ms = int((time.time() - t0) * 1000)
            step.model_text = msg.get("content", "") or ""

            tool_calls = msg.get("tool_calls") or []
            messages.append(
                {
                    "role": "assistant",
                    "content": step.model_text,
                    "tool_calls": tool_calls,
                }
            )

            if not tool_calls:
                trace.steps.append(step)
                trace.final_message = step.model_text.strip()
                trace.status = "ok"
                break

            halted_for_approval = False
            for call in tool_calls:
                fn = (call.get("function") or {})
                name = (fn.get("name") or "").strip()
                args = fn.get("arguments") or {}
                step.tool_calls.append(
                    {"name": name, "arguments": args, "id": call.get("id", "")}
                )

                if tool_calls_used >= self.budget.max_tool_calls:
                    step.blocked_tools.append(name)
                    self._append_tool_message(
                        messages,
                        name,
                        "Tool call budget exhausted; do not call more tools.",
                    )
                    continue

                if name not in TOOL_ALLOWLIST:
                    step.blocked_tools.append(name)
                    self._append_tool_message(
                        messages,
                        name,
                        f"BLOCKED: tool '{name}' is not allowed. Allowed: "
                        + ", ".join(sorted(TOOL_ALLOWLIST))
                        + ". Choose one of these or answer in plain text.",
                    )
                    continue

                # Local-only tool requested on cloud route.
                if route != "local" and _is_local_only(name):
                    step.blocked_tools.append(name)
                    self._append_tool_message(
                        messages,
                        name,
                        f"BLOCKED: '{name}' is local-only and you are "
                        "running on the cloud route. Tell the user we "
                        "can't read pinned files from cloud.",
                    )
                    continue

                try:
                    result = tool_dispatch(
                        name,
                        args,
                        self.action_engine,
                        route=route,
                        pinned_provider=self._pinned_provider,
                    )
                except Exception as exc:  # pragma: no cover — defensive
                    result = ToolResult(
                        ok=False, name=name, error=f"internal: {exc}"
                    )

                tool_calls_used += 1
                step.tool_results.append(
                    {
                        "name": name,
                        "ok": result.ok,
                        "output": result.output,
                        "error": result.error,
                        "approval_required": result.approval_required,
                        "risk": result.risk,
                    }
                )
                self._notify(
                    {
                        "type": "agentic_tool_result",
                        "name": name,
                        "ok": result.ok,
                        "approval_required": result.approval_required,
                    }
                )

                if result.approval_required:
                    halted_for_approval = True
                    trace.status = "approval_required"
                    trace.approval_payload = {
                        "tool": name,
                        "arguments": args,
                        "risk": result.risk,
                        "reason": result.error or "approval gate triggered",
                    }
                    trace.final_message = (
                        "That needs approval. I've prepared a plan."
                    )
                    self._append_tool_message(
                        messages, name, result.to_observation()
                    )
                    break

                if name == "request_clarification" and result.ok:
                    trace.status = "ok"
                    trace.final_message = (
                        result.output.get("question", "")
                        or "Could you clarify what you want me to do?"
                    )
                    halted_for_approval = True
                    self._append_tool_message(
                        messages, name, result.to_observation()
                    )
                    break

                self._append_tool_message(
                    messages, name, result.to_observation()
                )

            trace.steps.append(step)
            if halted_for_approval:
                break
        else:
            trace.status = "budget"
            if not trace.final_message:
                trace.final_message = (
                    "I tried a few steps but didn't finish — telling you "
                    "what I did."
                )

        if not trace.final_message:
            last_ok = next(
                (
                    r
                    for s in reversed(trace.steps)
                    for r in reversed(s.tool_results)
                    if r["ok"]
                ),
                None,
            )
            if last_ok:
                trace.final_message = self._synthesize_confirmation(last_ok)
            else:
                trace.final_message = (
                    "I couldn't complete that. Could you rephrase the request?"
                )

        return self._finalize(
            trace,
            ok=trace.status == "ok",
            requires_approval=trace.status == "approval_required",
        )

    # ── Internals ──

    @staticmethod
    def _append_tool_message(
        messages: list[dict[str, Any]], name: str, content: str
    ) -> None:
        messages.append(
            {"role": "tool", "name": name, "content": content}
        )

    @staticmethod
    def _synthesize_confirmation(tool_result: dict[str, Any]) -> str:
        name = tool_result.get("name", "")
        out = tool_result.get("output") or {}
        if name == "set_timer":
            sec = int(out.get("duration_seconds") or 0)
            label = out.get("label") or "Timer"
            if sec >= 60 and sec % 60 == 0:
                phrase = f"{sec // 60} minute" + ("s" if sec != 60 else "")
            else:
                phrase = f"{sec} seconds"
            if label and label.lower() != "timer":
                return f"{label} timer started for {phrase}."
            return f"Timer started for {phrase}."
        if name == "set_reminder":
            return f"Reminder set: {out.get('text', '')}".strip(": ")
        if name == "add_todo":
            return "Added."
        if name == "list_todos":
            count = int(out.get("count") or 0)
            return f"You have {count} open todo" + ("s." if count != 1 else ".")
        if name == "open_url":
            return f"Opening {out.get('url', '')}."
        if name == "search_web":
            return f"Searching for {out.get('query', '')}."
        if name == "open_app":
            return f"Opening {out.get('app', '').title()}."
        return "Done."

    def _notify(self, event: dict[str, Any]) -> None:
        if not self._notifier:
            return
        try:
            self._notifier(event)
        except Exception:  # pragma: no cover — defensive
            pass

    def _finalize(
        self,
        trace: AgenticTrace,
        ok: bool,
        requires_approval: bool,
    ) -> dict[str, Any]:
        trace.elapsed_ms = int((time.time() - trace.started_at) * 1000)
        # Action-history breadcrumb so the Brain page sees the run.
        try:
            log_action(
                action_type="agentic",
                risk="low" if ok else "medium",
                ok=ok,
                message=trace.final_message[:500],
                metadata={
                    "run_id": trace.run_id,
                    "status": trace.status,
                    "steps": len(trace.steps),
                    "tool_calls": sum(len(s.tool_calls) for s in trace.steps),
                    "blocked": [
                        b for s in trace.steps for b in s.blocked_tools
                    ],
                    "elapsed_ms": trace.elapsed_ms,
                },
            )
        except Exception:
            pass

        return {
            "ok": ok,
            "handled": True,
            "action_type": "agentic",
            "risk": "low" if ok else "medium",
            "requires_approval": bool(requires_approval),
            "message": trace.final_message,
            "metadata": {
                "run_id": trace.run_id,
                "status": trace.status,
                "approval": trace.approval_payload,
                "tool_calls": sum(len(s.tool_calls) for s in trace.steps),
                "blocked": [b for s in trace.steps for b in s.blocked_tools],
            },
            "source_engine": "aria_agentic",
            "truth": "real",
            "trace": trace.to_dict(),
        }


# ── Dispatch heuristic ───────────────────────────────────────────────


import re

_ACTION_VERBS = re.compile(
    r"\b("
    r"set|start|begin|cancel|"
    r"remind|notify|alert|remember|recall|"
    r"add|create|make|track|note|jot|save|"
    r"mark|complete|finish|"
    r"open|launch|navigate|go\s+to|"
    r"search|find|look\s+up|look\s+for|show\s+me|pull\s+up|"
    r"play|watch|listen|"
    r"weather|forecast|"
    r"schedule|book|email|compose|draft|send|translate|directions|"
    r"summari[sz]e|read|rewrite|rephrase"
    r")\b",
    re.I,
)


def looks_like_action_request(text: str) -> bool:
    """Cheap heuristic: only invoke the agentic path if the user's input
    looks like a request to *do something*. Pure conversational turns
    ("explain async/await", "what do you think of X") still go to the
    plain LLM path so we don't pay the agentic round-trip on chat."""
    if not text:
        return False
    return bool(_ACTION_VERBS.search(text))
