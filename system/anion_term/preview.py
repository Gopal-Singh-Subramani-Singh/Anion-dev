"""anion_term.preview — risk-aware preview gate before destructive actions.

The terminal's job is to be helpful AND safe. When a user (or an LLM
through tool-calling) is about to run something destructive — `rm -rf`,
`git reset --hard`, `DROP TABLE`, a tool call that wipes a directory —
the terminal should:

  1. Classify the risk (low / medium / high) deterministically when
     possible.
  2. For high-risk actions, ask the local model to summarise what the
     action will do in plain English so the user can read the
     consequence rather than parsing flags.
  3. Hand the caller a Preview struct that says:
       * what the risk is,
       * a one-paragraph plain-English summary,
       * whether confirmation is required,
       * which tokens / patterns triggered the classification.

This module does NOT execute anything. The terminal (or the
``anion_term.tools.chat_with_tools`` loop) decides what to do with
the Preview — usually: render to the user, await confirmation, then
proceed or abort.

Two entry points:

  preview_shell_command(cmd, *, cwd="", env=None, ...) -> Preview
    For raw shell commands the user typed.

  preview_tool_call(name, arguments, risk_hint=None, ...) -> Preview
    For tool calls produced by the LLM. ``risk_hint`` lets the
    caller pass aria_tools.RISK_TIERS[name] so we don't re-classify
    something already known.

Deterministic classification first; the LLM is used only when the
rule layer is uncertain or when high-risk actions need a plain-
English summary the user can read.
"""

from __future__ import annotations

import logging
import os
import re
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

# Sibling imports.
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_SYSTEM_DIR = os.path.dirname(_THIS_DIR)
if _SYSTEM_DIR not in sys.path:
    sys.path.insert(0, _SYSTEM_DIR)

logger = logging.getLogger("anion.term.preview")


# ── Public dataclasses ────────────────────────────────────────────────


# Risk levels are strings (not enums) so they survive JSON round-trips
# through the HTTP bridge and tests don't have to import enums.
RISK_LOW = "low"
RISK_MEDIUM = "medium"
RISK_HIGH = "high"

_RISK_RANK = {RISK_LOW: 0, RISK_MEDIUM: 1, RISK_HIGH: 2}


def _max_risk(*risks: str) -> str:
    """Return the highest-ranked of the given risks."""
    if not risks:
        return RISK_LOW
    return max(risks, key=lambda r: _RISK_RANK.get(r, 0))


@dataclass(frozen=True)
class Preview:
    """The result of previewing a command or tool call.

    Fields:
      risk:         "low" | "medium" | "high".
      summary:      One-paragraph plain-English description of the
                    effect. Always present, even for low-risk actions
                    (helps the UI show consistent affordances).
      requires_confirmation: True iff the caller should pause and
                    surface a confirm/cancel UI before executing. Always
                    True for high-risk; sometimes True for medium.
      reasons:      Short tuple of token/pattern names that drove the
                    classification (e.g. "rm_rf", "force_push",
                    "writes_to_root"). The UI can render these as chips.
      target_kind:  "shell" | "tool" — what was previewed.
      target_name:  The command's first token, or the tool name.
      source:       "rule" | "llm" | "fallback" — how the summary was
                    produced. Risk classification is always rule-based.
      elapsed_ms:   Time spent building this preview.
    """

    risk: str
    summary: str
    requires_confirmation: bool
    reasons: tuple[str, ...] = ()
    target_kind: str = "shell"
    target_name: str = ""
    source: str = "rule"
    elapsed_ms: int = 0


# ── Rule-layer: deterministic risk patterns ───────────────────────────


