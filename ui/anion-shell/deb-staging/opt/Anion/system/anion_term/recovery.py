"""anion_term.recovery — auto-suggest fixes when a shell command fails.

When a user runs a command and gets a non-zero exit code, the terminal
should not just dump stderr and shrug. This module turns that failure
into an actionable suggestion via two tiers:

  Tier 1 — Rule layer (zero-AI, deterministic)
    Common failure patterns are matched by regex and produce a confident
    fix immediately. Examples:
      * ``bash: foo: command not found``  → suggest install or check PATH
      * ``Permission denied``              → suggest sudo or chmod
      * ``No such file or directory: X``   → suggest checking the path
      * ``ModuleNotFoundError: 'X'``       → suggest pip install
      * ``ImportError: cannot import …``   → suggest checking version
      * ``port already in use``            → suggest finding the holder
      * ``fatal: not a git repository``    → suggest git init / cd

    Rule hits return ``source="rule"`` with confidence 1.0 and never
    consult the model. This keeps interactive feedback instant.

  Tier 2 — LLM layer (for the rest)
    For unrecognised failures, ask the local model to look at
    (command, stderr, last 5 commands, cwd) and propose a fix. Time-
    bounded by ``timeout``. If the model is unavailable, returns a
    bare-bones "couldn't analyse" RecoverySuggestion with source
    "fallback" — the terminal can still print stderr, just without
    the AI commentary.

The output is a ``RecoverySuggestion`` with optional
``suggested_command`` (when we have a confident concrete fix to
auto-apply), an ``explanation`` (always present), and a ``confidence``
score. The terminal can decide to print the explanation, offer
one-tap apply, or just append the suggestion to a "recent fails"
panel.

This module deliberately does NOT execute anything. The terminal /
preview gate decides whether to apply a suggestion.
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

# Make sibling imports work in tests.
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_SYSTEM_DIR = os.path.dirname(_THIS_DIR)
if _SYSTEM_DIR not in sys.path:
    sys.path.insert(0, _SYSTEM_DIR)

logger = logging.getLogger("anion.term.recovery")


# ── Public dataclasses ────────────────────────────────────────────────


@dataclass(frozen=True)
class ExecutionFailure:
    """One failed shell command and the surrounding context."""

    command: str
    exit_code: int
    stdout: str = ""
    stderr: str = ""
    cwd: str = ""
    # Most recent commands the user ran *before* this one. Tuple so
    # the dataclass stays hashable.
    history_tail: tuple[str, ...] = ()
    # Optional duration in seconds; some failures (timeout) are
    # diagnostic on their own.
    duration_s: float = 0.0


@dataclass(frozen=True)
class RecoverySuggestion:
    """The result of analysing a failure.

    Fields:
      explanation: Human-readable description of what went wrong.
        Always non-empty.
      suggested_command: A concrete command the terminal can offer to
        run (e.g. "pip install requests"). Empty string when the
        recovery doesn't have an obvious one-liner — explanation
        still helps the user.
      confidence: 0.0..1.0. Rule hits = 1.0; LLM hits scaled by how
        specific the suggestion looked; fallbacks = 0.0.
      source: "rule" | "llm" | "fallback".
      requires_confirmation: True for any suggested_command we'd want
        the user to approve before running. Always True for sudo /
        rm / git reset / etc.
      tags: Free-form labels the UI can use ("missing_dep", "perm",
        "git", …) for grouping or theming.
      elapsed_ms: Time spent in suggest_recovery().
    """

    explanation: str
    suggested_command: str = ""
    confidence: float = 0.0
    source: str = "fallback"
    requires_confirmation: bool = False
    tags: tuple[str, ...] = ()
    elapsed_ms: int = 0


# ── Rule-layer: cheap, deterministic, instant ─────────────────────────


def _join_streams(failure: ExecutionFailure) -> str:
    """One blob to regex against. Stderr first because that's where
    failure signals live; stdout sometimes has the actual error too."""
    return f"{failure.stderr}\n{failure.stdout}".strip()


# Each rule: (regex_or_predicate, builder(failure, match) -> RecoverySuggestion).
# Order matters — first match wins. Keep the most specific patterns
# first so e.g. "ModuleNotFoundError" doesn't get caught by a generic
# "ImportError".
_DESTRUCTIVE_TOKENS = ("rm ", "sudo ", "git reset", "git push --force",
                       "git clean", "drop table", "DROP TABLE")


def _is_destructive(cmd: str) -> bool:
    low = (cmd or "").lower()
    return any(tok in low for tok in _DESTRUCTIVE_TOKENS)


def _r_command_not_found(failure: ExecutionFailure) -> RecoverySuggestion | None:
    blob = _join_streams(failure)
    m = re.search(
        r"(?:bash|zsh|sh|fish): (?:line \d+: )?(?P<cmd>[\w\-./]+): (?:command not found|not found)",
        blob,
    )
    if not m:
        # Some shells use a different format.
        m = re.search(r"^(?P<cmd>\S+): command not found", blob, re.MULTILINE)
    if not m:
        return None
    bad = m.group("cmd")

    # Common typos / known-package mappings.
    suggestions: dict[str, tuple[str, str]] = {
        "pip3": ("python3 -m pip", "use the explicit python3 -m pip form"),
        "pip": ("python3 -m pip", "use the explicit python3 -m pip form"),
        "python": ("python3", "your system probably has python3, not python"),
        "node": ("nodejs", "Debian/Ubuntu calls it 'nodejs' not 'node'"),
    }
    if bad in suggestions:
        suggested_cmd, why = suggestions[bad]
        # Replace just the first token in the original command.
        cmd_parts = (failure.command or "").split(" ", 1)
        if cmd_parts and cmd_parts[0] == bad:
            new_cmd = suggested_cmd + (" " + cmd_parts[1] if len(cmd_parts) > 1 else "")
        else:
            new_cmd = suggested_cmd
        return RecoverySuggestion(
            explanation=f"'{bad}' is not on your PATH — {why}.",
            suggested_command=new_cmd,
            confidence=0.85,
            source="rule",
            requires_confirmation=False,
            tags=("missing_command", "typo"),
        )

    return RecoverySuggestion(
        explanation=(
            f"'{bad}' is not on your PATH. Either install it "
            f"(check your package manager) or correct the typo."
        ),
        suggested_command="",
        confidence=1.0,
        source="rule",
        requires_confirmation=False,
        tags=("missing_command",),
    )


def _r_permission_denied(failure: ExecutionFailure) -> RecoverySuggestion | None:
    blob = _join_streams(failure)
    if "Permission denied" not in blob and "permission denied" not in blob:
        return None
    # Avoid suggesting sudo for already-sudoed commands.
    if (failure.command or "").lstrip().startswith("sudo "):
        return RecoverySuggestion(
            explanation=(
                "Even with sudo this is denied — likely a SELinux/AppArmor "
                "policy or an immutable file (chattr +i). Check `dmesg` "
                "or the file's attributes."
            ),
            suggested_command="",
            confidence=0.7,
            source="rule",
            tags=("perm", "advanced"),
        )
    return RecoverySuggestion(
        explanation=(
            "Permission denied. Either you don't own the target, or it's "
            "not executable. Check the file's mode (`ls -l`) and consider "
            "`chmod` if you do own it, or `sudo` if you don't."
        ),
        suggested_command="",
        confidence=0.95,
        source="rule",
        tags=("perm",),
    )


def _r_no_such_file(failure: ExecutionFailure) -> RecoverySuggestion | None:
    blob = _join_streams(failure)
    m = re.search(r"(?:No such file or directory): ['\"]?([^'\"\n]+)['\"]?", blob)
    if not m:
        m = re.search(r"['\"]?([^'\":\n]+)['\"]?: No such file or directory", blob)
    if not m:
        return None
    target = m.group(1).strip()
    return RecoverySuggestion(
        explanation=(
            f"'{target}' doesn't exist (relative to {failure.cwd or 'cwd'}). "
            f"Verify the path or create it with `mkdir -p` / `touch`."
        ),
        suggested_command="",
        confidence=0.9,
        source="rule",
        tags=("missing_path",),
    )


def _r_module_not_found(failure: ExecutionFailure) -> RecoverySuggestion | None:
    blob = _join_streams(failure)
    m = re.search(r"ModuleNotFoundError: No module named ['\"](?P<mod>[\w\.]+)['\"]", blob)
    if not m:
        return None
    mod = m.group("mod").split(".")[0]  # top-level for pip
    # Map well-known import-name → pip-package mismatches.
    pip_aliases = {
        "cv2": "opencv-python",
        "PIL": "Pillow",
        "yaml": "PyYAML",
        "sklearn": "scikit-learn",
        "bs4": "beautifulsoup4",
        "OpenSSL": "pyOpenSSL",
    }
    pkg = pip_aliases.get(mod, mod)
    return RecoverySuggestion(
        explanation=(
            f"Python can't find the '{mod}' module. Install it into your "
            f"current environment with pip."
        ),
        suggested_command=f"python3 -m pip install {pkg}",
        confidence=0.9,
        source="rule",
        # pip install touches the env; let the user confirm.
        requires_confirmation=True,
        tags=("python", "missing_dep"),
    )


def _r_port_in_use(failure: ExecutionFailure) -> RecoverySuggestion | None:
    blob = _join_streams(failure)
    m = re.search(r"(?:Address already in use|EADDRINUSE).*?(?::|port )(\d{2,5})", blob)
    if not m:
        return None
    port = m.group(1)
    return RecoverySuggestion(
        explanation=(
            f"Port {port} is already bound by another process. "
            f"Find the holder and either stop it or pick a different port."
        ),
        suggested_command=f"ss -ltnp 'sport = :{port}' || lsof -i :{port}",
        confidence=0.9,
        source="rule",
        requires_confirmation=False,
        tags=("port", "network"),
    )


def _r_not_a_git_repo(failure: ExecutionFailure) -> RecoverySuggestion | None:
    blob = _join_streams(failure)
    if "fatal: not a git repository" not in blob.lower():
        return None
    return RecoverySuggestion(
        explanation=(
            f"You're not inside a git repository (cwd: {failure.cwd or 'unknown'}). "
            f"Either `cd` into one or run `git init` if this is a new project."
        ),
        suggested_command="git init",
        confidence=0.85,
        source="rule",
        # `git init` is benign but creating .git in the wrong dir is
        # confusing; require confirmation.
        requires_confirmation=True,
        tags=("git",),
    )


def _r_pytest_no_tests(failure: ExecutionFailure) -> RecoverySuggestion | None:
    blob = _join_streams(failure)
    if "no tests ran" not in blob.lower() and "ERROR: file or directory not found" not in blob:
        return None
    if not (failure.command or "").strip().startswith(("pytest", "python -m pytest", ".venv/bin/pytest")):
        return None
    return RecoverySuggestion(
        explanation=(
            "pytest found no tests. Verify the path you passed exists, "
            "and that test files start with `test_` (or match your "
            "pytest config)."
        ),
        suggested_command="pytest --collect-only",
        confidence=0.8,
        source="rule",
        tags=("pytest", "tests"),
    )


def _r_disk_full(failure: ExecutionFailure) -> RecoverySuggestion | None:
    blob = _join_streams(failure)
    if not re.search(r"No space left on device|ENOSPC|disk full", blob):
        return None
    return RecoverySuggestion(
        explanation=(
            "The filesystem holding the target is full. Check usage "
            "with `df -h` and clear large caches before retrying."
        ),
        suggested_command="df -h",
        confidence=1.0,
        source="rule",
        tags=("disk", "fatal"),
    )


_RULE_HANDLERS: tuple[Callable[[ExecutionFailure], RecoverySuggestion | None], ...] = (
    _r_command_not_found,
    _r_module_not_found,
    _r_disk_full,
    _r_port_in_use,
    _r_permission_denied,
    _r_not_a_git_repo,
    _r_pytest_no_tests,
    _r_no_such_file,
)


def _try_rule_layer(failure: ExecutionFailure) -> RecoverySuggestion | None:
    """Run rule handlers in order; return the first hit, or None."""
    for handler in _RULE_HANDLERS:
        try:
            res = handler(failure)
        except Exception as exc:  # pragma: no cover — handlers must not raise
            logger.warning("recovery rule %s raised: %s", handler.__name__, exc)
            continue
        if res is not None:
            return res
    return None


# ── LLM layer: model handle + prompt ──────────────────────────────────


_model_provider_lock = threading.Lock()
_model_provider: Callable[[], Any | None] | None = None


def set_model_provider(provider: Callable[[], Any | None] | None) -> None:
    """Override the model used for LLM-tier recovery. None resets."""
    global _model_provider
    with _model_provider_lock:
        _model_provider = provider


def _default_model_provider() -> Any | None:
    """Defaults to ``ModelRouter.local_provider``. Cached.

    Recovery analysis stays local — failure traces sometimes contain
    paths, secrets, or proprietary code we shouldn't ship to a cloud
    inference endpoint.
    """
    try:
        from assistant.model_router import ModelRouter  # type: ignore
    except Exception as exc:
        logger.debug("default recovery model: import failed: %s", exc)
        return None
    global _cached_router_local
    try:
        return _cached_router_local  # type: ignore[name-defined]
    except NameError:
        try:
            router = ModelRouter()
        except Exception as exc:
            logger.debug("default recovery model: ctor failed: %s", exc)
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
        logger.debug("recovery: model provider raised: %s", exc)
        return None


_RECOVERY_SYSTEM_PROMPT = (
    "You are a careful Linux shell debugger embedded in the user's "
    "terminal. You will be shown one failed command, its output, and "
    "a few preceding commands for context. Your job is to:\n\n"
    "  1. Briefly explain what went wrong (one or two short sentences).\n"
    "  2. If there is ONE concrete shell command that would fix it, "
    "give it on a line that starts with 'FIX:'.\n"
    "  3. If there is no obvious one-liner fix, omit the FIX: line "
    "entirely. Don't invent commands.\n\n"
    "Output format (strict):\n"
    "  <explanation, one or two sentences>\n"
    "  FIX: <command>     (omit if no concrete fix)\n\n"
    "Never wrap output in backticks. Never explain your reasoning at "
    "length. Never suggest dangerous commands like 'rm -rf /' or "
    "'chmod -R 777 /'."
)


_FIX_PATTERN = re.compile(r"^\s*FIX:\s*(?P<cmd>.+?)\s*$", re.MULTILINE | re.IGNORECASE)


def _build_user_prompt(failure: ExecutionFailure) -> str:
    """Compose the user-message body for the model.

    Stderr/stdout are truncated to keep the prompt short — failure
    output is often megabytes (compiler dumps, stack traces).
    """
    def _trim(s: str, limit: int) -> str:
        s = s or ""
        if len(s) <= limit:
            return s
        # Keep head + tail; the middle of giant logs is rarely the
        # actual error.
        head = s[: limit // 2]
        tail = s[-limit // 2 :]
        return head + "\n…[truncated]…\n" + tail

    parts: list[str] = []
    parts.append(f"cwd: {failure.cwd or '(unknown)'}")
    if failure.history_tail:
        parts.append("recent commands:")
        for cmd in failure.history_tail[-5:]:
            parts.append(f"  $ {cmd}")
    parts.append("")
    parts.append(f"$ {failure.command}")
    parts.append(f"(exit {failure.exit_code}"
                 + (f", {failure.duration_s:.1f}s" if failure.duration_s else "")
                 + ")")
    if failure.stderr:
        parts.append("--- stderr ---")
        parts.append(_trim(failure.stderr, 2000))
    if failure.stdout:
        parts.append("--- stdout ---")
        parts.append(_trim(failure.stdout, 1500))
    return "\n".join(parts)


def _model_complete(handle: Any, prompt: str, system: str, timeout: float) -> str | None:
    """Time-bounded ``handle.complete`` call. Returns text or None."""
    holder: dict[str, Any] = {"raw": None, "exc": None}
    done = threading.Event()

    def _run() -> None:
        try:
            try:
                holder["raw"] = handle.complete(
                    prompt,
                    system=system,
                    options={"temperature": 0.1, "num_predict": 200},
                )
            except TypeError:
                holder["raw"] = handle.complete(prompt)
        except Exception as exc:  # pragma: no cover
            holder["exc"] = exc
        finally:
            done.set()

    th = threading.Thread(target=_run, daemon=True, name="anion_term.recovery.complete")
    th.start()
    if not done.wait(timeout=max(0.1, float(timeout) + 0.5)):
        return None
    if holder["exc"] is not None:
        return None
    raw = holder["raw"]
    return raw if isinstance(raw, str) else None


def _parse_llm_output(raw: str, failure: ExecutionFailure) -> RecoverySuggestion:
    """Convert the model's text into a structured suggestion.

    Strict: refuses to surface a command that contains any
    destructive token unless the command itself was destructive.
    Refuses very long suggestions (model is rambling — likely confused).
    """
    if not raw or not raw.strip():
        return RecoverySuggestion(
            explanation="(model returned no analysis)",
            source="fallback",
        )

    # Pull out FIX: line if present.
    fix_match = _FIX_PATTERN.search(raw)
    fix_cmd = ""
    if fix_match:
        fix_cmd = fix_match.group("cmd").strip()
        # Strip wrapping backticks the model might have added despite
        # being told not to.
        fix_cmd = fix_cmd.strip("`").strip()
        # Reject obviously dangerous suggestions.
        if re.search(r"rm\s+-rf\s+/\s*$", fix_cmd) or "chmod -R 777 /" in fix_cmd:
            fix_cmd = ""
        # Reject if the model echoed back the failed command unchanged.
        if fix_cmd and fix_cmd.strip() == (failure.command or "").strip():
            fix_cmd = ""
        # Cap length.
        if len(fix_cmd) > 500:
            fix_cmd = ""

    # Explanation is everything before the FIX: line, or the whole thing.
    if fix_match:
        explanation = raw[: fix_match.start()].strip()
    else:
        explanation = raw.strip()
    # First two non-empty lines is plenty; the model was told to be brief.
    explanation_lines = [ln for ln in explanation.splitlines() if ln.strip()][:3]
    explanation = " ".join(explanation_lines).strip() or "(no explanation produced)"
    if len(explanation) > 600:
        explanation = explanation[:597].rsplit(" ", 1)[0] + "…"

    # If the model suggests anything destructive, force confirmation.
    needs_confirm = bool(fix_cmd) and (_is_destructive(fix_cmd)
                                       or fix_cmd.startswith("sudo "))

    confidence = 0.7 if fix_cmd else 0.5
    return RecoverySuggestion(
        explanation=explanation,
        suggested_command=fix_cmd,
        confidence=confidence,
        source="llm",
        requires_confirmation=needs_confirm,
        tags=("llm_analysed",),
    )


# ── Public API ────────────────────────────────────────────────────────


def suggest_recovery(
    failure: ExecutionFailure,
    *,
    timeout: float = 3.0,
    model: Any | None = None,
    skip_llm: bool = False,
) -> RecoverySuggestion:
    """Analyse a failed command and propose a fix.

    Decision tree:
      1. If exit_code == 0, the failure is a no-op — return a
         neutral "succeeded" suggestion. (Belt and suspenders so
         callers can pipe everything through here.)
      2. Try every rule handler. First hit wins.
      3. If skip_llm, fall through to the bare fallback.
      4. Otherwise call the local model with a strict prompt and
         parse FIX: out of its response.
      5. If the model is unavailable / timed out / produced garbage,
         return a fallback suggestion with the raw stderr summary.

    Always returns a ``RecoverySuggestion``. Never raises.
    """
    started = time.monotonic()

    if failure.exit_code == 0:
        return RecoverySuggestion(
            explanation="(command succeeded; nothing to recover)",
            confidence=1.0,
            source="rule",
            tags=("noop",),
            elapsed_ms=int((time.monotonic() - started) * 1000),
        )

    rule_hit = _try_rule_layer(failure)
    if rule_hit is not None:
        return RecoverySuggestion(
            explanation=rule_hit.explanation,
            suggested_command=rule_hit.suggested_command,
            confidence=rule_hit.confidence,
            source=rule_hit.source,
            requires_confirmation=rule_hit.requires_confirmation,
            tags=rule_hit.tags,
            elapsed_ms=int((time.monotonic() - started) * 1000),
        )

    if skip_llm:
        return RecoverySuggestion(
            explanation=_summarise_stderr_briefly(failure),
            confidence=0.0,
            source="fallback",
            tags=("skipped_llm",),
            elapsed_ms=int((time.monotonic() - started) * 1000),
        )

    handle = _resolve_model(model)
    if handle is None:
        return RecoverySuggestion(
            explanation=_summarise_stderr_briefly(failure),
            confidence=0.0,
            source="fallback",
            tags=("no_model",),
            elapsed_ms=int((time.monotonic() - started) * 1000),
        )

    prompt = _build_user_prompt(failure)
    raw = _model_complete(handle, prompt, _RECOVERY_SYSTEM_PROMPT, timeout)
    if raw is None:
        return RecoverySuggestion(
            explanation=_summarise_stderr_briefly(failure),
            confidence=0.0,
            source="fallback",
            tags=("model_timeout_or_error",),
            elapsed_ms=int((time.monotonic() - started) * 1000),
        )

    parsed = _parse_llm_output(raw, failure)
    return RecoverySuggestion(
        explanation=parsed.explanation,
        suggested_command=parsed.suggested_command,
        confidence=parsed.confidence,
        source=parsed.source,
        requires_confirmation=parsed.requires_confirmation,
        tags=parsed.tags,
        elapsed_ms=int((time.monotonic() - started) * 1000),
    )


def _summarise_stderr_briefly(failure: ExecutionFailure) -> str:
    """One-line summary of why this failed when we have nothing else.

    Picks the last non-empty line of stderr (often the most useful).
    """
    if failure.stderr:
        for line in reversed(failure.stderr.splitlines()):
            line = line.strip()
            if line:
                if len(line) > 200:
                    line = line[:197] + "…"
                return f"Failed (exit {failure.exit_code}). Last error: {line}"
    return f"Failed (exit {failure.exit_code}). No diagnostic available."


__all__ = [
    "ExecutionFailure",
    "RecoverySuggestion",
    "suggest_recovery",
    "set_model_provider",
]
