"""anion_term.intent — AI-layered intent classification.

First migration off the rule-only world. Architecture:

    classify(text) -> IntentResult

Pipeline:

  1. **Fast-path (always rule, always cheap):** `looks_like_shell_command`
     — recognises `ls`, `cd`, `./script`, pipes, redirects, env vars,
     etc. in <1 ms with no AI involvement. Returns immediately. Shell
     commands MUST stay deterministic; a slow / hallucinating model
     classifying `rm -rf` as "general_nl" would be a footgun.

  2. **Rule-path (regex INTENT_PATTERNS):** identical to the existing
     `anion_super_terminal.INTENT_PATTERNS` table. Used as the fallback
     for `ai_policy.decide()` and as the sole source when AI is
     unavailable, slow, or disabled.

  3. **AI-path (`ai_policy.decide`):** sends the user text to a small
     local model with the IntentType list as fixed options. Cached for
     60s by default. Hard-bounded by `timeout` so the terminal never
     hangs on a stuck model.

The contract is: classify() ALWAYS returns within `timeout` seconds and
always with a valid IntentType. `IntentResult.source` tells the caller
where the decision came from so the terminal can render a small
indicator (e.g. "🤖" for LLM, "•" for rule).

Why this is the canary for the AI control plane: intent classification
is the most-touched decision point in the terminal. If `ai_policy`
behaves well here, every other regex/keyword/threshold decision in
Anion can be migrated with the same pattern.
"""

from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass

# Make this package importable from `system/anion_term/` even when the
# test runner doesn't have `system/` on sys.path (it does via
# tests/conftest.py, but be defensive).
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_SYSTEM_DIR = os.path.dirname(_THIS_DIR)
if _SYSTEM_DIR not in sys.path:
    sys.path.insert(0, _SYSTEM_DIR)

from ai_policy import Decision  # noqa: F401  re-exported for tests
from ai_policy import decide as _ai_decide

# ── Intent enum (mirror of anion_super_terminal.IntentType) ──────────


class IntentType:
    """The set of intents the terminal can route. Keep in sync with
    ``anion_super_terminal.IntentType`` until that file is retired.

    These string values are the model's option list, so changing them
    is a breaking change for prompt-cache hits. Append-only.
    """

    SHELL = "shell"
    CONTINUE = "continue"
    FIX_ERROR = "fix_error"
    OPEN_TASK = "open_task"
    FIND = "find"
    SNAPSHOT = "snapshot"
    UNDO = "undo"
    RESTORE = "restore"
    RESOURCE = "resource"
    CLEAN = "clean"
    ORGANIZE = "organize"
    RUN_TESTS = "run_tests"
    DEPLOY = "deploy"
    STATUS = "status"
    EXPLAIN = "explain"
    WHAT_CHANGED = "what_changed"
    SHOW_RELATED = "show_related"
    GENERAL_NL = "general_nl"

    @classmethod
    def all_values(cls) -> list[str]:
        return [
            cls.SHELL, cls.CONTINUE, cls.FIX_ERROR, cls.OPEN_TASK, cls.FIND,
            cls.SNAPSHOT, cls.UNDO, cls.RESTORE, cls.RESOURCE, cls.CLEAN,
            cls.ORGANIZE, cls.RUN_TESTS, cls.DEPLOY, cls.STATUS, cls.EXPLAIN,
            cls.WHAT_CHANGED, cls.SHOW_RELATED, cls.GENERAL_NL,
        ]


# Short hints shown to the model so it can pick correctly. Keep these
# concise — they're sent in every prompt, so verbosity == latency.
_INTENT_HINTS: dict[str, str] = {
    IntentType.SHELL: "user typed a literal shell command to execute",
    IntentType.CONTINUE: "resume previous work / continue current task",
    IntentType.FIX_ERROR: "fix a bug, error, or failing test",
    IntentType.OPEN_TASK: "open or work on a specific file or task",
    IntentType.FIND: "search for files, code, or content by description",
    IntentType.SNAPSHOT: "create a snapshot or checkpoint of state",
    IntentType.UNDO: "undo the last action or revert recent changes",
    IntentType.RESTORE: "restore a file or system to a previous state",
    IntentType.RESOURCE: "control CPU, memory, or process resources",
    IntentType.CLEAN: "delete temp files, caches, or unused artifacts",
    IntentType.ORGANIZE: "reorganize, rename, or move files for tidiness",
    IntentType.RUN_TESTS: "run tests for the current project / module",
    IntentType.DEPLOY: "deploy, publish, or release the project",
    IntentType.STATUS: "show status / health of system or work",
    IntentType.EXPLAIN: "explain a concept, file, or piece of code",
    IntentType.WHAT_CHANGED: "summarize recent changes (git diff / events)",
    IntentType.SHOW_RELATED: "show related files, threads, or context",
    IntentType.GENERAL_NL: "open-ended natural-language question or chat",
}