# Each entry: (compiled_regex, risk_level, reason_tag, plain_summary).
# Matched against the FULL command string (not just the first token).
# Order matters — first match wins, so put more-specific patterns first.
_SHELL_RISK_PATTERNS: tuple[tuple[re.Pattern[str], str, str, str], ...] = (
    # Catastrophic — always high.
    (re.compile(r"\brm\s+(?:-[a-zA-Z]*r[a-zA-Z]*f|-[a-zA-Z]*f[a-zA-Z]*r)\b\s+/(?:\s|$)"),
     RISK_HIGH, "rm_rf_root",
     "Recursively force-deletes the entire root filesystem. This will destroy the system."),
    (re.compile(r":\(\)\s*\{\s*:\|:&"),
     RISK_HIGH, "fork_bomb",
     "Fork bomb — exhausts system process table and freezes the machine."),
    (re.compile(r"\bdd\s+(?:.*\bof=/dev/(?:sda|nvme0n1|disk\d)|.*\bif=/dev/(?:zero|random|urandom)\b.*\bof=)"),
     RISK_HIGH, "dd_to_disk",
     "Writes raw bytes directly to a block device — can wipe drives or filesystems."),
    (re.compile(r"\bmkfs(?:\.\w+)?\s+/dev/"),
     RISK_HIGH, "mkfs",
     "Reformats a block device — destroys all data on that device."),
    (re.compile(r"\b(?:DROP\s+(?:TABLE|DATABASE|SCHEMA))|\bTRUNCATE\s+TABLE\b", re.IGNORECASE),
     RISK_HIGH, "sql_drop",
     "Drops or truncates a database object — irreversible data loss."),
    (re.compile(r"\bgit\s+push\s+(?:.*\s+)?(?:-f|--force(?!-with-lease))\b"),
     RISK_HIGH, "git_force_push",
     "Force-pushes a branch — can overwrite shared history for other collaborators. "
     "Prefer --force-with-lease."),
    (re.compile(r"\bgit\s+reset\s+--hard\b"),
     RISK_HIGH, "git_reset_hard",
     "Discards every uncommitted change in the working tree and index."),
    (re.compile(r"\bgit\s+clean\s+-[a-z]*[fdx]"),
     RISK_HIGH, "git_clean",
     "Deletes untracked files (and ignored ones with -x) from the working tree."),
    (re.compile(r"\brm\s+(?:-[a-zA-Z]+\s+)?(?:~|[\"']?\$\{?HOME\}?[\"']?)(?=\s|$|/)"),
     RISK_HIGH, "rm_home",
     "Recursively deletes the user's home directory."),
    (re.compile(r"\bchmod\s+-R\s+777\s+/"),
     RISK_HIGH, "chmod_777_root",
     "Sets world-writable permissions on the root filesystem — security disaster."),
    (re.compile(r"\bsudo\s+rm\s+-r"),
     RISK_HIGH, "sudo_rm_recursive",
     "Recursive deletion with elevated privileges. Triple-check the path."),
    (re.compile(r"\b(?:shutdown|reboot|poweroff|halt)\b"),
     RISK_HIGH, "system_power",
     "Initiates system power-off / reboot — interrupts any unsaved work."),
    # Medium — anything that mutates state but not catastrophically.
    (re.compile(r"\brm\s+-[a-zA-Z]*r[a-zA-Z]*\b"),
     RISK_MEDIUM, "rm_recursive",
     "Recursively deletes a directory tree."),
    (re.compile(r"\brm\s+-[a-zA-Z]*f[a-zA-Z]*\b"),
     RISK_MEDIUM, "rm_force",
     "Forced delete — bypasses prompts."),
    (re.compile(r"^\s*rm\s+"),
     RISK_MEDIUM, "rm",
     "Deletes one or more files."),
    (re.compile(r"\bsudo\b"),
     RISK_MEDIUM, "sudo",
     "Runs with elevated privileges."),
    (re.compile(r"\bgit\s+(?:push|commit\s+--amend|rebase)\b"),
     RISK_MEDIUM, "git_history",
     "Modifies git history or remote state."),
    (re.compile(r"\b(?:apt|apt-get|dnf|yum|pacman|snap|flatpak)\s+(?:install|remove|purge|update|upgrade)\b"),
     RISK_MEDIUM, "package_manager",
     "Modifies system packages."),
    (re.compile(r"^\s*(?:>\s*\S+|.*\s>\s*/(?:dev|etc|proc|sys|var|usr)\b)"),
     RISK_MEDIUM, "redirect_to_system",
     "Redirects output to a system path — may overwrite system files."),
    (re.compile(r"\b(?:curl|wget)\s+[^|]*\|\s*(?:bash|sh|zsh|python\d?)\b"),
     RISK_HIGH, "curl_pipe_shell",
     "Pipes downloaded code straight into a shell — runs whatever the remote serves."),
    (re.compile(r"\b(?:systemctl|service)\s+(?:start|stop|restart|reload|enable|disable|mask)\b"),
     RISK_MEDIUM, "service_state",
     "Changes system service state."),
    (re.compile(r"\b(?:kill|pkill|killall)\s+-9\b"),
     RISK_MEDIUM, "kill_9",
     "Sends SIGKILL — process cannot clean up."),
    (re.compile(r"\bmv\s+\S+\s+/(?:dev|etc|proc|sys|var|usr)\b"),
     RISK_MEDIUM, "mv_to_system",
     "Moves a file into a system directory."),
    (re.compile(r"\bchmod\s+-R\b"),
     RISK_MEDIUM, "chmod_recursive",
     "Recursively changes file permissions."),
)


