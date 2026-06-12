"""tests/test_anion_exec.py — smoke coverage for the exec module.

These tests exercise the critical safety surface:
* dangerous-command detection (`check_dangerous_command`)
* path validation (`validate_path`) blocking traversal and system roots
* action risk classification (`classify_action_risk`)
"""

from __future__ import annotations

import pytest
from anion_exec import (
    check_dangerous_command,
    classify_action_risk,
    validate_path,
)


# ── check_dangerous_command ────────────────────────────────────────────────
@pytest.mark.parametrize("cmd", [
    "rm -rf /",
    "dd if=/dev/zero of=/dev/sda",
    ":(){ :|:& };:",
    "mkfs.ext4 /dev/sda1",
])
def test_dangerous_commands_flagged(cmd):
    assert check_dangerous_command(cmd) is not None, f"expected danger flag for {cmd!r}"


@pytest.mark.parametrize("cmd", [
    "ls -la",
    "echo hello",
    "cat /etc/hostname",
    "git status",
])
def test_safe_commands_pass(cmd):
    assert check_dangerous_command(cmd) is None, f"safe command flagged: {cmd!r}"


def test_empty_command_flagged():
    assert check_dangerous_command("") is not None


# ── validate_path ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("path", [
    "/etc/passwd",
    "/boot/grub/grub.cfg",
    "/usr/bin/python3",
    "/root/.bashrc",
    "/sys/kernel/randomize_va_space",
])
def test_system_paths_rejected(path):
    assert validate_path(path) is False, f"validate_path permitted {path!r}"


def test_traversal_rejected():
    assert validate_path("~/Projects/../../etc/passwd") is False
    assert validate_path("/tmp/../etc/passwd") is False


def test_null_byte_rejected():
    assert validate_path("/tmp/foo\x00bar") is False


def test_user_path_allowed():
    assert validate_path("/tmp/anion-phase-test-file") is True


def test_empty_path_rejected():
    assert validate_path("") is False
    assert validate_path("   ") is False


# ── classify_action_risk ─────────────────────────────────────────────────-
def test_safe_actions():
    assert classify_action_risk("fs.open_file", {"path": "/tmp/x"}) == "safe"
    assert classify_action_risk("search.query", {"q": "foo"}) == "safe"
    assert classify_action_risk("system.sleep", {"seconds": 1}) == "safe"


def test_dangerous_run_command():
    risk = classify_action_risk(
        "system.run_safe_command", {"command": "rm -rf /"}
    )
    assert risk == "dangerous"


def test_dangerous_fs_move_to_system_path():
    risk = classify_action_risk(
        "fs.move", {"src": "/tmp/x", "dest": "/etc/passwd"}
    )
    assert risk == "dangerous"


def test_unknown_tool_defaults_to_sensitive():
    assert classify_action_risk("unknown.future_tool", {}) == "sensitive"