# ── Shell-command fast-path (deterministic, no AI) ───────────────────

# Mirrors `anion_super_terminal.SHELL_COMMANDS` so the shell fast-path
# is identical between the old and new classifiers. When that file is
# retired, this is the source of truth.
SHELL_COMMANDS = frozenset({
    "ls", "cd", "pwd", "cat", "head", "tail", "grep", "rg", "find", "fd",
    "cp", "mv", "rm", "mkdir", "rmdir", "touch", "chmod", "chown", "chgrp",
    "ln", "df", "du", "mount", "umount", "ps", "top", "htop", "btop",
    "kill", "killall", "pkill", "nice", "renice", "nohup",
    "echo", "printf", "tee", "wc", "sort", "uniq", "cut", "tr", "sed",
    "awk", "xargs", "env", "export", "unset", "source", "which", "whereis",
    "whoami", "id", "uname", "hostname", "date", "uptime", "free",
    "ip", "ss", "ping", "curl", "wget", "ssh", "scp", "rsync",
    "tar", "zip", "unzip", "gzip", "gunzip", "bzip2",
    "git", "svn", "hg", "make", "cmake", "gcc", "g++", "rustc", "cargo",
    "python", "python3", "pip", "pip3", "node", "npm", "npx",
    "docker", "podman", "systemctl", "journalctl",
    "apt", "apt-get", "dpkg", "snap", "flatpak", "dnf", "pacman", "yay",
    "nano", "vim", "vi", "emacs", "less", "more", "man", "info",
    "sudo", "su", "dmesg", "lsof", "strace", "ltrace",
    "pytest", "go", "java", "javac", "ruby", "perl",
})

_SHELL_PREFIXES = ("./", "/", "~/")
_PIPE_REDIRECT_CHARS = {"|", ">", "<", "&", ";"}


def looks_like_shell_command(text: str) -> bool:
    """Fast (<1 ms) heuristic: is this a literal shell command?

    True ⇒ classify() returns IntentType.SHELL with source="rule" without
    consulting any model. This guarantees that destructive shell input
    is never reinterpreted by an LLM that "thought it was natural
    language".
    """
    t = (text or "").strip()
    if not t:
        return False
    for pfx in _SHELL_PREFIXES:
        if t.startswith(pfx):
            return True
    if any(ch in t for ch in _PIPE_REDIRECT_CHARS):
        return True

    tokens = t.split()
    if not tokens:
        return False
    first = tokens[0].lower()
    if first == "sudo" and len(tokens) > 1:
        first = tokens[1].lower()

    # `find` is ambiguous: shell usage has -name/-type flags or paths;
    # NL usage looks like "find the auth module".
    if first == "find":
        rest = t[len(tokens[0]):].strip()
        return rest.startswith("-") or rest.startswith("/") or rest.startswith(".")

    if first in SHELL_COMMANDS:
        return True
    if t.startswith("-"):
        return True
    if re.match(r"^[A-Z_][A-Z_0-9]*=", t):
        return True
    return False


# ── Regex fallback (the rule layer) ──────────────────────────────────