def _classify_shell_command(cmd: str) -> tuple[str, list[str], str]:
    """Return (risk, reasons, summary) for a shell command.

    Always returns; never raises. Empty / whitespace-only input is
    treated as low-risk (nothing happens).
    """
    text = (cmd or "").strip()
    if not text:
        return RISK_LOW, [], "(empty command — nothing to run)"

    matched: list[tuple[str, str, str]] = []
    for pattern, risk, tag, summary in _SHELL_RISK_PATTERNS:
        if pattern.search(text):
            matched.append((risk, tag, summary))

    if not matched:
        # No risky pattern; default low-risk.
        first = text.split(maxsplit=1)[0]
        return RISK_LOW, [], f"Runs `{first}` — no risky patterns detected."

    # Aggregate: highest-risk wins; concatenate summaries for clarity.
    risks = [m[0] for m in matched]
    tags = [m[1] for m in matched]
    summaries = [m[2] for m in matched]
    final_risk = _max_risk(*risks)
    # Deduplicate summaries while preserving order (a single command can
    # match multiple patterns, e.g. `sudo rm -rf /home`).
    seen: set = set()
    deduped: list[str] = []
    for s in summaries:
        if s not in seen:
            seen.add(s)
            deduped.append(s)
    summary = " ".join(deduped)
    return final_risk, tags, summary


# ── Tool-call risk classification ─────────────────────────────────────


# Default per-tool risks for cases where the caller doesn't supply a
# hint. Mirrors aria_tools.RISK_TIERS naming so adapters can map 1:1.
_DEFAULT_TOOL_RISK: dict[str, str] = {
    # Read-only / informational.
    "read_pinned_file": RISK_LOW,
    "search_web": RISK_LOW,
    "get_weather": RISK_LOW,
    "request_clarification": RISK_LOW,
    "open_url": RISK_LOW,
    "open_app": RISK_LOW,
    # State-changing but reversible.
    "set_timer": RISK_LOW,
    "add_todo": RISK_LOW,
    "set_reminder": RISK_LOW,
    # Destructive.
    "delete_todo": RISK_MEDIUM,
    "remove_reminder": RISK_MEDIUM,
    "cancel_timer": RISK_MEDIUM,
}


def _summarise_tool(name: str, arguments: dict[str, Any]) -> str:
    """Produce a deterministic plain-English summary for known tools."""
    if name == "set_timer":
        dur = arguments.get("duration_seconds", "?")
        label = arguments.get("label", "Timer")
        return f"Will start a timer named '{label}' for {dur} seconds."
    if name == "set_reminder":
        text = arguments.get("text", "")[:80]
        when = arguments.get("when_iso") or arguments.get("in_seconds") or "later"
        return f"Will create a reminder \"{text}\" at {when}."
    if name == "add_todo":
        text = arguments.get("text", "")[:80]
        return f"Will add a todo: \"{text}\"."
    if name == "open_url":
        url = arguments.get("url", "")
        return f"Will open the URL: {url}"
    if name == "open_app":
        app = arguments.get("app_name") or arguments.get("name") or "?"
        return f"Will launch the app '{app}'."
    if name == "search_web":
        q = arguments.get("query", "")[:80]
        return f"Will search the web for: {q!r}"
    if name == "get_weather":
        return "Will fetch the local weather (read-only)."
    if name == "read_pinned_file":
        path = arguments.get("path", "?")
        return f"Will read the pinned file: {path}"
    if name == "request_clarification":
        q = arguments.get("question", "")[:80]
        return f"Will ask the user: {q!r}"
    # Generic tools: list the args briefly.
    if not arguments:
        return f"Will call tool '{name}' (no arguments)."
    keys = ", ".join(list(arguments.keys())[:4])
    return f"Will call tool '{name}' with arguments [{keys}]."


# ── LLM tier (optional, for high-risk shell commands) ─────────────────


_model_provider_lock = threading.Lock()
_model_provider: Callable[[], Any | None] | None = None


def set_model_provider(provider: Callable[[], Any | None] | None) -> None:
    """Override the model used for plain-English summaries. None resets."""
    global _model_provider
    with _model_provider_lock:
        _model_provider = provider


def _default_model_provider() -> Any | None:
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


_PREVIEW_SYSTEM_PROMPT = (
    "You are a careful Linux shell preview generator. Given one shell "
    "command, write a single short paragraph (under 60 words) "
    "describing exactly what it will do, focusing on side effects: "
    "what files / directories / services / permissions / processes "
    "are affected. Do not give advice. Do not warn the user — that's "
    "handled separately. Do not wrap output in backticks. Output the "
    "paragraph and nothing else."
)


