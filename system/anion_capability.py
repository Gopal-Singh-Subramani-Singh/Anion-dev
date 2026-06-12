#!/usr/bin/env python3
"""
anion_capability.py — Tier 1, Step 3: declarative capability matrix.

Replaces scattered, hard-coded permission checks (``LOCAL_ONLY_TOOLS``,
ad-hoc ``trust_level`` comparisons) with a single declarative rule set the
user can grant/revoke without a code change:

    "ARIA may read ~/Projects but never ~/.ssh"
    "ARIA may run open_url, but read_pinned_file only on the local route"

Two capability kinds:

  * tools  — allow/deny by name, plus ``local_only`` (refused on the cloud
    route) and ``never_auto`` (must be confirmed, never auto-executed).
  * paths  — allow/deny roots per mode (read / write), with sensitive
    directories denied by default (~/.ssh, ~/.aws, key stores …).

Rules persist as JSON (``$ANION_HOME/capabilities.json``) so they survive
restarts and can be version-controlled. The unified guardrail (step 4) is
the enforcement chokepoint; this module is the policy it consults.
"""

from __future__ import annotations

import copy
import json
import os
import threading
from dataclasses import dataclass

DEFAULT_RULES: dict = {
    "tools": {
        "default": "allow",          # "allow" | "deny"
        "allow": [],
        "deny": [],
        "local_only": ["read_pinned_file"],
        "never_auto": [],
    },
    "paths": {
        # Read default stays permissive within the home tree, but every
        # secret/credential dir is denied.
        "read": {
            "default": "allow",
            "allow": ["~", "~/Projects", "~/anion"],
            "deny": [
                "~/.ssh", "~/.aws", "~/.gnupg",
                "~/.config/anion/cross_device_keys",
                "~/.anion/cross_device_keys",
                # System secrets / credential stores.
                "/etc/shadow", "/etc/sudoers", "/etc/sudoers.d",
                "/root", "/var/lib/sudo",
            ],
        },
        # Writes are deny-by-default. Only the user's project tree and
        # Anion's own state directory are writable; every system root is
        # denied even if a misconfigured allow root would otherwise match.
        "write": {
            "default": "deny",
            "allow": ["~/Projects", "~/anion", "~/.anion", "~/Documents",
                      "~/Downloads", "~/Desktop"],
            "deny": [
                # User secrets (already denied for read).
                "~/.ssh", "~/.aws", "~/.gnupg",
                "~/.config/anion/cross_device_keys",
                "~/.anion/cross_device_keys",
                # System roots — never writable through the capability layer.
                "/etc", "/boot", "/usr", "/bin", "/sbin",
                "/lib", "/lib32", "/lib64", "/libx32",
                "/var", "/opt", "/proc", "/sys", "/dev",
                "/root", "/srv", "/run",
            ],
        },
    },
}


@dataclass(frozen=True)
class CapDecision:
    allowed: bool
    reason: str


def _norm(path: str) -> str:
    return os.path.realpath(os.path.expanduser(path))


def _under(path: str, root: str) -> bool:
    """True if ``path`` is ``root`` or lives beneath it (no prefix false-positives)."""
    return path == root or path.startswith(root + os.sep)


def _default_store_path() -> str:
    home = os.environ.get("ANION_HOME") or os.path.expanduser("~/.anion")
    return os.path.join(home, "capabilities.json")


def _deep_merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


class CapabilityMatrix:
    """Declarative grant/revoke for tools and filesystem paths."""

    def __init__(self, rules: dict | None = None, *, store_path: str | None = None):
        self._lock = threading.RLock()
        self._store_path = store_path
        self.rules = _deep_merge(DEFAULT_RULES, rules or {})

    # ── Tools ───────────────────────────────────────────────────────────

    def tool_allowed(self, name: str, route: str = "local") -> CapDecision:
        with self._lock:
            t = self.rules["tools"]
            if name in t["deny"]:
                return CapDecision(False, f"tool '{name}' is explicitly denied")
            if route == "cloud" and name in t["local_only"]:
                return CapDecision(False, f"tool '{name}' is local-only; refused on cloud route")
            if t["default"] == "deny" and name not in t["allow"]:
                return CapDecision(False, f"tool '{name}' not in allow-list (deny-by-default)")
            return CapDecision(True, "permitted")

    def is_local_only(self, name: str) -> bool:
        with self._lock:
            return name in self.rules["tools"]["local_only"]

    def is_never_auto(self, name: str) -> bool:
        with self._lock:
            return name in self.rules["tools"]["never_auto"]

    def grant_tool(self, name: str) -> None:
        with self._lock:
            t = self.rules["tools"]
            if name in t["deny"]:
                t["deny"].remove(name)
            if t["default"] == "deny" and name not in t["allow"]:
                t["allow"].append(name)

    def revoke_tool(self, name: str) -> None:
        with self._lock:
            t = self.rules["tools"]
            if name in t["allow"]:
                t["allow"].remove(name)
            if name not in t["deny"]:
                t["deny"].append(name)

    # ── Paths ───────────────────────────────────────────────────────────

    def path_allowed(self, path: str, mode: str = "read") -> CapDecision:
        with self._lock:
            spec = self.rules["paths"].get(mode)
        if spec is None:
            return CapDecision(False, f"unknown path mode '{mode}'")
        target = _norm(path)
        for root in spec["deny"]:
            if _under(target, _norm(root)):
                return CapDecision(False, f"{mode} denied under {root}")
        for root in spec["allow"]:
            if _under(target, _norm(root)):
                return CapDecision(True, f"{mode} permitted under {root}")
        if spec.get("default", "deny") == "allow":
            return CapDecision(True, f"{mode} permitted (default)")
        return CapDecision(False, f"{mode} not in any allowed root (deny-by-default)")

    def grant_path(self, root: str, mode: str = "read") -> None:
        with self._lock:
            spec = self.rules["paths"].setdefault(
                mode, {"default": "deny", "allow": [], "deny": []})
            if root in spec["deny"]:
                spec["deny"].remove(root)
            if root not in spec["allow"]:
                spec["allow"].append(root)

    def deny_path(self, root: str, mode: str = "read") -> None:
        with self._lock:
            spec = self.rules["paths"].setdefault(
                mode, {"default": "deny", "allow": [], "deny": []})
            if root in spec["allow"]:
                spec["allow"].remove(root)
            if root not in spec["deny"]:
                spec["deny"].append(root)

    # ── Persistence ─────────────────────────────────────────────────────

    def snapshot(self) -> dict:
        with self._lock:
            return copy.deepcopy(self.rules)

    def save(self, path: str | None = None) -> bool:
        path = path or self._store_path or _default_store_path()
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self.snapshot(), f, indent=2, sort_keys=True)
            return True
        except OSError:
            return False

    @classmethod
    def load(cls, path: str | None = None) -> CapabilityMatrix:
        path = path or _default_store_path()
        try:
            with open(path, encoding="utf-8") as f:
                return cls(json.load(f), store_path=path)
        except (OSError, json.JSONDecodeError):
            return cls(store_path=path)


# ── Global singleton ───────────────────────────────────────────────────

_global_caps: CapabilityMatrix | None = None
_global_lock = threading.Lock()


def get_capabilities() -> CapabilityMatrix:
    global _global_caps
    with _global_lock:
        if _global_caps is None:
            _global_caps = CapabilityMatrix.load()
        return _global_caps


def reset_capabilities() -> None:
    """For tests."""
    global _global_caps
    with _global_lock:
        _global_caps = None