# Pattern table — kept aligned with `anion_super_terminal.INTENT_PATTERNS`.
# Each entry: (regex, intent, [param-group-names]).
# IMPORTANT: order matters. More-specific patterns first.
_INTENT_PATTERNS: list[tuple[re.Pattern[str], str, list[str]]] = [
    # Continue / resume.
    (re.compile(r"^(?:continue|resume)(?:\s+(?:my\s+)?work)?$", re.I),
     IntentType.CONTINUE, []),
    (re.compile(r"^continue\s+(.+)$", re.I), IntentType.CONTINUE, ["target"]),

    # Fix error.
    (re.compile(r"^fix\s+(?:this\s+)?(?:error|bug|issue|problem)s?$", re.I),
     IntentType.FIX_ERROR, []),
    (re.compile(r"^(?:what(?:'s| is)\s+(?:wrong|the error|this error))", re.I),
     IntentType.FIX_ERROR, []),
    (re.compile(r"^debug\s+(?:this|it)$", re.I), IntentType.FIX_ERROR, []),

    # Tests.
    (re.compile(r"^run\s+(?:the\s+)?tests?$", re.I), IntentType.RUN_TESTS, []),
    (re.compile(r"^test\s+(?:this|it|everything)$", re.I), IntentType.RUN_TESTS, []),
    (re.compile(r"^run\s+tests?\s+(?:for|in|on)\s+(.+)$", re.I),
     IntentType.RUN_TESTS, ["target"]),

    # Snapshot / undo / restore.
    (re.compile(r"^(?:create\s+(?:a\s+)?)?snapshot$", re.I),
     IntentType.SNAPSHOT, []),
    (re.compile(r"^undo(?:\s+(?:that|this|the\s+last))?$", re.I),
     IntentType.UNDO, []),
    (re.compile(r"^restore(?:\s+(.+))?$", re.I), IntentType.RESTORE, ["target"]),

    # Resource.
    (re.compile(r"^(?:throttle|limit|deprioritise|deprioritize)\s+(.+)$", re.I),
     IntentType.RESOURCE, ["target"]),

    # Clean / organise.
    (re.compile(r"^clean(?:\s+up)?$", re.I), IntentType.CLEAN, []),
    (re.compile(r"^organi[zs]e(?:\s+(.+))?$", re.I),
     IntentType.ORGANIZE, ["target"]),

    # Find.
    (re.compile(r"^find\s+(?:the\s+)?(.+)$", re.I), IntentType.FIND, ["query"]),
    (re.compile(r"^(?:where(?:'s| is)|search\s+for)\s+(.+)$", re.I),
     IntentType.FIND, ["query"]),

    # Status / what changed.
    (re.compile(r"^status$", re.I), IntentType.STATUS, []),
    (re.compile(r"^what(?:'s| is)\s+(?:up|going on|the status)$", re.I),
     IntentType.STATUS, []),
    (re.compile(r"^what\s+changed(?:\s+(.+))?$", re.I),
     IntentType.WHAT_CHANGED, ["scope"]),

    # Show related.
    (re.compile(r"^(?:show|list)\s+related(?:\s+(.+))?$", re.I),
     IntentType.SHOW_RELATED, ["target"]),

    # Explain.
    (re.compile(r"^explain(?:\s+(.+))?$", re.I), IntentType.EXPLAIN, ["target"]),
    (re.compile(r"^(?:what\s+does|what's)\s+(.+)\s+do\??$", re.I),
     IntentType.EXPLAIN, ["target"]),

    # Open / work on.
    (re.compile(r"^(?:open|edit|work\s+on)\s+(.+)$", re.I),
     IntentType.OPEN_TASK, ["target"]),

    # Deploy.
    (re.compile(r"^(?:deploy|publish|release)(?:\s+(.+))?$", re.I),
     IntentType.DEPLOY, ["target"]),
]


def _rule_classify(text: str) -> tuple[str, dict[str, str]]:
    """Pure-regex classifier. Returns (intent, params).

    Used both as the AI fallback and as the source of truth for
    extracted parameters (the LLM picks the bucket; the regex pulls
    out structured fields like `target=...`). When no regex matches,
    returns (GENERAL_NL, {}) — i.e. "let the assistant handle it".
    """
    t = (text or "").strip().lower()
    if not t:
        return IntentType.GENERAL_NL, {}

    for pattern, intent, group_names in _INTENT_PATTERNS:
        m = pattern.match(t)
        if m:
            params: dict[str, str] = {}
            for i, name in enumerate(group_names):
                try:
                    params[name] = m.group(i + 1)
                except (IndexError, AttributeError):
                    pass
            return intent, params

    return IntentType.GENERAL_NL, {}


