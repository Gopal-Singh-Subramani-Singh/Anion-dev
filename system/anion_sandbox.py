#!/usr/bin/env python3
"""
anion_sandbox.py — no-exec plugin discovery + sandbox limits.

The plugin subsystem already runs ``run()`` inside an rlimited subprocess.
The hole this closes: discovery. ``PluginManager`` used to ``exec_module`` every
plugin in the MAIN process at load time just to read its ``META`` and ``run``
signature — so a malicious plugin's *import-time* code executed unsandboxed on
every boot, before any limit applied.

This module discovers plugins by **parsing** them (AST), never executing them:

  * ``extract_plugin_info(path)`` reads the top-level ``META = {...}`` literal
    (via ``ast.literal_eval`` — literals only, no code) and the ``run`` argument
    names, with zero side effects.
  * Execution still happens only in the rlimited subprocess worker.

``apply_rlimits`` is the (Linux, best-effort) limit application shared by the
worker. Both pieces are pure-stdlib and fail-safe.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class PluginRecord:
    """Everything the manager needs about a plugin WITHOUT importing it."""
    name: str
    path: str
    meta: dict = field(default_factory=dict)
    has_run: bool = False
    arg_names: list[str] = field(default_factory=list)

    # Back-compat shim: old code read ``record.__file__``.
    @property
    def __file__(self) -> str:  # noqa: D401
        return self.path


def _literal_meta(node: ast.AST) -> dict | None:
    """Return META if it's a pure literal dict, else None (never executes)."""
    try:
        value = ast.literal_eval(node)
        return value if isinstance(value, dict) else None
    except (ValueError, SyntaxError, TypeError):
        return None


def extract_plugin_info(path) -> PluginRecord | None:
    """Statically extract a plugin's META + run signature. No code runs.

    Returns None only if the file can't be read/parsed at all. A file that
    parses but has no ``run`` yields a record with ``has_run=False`` so the
    caller can skip it deliberately.
    """
    p = Path(path)
    try:
        source = p.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(p))
    except (OSError, SyntaxError, ValueError):
        return None

    meta: dict = {}
    has_run = False
    arg_names: list[str] = []

    for node in tree.body:
        # META = { ... }  (module level, literal only)
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "META":
                    literal = _literal_meta(node.value)
                    if literal is not None:
                        meta = literal
        # def run(...) / async def run(...)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "run":
            has_run = True
            arg_names = [a.arg for a in node.args.args]

    return PluginRecord(name=p.stem, path=str(p), meta=meta,
                        has_run=has_run, arg_names=arg_names)


def discover_plugins(plugins_dir) -> dict[str, PluginRecord]:
    """AST-discover every ``*.py`` plugin in ``plugins_dir`` that defines run()."""
    out: dict[str, PluginRecord] = {}
    d = Path(plugins_dir)
    if not d.is_dir():
        return out
    for f in sorted(d.glob("*.py")):
        rec = extract_plugin_info(f)
        if rec and rec.has_run:
            out[rec.name] = rec
    return out


def apply_rlimits(limits: dict, *, set_func=None) -> list[str]:
    """Apply resource limits in the current (worker) process. Best-effort.

    Returns the list of limit names successfully applied. Silently no-ops on
    platforms without ``resource`` (non-Linux) or when an individual setrlimit
    fails — isolation via the subprocess is the floor either way.
    """
    applied: list[str] = []
    try:
        import resource
    except ImportError:
        return applied
    setter = set_func or resource.setrlimit
    pairs = []
    if limits.get("memory_mb"):
        b = int(limits["memory_mb"]) * 1024 * 1024
        pairs.append(("memory_mb", getattr(resource, "RLIMIT_AS", None), (b, b)))
    if limits.get("max_fds"):
        n = int(limits["max_fds"])
        pairs.append(("max_fds", getattr(resource, "RLIMIT_NOFILE", None), (n, n)))
    if limits.get("max_fsize_mb"):
        b = int(limits["max_fsize_mb"]) * 1024 * 1024
        pairs.append(("max_fsize_mb", getattr(resource, "RLIMIT_FSIZE", None), (b, b)))
    for name, which, vals in pairs:
        if which is None:
            continue
        try:
            setter(which, vals)
            applied.append(name)
        except (ValueError, OSError):
            pass
    return applied
