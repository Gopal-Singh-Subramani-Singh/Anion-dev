"""tests/test_anion_capability.py — Tier 1, Step 3: capability matrix."""

from __future__ import annotations

import os

import pytest
from anion_capability import CapabilityMatrix, get_capabilities, reset_capabilities


@pytest.fixture
def caps() -> CapabilityMatrix:
    return CapabilityMatrix()


def test_tool_allowed_by_default(caps):
    assert caps.tool_allowed("open_url", route="local").allowed is True
    assert caps.tool_allowed("open_url", route="cloud").allowed is True


def test_local_only_tool_blocked_on_cloud(caps):
    assert caps.tool_allowed("read_pinned_file", route="local").allowed is True
    d = caps.tool_allowed("read_pinned_file", route="cloud")
    assert d.allowed is False
    assert "local-only" in d.reason


def test_revoke_then_grant_tool(caps):
    caps.revoke_tool("open_url")
    assert caps.tool_allowed("open_url").allowed is False
    caps.grant_tool("open_url")
    assert caps.tool_allowed("open_url").allowed is True


def test_path_read_projects_allowed_ssh_denied(caps):
    assert caps.path_allowed("~/Projects/app/main.py", "read").allowed is True
    d = caps.path_allowed("~/.ssh/id_rsa", "read")
    assert d.allowed is False
    assert ".ssh" in d.reason


def test_no_prefix_false_positive(caps):
    # ~/.ssh is denied; ~/.ssh_notes must NOT be caught by prefix matching.
    assert caps.path_allowed("~/.ssh_notes/file", "read").allowed is True


def test_write_allows_except_sensitive(caps):
    # Writes are deny-by-default outside the documented allow roots.
    assert caps.path_allowed("~/Projects/x.txt", "write").allowed is True
    assert caps.path_allowed("~/Documents/notes.txt", "write").allowed is True
    assert caps.path_allowed("~/.ssh/authorized_keys", "write").allowed is False
    assert caps.path_allowed("~/.aws/credentials", "write").allowed is False


def test_write_denies_system_roots(caps):
    # SEV1 regression guard: capability layer must never permit writes
    # to system roots even when the user's tree is otherwise writable.
    for victim in (
        "/etc/passwd",
        "/etc/shadow",
        "/etc/sudoers",
        "/boot/grub/grub.cfg",
        "/usr/bin/python3",
        "/usr/local/bin/anion",
        "/lib/systemd/system/aniond.service",
        "/var/log/syslog",
        "/root/.bashrc",
        "/proc/sys/kernel/randomize_va_space",
    ):
        d = caps.path_allowed(victim, "write")
        assert d.allowed is False, f"write to {victim} must be denied; got: {d.reason}"


def test_read_denies_system_secret_files(caps):
    # /etc/shadow and friends must not be readable by default.
    for victim in ("/etc/shadow", "/etc/sudoers", "/root/.ssh/id_rsa"):
        d = caps.path_allowed(victim, "read")
        assert d.allowed is False, f"read of {victim} must be denied; got: {d.reason}"


def test_grant_path(caps):
    caps.deny_path("~/scratch", "write")
    assert caps.path_allowed("~/scratch/a", "write").allowed is False
    caps.grant_path("~/scratch", "write")
    assert caps.path_allowed("~/scratch/a", "write").allowed is True


def test_persistence_round_trip(tmp_path):
    p = str(tmp_path / "capabilities.json")
    caps = CapabilityMatrix(store_path=p)
    caps.revoke_tool("open_url")
    caps.grant_path("~/scratch", "write")
    assert caps.save() is True
    assert os.path.exists(p)
    loaded = CapabilityMatrix.load(p)
    assert loaded.tool_allowed("open_url").allowed is False
    assert loaded.path_allowed("~/scratch/a", "write").allowed is True


def test_singleton_reset():
    reset_capabilities()
    a = get_capabilities()
    b = get_capabilities()
    assert a is b
    reset_capabilities()
    assert get_capabilities() is not a


def test_aria_tools_schemas_use_matrix(monkeypatch):
    """schemas_for_route should hide local-only tools from the cloud catalog."""
    import anion_capability as cap
    monkeypatch.setattr(cap, "_global_caps", CapabilityMatrix())
    from assistant.aria_tools import LOCAL_ONLY_TOOLS, schemas_for_route

    cloud_names = {s["function"]["name"] for s in schemas_for_route("cloud")}
    assert LOCAL_ONLY_TOOLS.isdisjoint(cloud_names)
    local_names = {s["function"]["name"] for s in schemas_for_route("local")}
    assert LOCAL_ONLY_TOOLS.issubset(local_names) or not LOCAL_ONLY_TOOLS