# ── Public API ───────────────────────────────────────────────────────


@dataclass(frozen=True)
class IntentResult:
    """Outcome of classify().

    Fields:
      intent:     One of IntentType.* values.
      params:     Parameters extracted by the regex layer (e.g.
                  ``{"target": "tests"}``). May be empty when the AI
                  picked the bucket — params come from regex even on
                  AI hits because regex extraction is more reliable
                  than asking the model to JSON-format slot values.
      source:     "rule" | "llm" | "cache" | "fallback".
      confidence: 0.0..1.0 from ai_policy. 1.0 for regex hits.
      reason:     Short explanation. Useful for the terminal status
                  line: "intent=fix_error (llm, conf=1.0, 142ms)".
      latency_ms: Total wall time spent in classify().
    """

    intent: str
    params: dict[str, str]
    source: str
    confidence: float
    reason: str
    latency_ms: int


def classify(
    text: str,
    *,
    skip_llm: bool = False,
    timeout: float = 2.5,
    ttl: float = 60.0,
) -> IntentResult:
    """Classify a line of terminal input into an intent.

    Behaviour:

    1. Empty input ⇒ GENERAL_NL, source="rule".
    2. `looks_like_shell_command(text)` ⇒ SHELL, source="rule",
       confidence=1.0. Never asks the model.
    3. Regex match in `_INTENT_PATTERNS` ⇒ regex intent, source="rule",
       confidence=1.0. Never asks the model. (The regex layer is the
       precision tier — when it's confident, we honour it.)
    4. No regex match ⇒ ask `ai_policy.decide()` to pick from
       `IntentType.all_values()`. The fallback is GENERAL_NL with the
       reason "no rule matched". params={} on AI hits.

    `skip_llm=True` forces step 4 to take the fallback path (used by
    the terminal's low-power mode and by the curated tests so they
    don't depend on Ollama being live).
    """
    import time as _t
    start = _t.monotonic()

    if not text or not text.strip():
        return IntentResult(
            intent=IntentType.GENERAL_NL,
            params={},
            source="rule",
            confidence=1.0,
            reason="empty input",
            latency_ms=int((_t.monotonic() - start) * 1000),
        )

    # 1. Shell fast-path.
    if looks_like_shell_command(text):
        return IntentResult(
            intent=IntentType.SHELL,
            params={},
            source="rule",
            confidence=1.0,
            reason="looks_like_shell_command matched",
            latency_ms=int((_t.monotonic() - start) * 1000),
        )

    # 2. Regex precision tier.
    rule_intent, rule_params = _rule_classify(text)
    if rule_intent != IntentType.GENERAL_NL:
        return IntentResult(
            intent=rule_intent,
            params=rule_params,
            source="rule",
            confidence=1.0,
            reason="regex INTENT_PATTERN matched",
            latency_ms=int((_t.monotonic() - start) * 1000),
        )

    # 3. Ambiguous — let ai_policy decide between all option buckets.
    options = IntentType.all_values()

    def _fallback() -> tuple[str, str]:
        # Conservative: when the model can't help, GENERAL_NL routes
        # the input to the assistant's chat path, which is the safest
        # possible behaviour (no destructive action).
        return IntentType.GENERAL_NL, "no rule matched and AI unavailable"

    decision = _ai_decide(
        situation=f"User typed at the Anion terminal:\n  {text.strip()}",
        options=options,
        fallback=_fallback,
        hints=_INTENT_HINTS,
        cache_key=f"intent:v1:{text.strip().lower()[:200]}",
        ttl=ttl,
        timeout=timeout,
        skip_llm=skip_llm,
    )

    return IntentResult(
        intent=decision.chosen,
        # No regex match means no slot values to extract. Future commits
        # can ask the model to also fill slots, but the terminal can
        # function fine with empty params for now.
        params={},
        source=decision.source,
        confidence=decision.confidence,
        reason=decision.reason,
        latency_ms=int((_t.monotonic() - start) * 1000),
    )


__all__ = [
    "IntentType",
    "IntentResult",
    "classify",
    "looks_like_shell_command",
    "SHELL_COMMANDS",
]