def _model_summarise(handle: Any, cmd: str, cwd: str, timeout: float) -> str | None:
    holder: dict[str, Any] = {"raw": None, "exc": None}
    done = threading.Event()

    def _run() -> None:
        try:
            try:
                holder["raw"] = handle.complete(
                    f"cwd: {cwd or '(unknown)'}\n$ {cmd}\n",
                    system=_PREVIEW_SYSTEM_PROMPT,
                    options={"temperature": 0.1, "num_predict": 120},
                )
            except TypeError:
                holder["raw"] = handle.complete(f"$ {cmd}")
        except Exception as exc:  # pragma: no cover
            holder["exc"] = exc
        finally:
            done.set()

    th = threading.Thread(target=_run, daemon=True, name="anion_term.preview.complete")
    th.start()
    if not done.wait(timeout=max(0.1, float(timeout) + 0.5)):
        return None
    if holder["exc"] is not None:
        return None
    raw = holder["raw"]
    if not isinstance(raw, str):
        return None
    text = raw.strip().strip("`").strip()
    if len(text) > 600:
        text = text[:597].rsplit(" ", 1)[0] + "…"
    return text or None


# ── Public API ────────────────────────────────────────────────────────


def preview_shell_command(
    cmd: str,
    *,
    cwd: str = "",
    use_llm_for_high_risk: bool = True,
    timeout: float = 2.5,
    model: Any | None = None,
) -> Preview:
    """Classify and summarise a shell command before running it.

    Behaviour:
      * Empty / whitespace cmd → low risk, no confirmation, source=rule.
      * Risk classification is ALWAYS rule-based (deterministic).
      * Summary is rule-based by default. For high-risk commands, if
        ``use_llm_for_high_risk`` is True and a model is available, we
        replace the rule summary with a model-written one (under 60
        words, time-bounded). Falls back to the rule summary if the
        model is unavailable or slow.
      * Confirmation is required for medium and high risk.
    """
    started = time.monotonic()
    text = (cmd or "").strip()
    first_token = text.split(maxsplit=1)[0] if text else ""

    risk, reasons, rule_summary = _classify_shell_command(text)
    requires_confirmation = risk in (RISK_MEDIUM, RISK_HIGH)

    summary = rule_summary
    source = "rule"

    if risk == RISK_HIGH and use_llm_for_high_risk:
        handle = _resolve_model(model)
        if handle is not None:
            llm_text = _model_summarise(handle, text, cwd, timeout)
            if llm_text:
                # Combine: keep the rule summary's risk-tagged sentence
                # at the front, append the LLM elaboration. Keeps the
                # safety-relevant text in front of the eyes.
                summary = f"{rule_summary} {llm_text}"
                source = "llm"

    return Preview(
        risk=risk,
        summary=summary,
        requires_confirmation=requires_confirmation,
        reasons=tuple(reasons),
        target_kind="shell",
        target_name=first_token,
        source=source,
        elapsed_ms=int((time.monotonic() - started) * 1000),
    )


def preview_tool_call(
    name: str,
    arguments: dict[str, Any] | None = None,
    *,
    risk_hint: str | None = None,
) -> Preview:
    """Classify and summarise a tool call.

    Args:
      name:       The tool name the model wants to call.
      arguments:  The structured arguments (already parsed).
      risk_hint:  Optional caller-supplied risk classification (e.g.
                  ``aria_tools.RISK_TIERS[name]``). When given, this
                  takes precedence over our internal default. Useful
                  because aria_tools has the authoritative risk map
                  for ARIA tools.

    Returns a Preview. Tool previews never use the LLM — the tool's
    arguments are already structured, so a deterministic summary is
    the right behaviour.
    """
    started = time.monotonic()
    args = dict(arguments or {})

    if risk_hint and risk_hint.lower() in _RISK_RANK:
        risk = risk_hint.lower()
    else:
        risk = _DEFAULT_TOOL_RISK.get(name, RISK_LOW)

    summary = _summarise_tool(name, args)
    requires_confirmation = risk in (RISK_MEDIUM, RISK_HIGH)

    return Preview(
        risk=risk,
        summary=summary,
        requires_confirmation=requires_confirmation,
        reasons=(f"tool:{name}",),
        target_kind="tool",
        target_name=name,
        source="rule",
        elapsed_ms=int((time.monotonic() - started) * 1000),
    )


__all__ = [
    "Preview",
    "RISK_LOW",
    "RISK_MEDIUM",
    "RISK_HIGH",
    "preview_shell_command",
    "preview_tool_call",
    "set_model_provider",
]
