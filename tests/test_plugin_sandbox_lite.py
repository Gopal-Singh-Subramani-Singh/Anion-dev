"""Tests for the plugin sandbox-lite layer in anion_terminal1.py.

Covers:
  * _resolve_plugin_limits: defaults, META override, hard-ceiling
    clamp, malformed values, capabilities sanitization.
  * _apply_plugin_rlimits: invokes setrlimit with the right pairs;
    silently no-ops when individual setrlimit calls fail.
  * _audit_plugin_call: writes one valid JSON line, truncates the
    return_preview, creates parent dirs, never raises.
  * PluginManager.call(): end-to-end through a real mp.Process, with
    a tmp plugin file. Verifies success path, timeout enforcement,
    audit-log emission, and that META-declared timeouts are honoured
    but capped at the ceiling.
"""
from __future__ import annotations

import json
import sys
import textwrap
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SYSTEM = REPO_ROOT / "system"
sys.path.insert(0, str(SYSTEM))

import anion_terminal1 as t  # noqa: E402

# ─── _resolve_plugin_limits ─────────────────────────────────────────


class TestResolveLimits:
    def test_empty_meta_uses_defaults(self):
        out = t._resolve_plugin_limits({})
        s = t.PLUGIN_SANDBOX_LIMITS
        assert out["timeout_s"] == s["default_timeout_s"]
        assert out["memory_mb"] == s["default_memory_mb"]
        assert out["max_fds"] == s["default_max_fds"]
        assert out["max_fsize_mb"] == s["default_max_fsize_mb"]
        assert out["capabilities"] == []

    def test_none_meta_uses_defaults(self):
        out = t._resolve_plugin_limits(None)
        assert out["timeout_s"] == t.PLUGIN_SANDBOX_LIMITS["default_timeout_s"]

    def test_meta_overrides_within_ceiling(self):
        out = t._resolve_plugin_limits({
            "timeout_s": 60,
            "max_memory_mb": 512,
            "max_fds": 128,
            "max_fsize_mb": 50,
        })
        assert out["timeout_s"] == 60
        assert out["memory_mb"] == 512
        assert out["max_fds"] == 128
        assert out["max_fsize_mb"] == 50

    def test_meta_clamps_to_ceiling(self):
        out = t._resolve_plugin_limits({
            "timeout_s": 9999,
            "max_memory_mb": 999_999,
            "max_fds": 999_999,
            "max_fsize_mb": 999_999,
        })
        s = t.PLUGIN_SANDBOX_LIMITS
        assert out["timeout_s"] == s["max_timeout_s"]
        assert out["memory_mb"] == s["max_memory_mb"]
        assert out["max_fds"] == s["max_max_fds"]
        assert out["max_fsize_mb"] == s["max_max_fsize_mb"]

    def test_negative_or_zero_values_floored_to_one(self):
        out = t._resolve_plugin_limits({
            "timeout_s": 0,
            "max_memory_mb": -10,
            "max_fds": 0,
            "max_fsize_mb": 0,
        })
        assert out["timeout_s"] == 1
        assert out["memory_mb"] == 1
        assert out["max_fds"] == 1
        assert out["max_fsize_mb"] == 1

    def test_garbage_meta_falls_back_to_defaults(self):
        out = t._resolve_plugin_limits({
            "timeout_s": "not a number",
            "max_memory_mb": None,
            "max_fds": [],
        })
        s = t.PLUGIN_SANDBOX_LIMITS
        assert out["timeout_s"] == s["default_timeout_s"]
        assert out["memory_mb"] == s["default_memory_mb"]
        assert out["max_fds"] == s["default_max_fds"]

    def test_capabilities_sanitised(self):
        out = t._resolve_plugin_limits({
            "capabilities": [
                "fs.read",
                "net",
                None,                # dropped
                12345,               # cast to str
                "x" * 200,           # truncated to 64 chars
            ]
        })
        caps = out["capabilities"]
        assert "fs.read" in caps
        assert "net" in caps
        assert "12345" in caps
        # None was dropped — only 4 entries remain.
        assert len(caps) == 4
        # Long string truncated.
        assert all(len(c) <= 64 for c in caps)

    def test_capabilities_non_list_becomes_empty(self):
        for bad in ("string", 123, None, {"k": "v"}):
            out = t._resolve_plugin_limits({"capabilities": bad})
            assert out["capabilities"] == []

    def test_capabilities_capped_at_32_entries(self):
        out = t._resolve_plugin_limits({
            "capabilities": [f"cap_{i}" for i in range(100)]
        })
        assert len(out["capabilities"]) == 32


# ─── _apply_plugin_rlimits ─────────────────────────────────────────


class TestApplyRlimits:
    def test_calls_setrlimit_with_expected_resources(self):
        calls = []

        def _fake_setrlimit(which, pair):
            calls.append((which, pair))

        out = t._apply_plugin_rlimits(
            {"timeout_s": 30, "memory_mb": 256, "max_fds": 64,
             "max_fsize_mb": 10},
            set_func=_fake_setrlimit,
        )
        names = [n for (n, _) in out]
        # All four limits must be applied on Linux.
        assert "RLIMIT_AS" in names
        assert "RLIMIT_CPU" in names
        assert "RLIMIT_NOFILE" in names
        assert "RLIMIT_FSIZE" in names

        # Memory cap = 256 MB = 256 * 1024 * 1024 bytes.
        as_call = next(c for c in calls if c[1][0] == 256 * 1024 * 1024)
        assert as_call[1] == (256 * 1024 * 1024, 256 * 1024 * 1024)

        # CPU cap = 30 soft, 35 hard (5s grace).
        cpu_call = next(c for c in calls if c[1][0] == 30 and c[1][1] == 35)
        assert cpu_call is not None

        # NOFILE = 64 soft and hard.
        nf_call = next(c for c in calls if c[1] == (64, 64))
        assert nf_call is not None

        # FSIZE = 10 MB = 10 * 1024 * 1024.
        fs_call = next(c for c in calls if c[1][0] == 10 * 1024 * 1024)
        assert fs_call[1] == (10 * 1024 * 1024, 10 * 1024 * 1024)

    def test_one_setrlimit_failure_does_not_block_others(self):
        calls = []

        def _fake(which, pair):
            calls.append((which, pair))
            # Fail on the first call only.
            if len(calls) == 1:
                raise PermissionError("simulated")

        out = t._apply_plugin_rlimits(
            {"timeout_s": 30, "memory_mb": 256, "max_fds": 64,
             "max_fsize_mb": 10},
            set_func=_fake,
        )
        # First call failed → that name not in `applied`. But the
        # other three must still have been attempted and applied.
        assert len(out) == 3

    def test_returns_empty_when_resource_unimportable(self, monkeypatch):
        # Hide the resource module so the fallback path runs.
        real_import = __builtins__["__import__"] if isinstance(
            __builtins__, dict
        ) else __import__

        def _fake_import(name, *args, **kw):
            if name == "resource":
                raise ImportError("no resource module here")
            return real_import(name, *args, **kw)

        monkeypatch.setattr("builtins.__import__", _fake_import)
        out = t._apply_plugin_rlimits({"timeout_s": 30, "memory_mb": 256})
        assert out == []


# ─── _audit_plugin_call ─────────────────────────────────────────────


class TestAuditLog:
    def test_writes_one_json_line(self, tmp_path: Path):
        log = tmp_path / "audit.log"
        ok = t._audit_plugin_call(
            {"name": "hello", "status": "ok", "args": ["world"]},
            log_path=log,
        )
        assert ok is True
        contents = log.read_text(encoding="utf-8").strip().splitlines()
        assert len(contents) == 1
        rec = json.loads(contents[0])
        assert rec["name"] == "hello"
        assert rec["status"] == "ok"
        assert rec["args"] == ["world"]
        assert "ts" in rec  # auto-stamped

    def test_creates_parent_dirs(self, tmp_path: Path):
        log = tmp_path / "subdir" / "deeper" / "audit.log"
        assert not log.parent.exists()
        ok = t._audit_plugin_call({"name": "p"}, log_path=log)
        assert ok is True
        assert log.exists()

    def test_truncates_return_preview(self, tmp_path: Path):
        log = tmp_path / "audit.log"
        big = "X" * 10_000
        t._audit_plugin_call(
            {"name": "big", "return_preview": big}, log_path=log
        )
        rec = json.loads(log.read_text().strip().splitlines()[-1])
        assert len(rec["return_preview"]) == 500

    def test_truncates_args_list(self, tmp_path: Path):
        log = tmp_path / "audit.log"
        many = list(range(50))
        t._audit_plugin_call({"name": "p", "args": many}, log_path=log)
        rec = json.loads(log.read_text().strip().splitlines()[-1])
        # Capped at 16 entries, each cast to str.
        assert len(rec["args"]) == 16
        assert rec["args"][0] == "0"

    def test_never_raises_when_log_unwritable(self, tmp_path: Path):
        # Point at a path under a regular file (so mkdir fails).
        blocker = tmp_path / "regular_file"
        blocker.write_text("x")
        bad_log = blocker / "child.log"  # mkdir parent will fail
        ok = t._audit_plugin_call({"name": "p"}, log_path=bad_log)
        assert ok is False  # but no exception bubbled up

    def test_appends_not_overwrites(self, tmp_path: Path):
        log = tmp_path / "audit.log"
        t._audit_plugin_call({"name": "first"}, log_path=log)
        t._audit_plugin_call({"name": "second"}, log_path=log)
        lines = log.read_text().strip().splitlines()
        assert len(lines) == 2
        assert json.loads(lines[0])["name"] == "first"
        assert json.loads(lines[1])["name"] == "second"


# ─── PluginManager.call() end-to-end ────────────────────────────────


PLUGIN_SOURCE_OK = textwrap.dedent("""
    META = {"name": "tester", "version": "1.0", "description": "Test plugin",
            "capabilities": ["fs.read"]}

    def run(args, ctx):
        return f"hello-{('-'.join(args)) if args else 'world'}"
""")


PLUGIN_SOURCE_TIMEOUT = textwrap.dedent("""
    import time
    META = {"name": "stuck", "version": "1.0", "description": "Hangs",
            "timeout_s": 2}

    def run(args, ctx):
        time.sleep(60)
        return "should-not-return"
""")


PLUGIN_SOURCE_CRASH = textwrap.dedent("""
    META = {"name": "crash", "version": "1.0", "description": "Raises"}

    def run(args, ctx):
        raise RuntimeError("boom")
""")


class _StubShell:
    model = "test-model"
    dryrun = False
    safe = True


def _make_manager(plugins_dir: Path, monkeypatch) -> t.PluginManager:
    """Spin up a PluginManager pointed at a tmp plugin dir."""
    monkeypatch.setattr(t, "PLUGINS_DIR", plugins_dir)
    monkeypatch.setattr(t, "PLUGINS_CONFIG", plugins_dir / "config.json")
    return t.PluginManager(_StubShell())


class TestPluginManagerCall:
    def test_happy_path_returns_ok_and_audit_logged(
        self, tmp_path: Path, monkeypatch
    ):
        plugins = tmp_path / "plugins"
        plugins.mkdir()
        (plugins / "tester.py").write_text(PLUGIN_SOURCE_OK)

        audit = tmp_path / "audit.log"
        monkeypatch.setattr(t, "PLUGIN_AUDIT_LOG", audit)

        mgr = _make_manager(plugins, monkeypatch)
        ok, payload = mgr.call("tester", ["alpha", "beta"])
        assert ok is True
        assert payload == "hello-alpha-beta"

        assert audit.exists()
        rec = json.loads(audit.read_text().strip().splitlines()[-1])
        assert rec["name"] == "tester"
        assert rec["status"] == "ok"
        assert rec["return_preview"] == "hello-alpha-beta"
        # Capabilities advertised in META are surfaced in the audit.
        assert rec["capabilities"] == ["fs.read"]
        # Limits applied are recorded so the operator can audit.
        assert rec["limits"]["timeout_s"] >= 1
        assert rec["limits"]["memory_mb"] >= 1

    def test_timeout_meta_enforced(self, tmp_path: Path, monkeypatch):
        plugins = tmp_path / "plugins"
        plugins.mkdir()
        (plugins / "stuck.py").write_text(PLUGIN_SOURCE_TIMEOUT)

        audit = tmp_path / "audit.log"
        monkeypatch.setattr(t, "PLUGIN_AUDIT_LOG", audit)

        mgr = _make_manager(plugins, monkeypatch)
        started = time.monotonic()
        ok, payload = mgr.call("stuck", [])
        elapsed = time.monotonic() - started
        assert ok is False
        assert "timed out" in payload
        # META said timeout_s=2; we should be done within ~5 s
        # (the +2s SIGTERM grace + some scheduling slack).
        assert elapsed < 8.0, f"timeout took {elapsed:.1f}s — too slow"

        rec = json.loads(audit.read_text().strip().splitlines()[-1])
        assert rec["status"] == "timeout"
        assert rec["name"] == "stuck"

    def test_explicit_timeout_overrides_meta(
        self, tmp_path: Path, monkeypatch
    ):
        """Caller-supplied timeout takes precedence over META."""
        plugins = tmp_path / "plugins"
        plugins.mkdir()
        # META wants 60s, caller passes 1s.
        src = PLUGIN_SOURCE_TIMEOUT.replace("timeout_s\": 2", "timeout_s\": 60")
        (plugins / "stuck.py").write_text(src)

        audit = tmp_path / "audit.log"
        monkeypatch.setattr(t, "PLUGIN_AUDIT_LOG", audit)

        mgr = _make_manager(plugins, monkeypatch)
        started = time.monotonic()
        ok, payload = mgr.call("stuck", [], timeout=1)
        elapsed = time.monotonic() - started
        assert ok is False
        assert "timed out after 1s" in payload
        assert elapsed < 6.0

    def test_caller_timeout_clamped_to_ceiling(
        self, tmp_path: Path, monkeypatch
    ):
        """Caller cannot escape the hard ceiling by passing a huge value."""
        plugins = tmp_path / "plugins"
        plugins.mkdir()
        (plugins / "tester.py").write_text(PLUGIN_SOURCE_OK)

        mgr = _make_manager(plugins, monkeypatch)

        # Capture limits passed to _worker.
        recorded_limits = {}

        real_proc = t._PLUGIN_MP_CTX.Process

        def _fake_proc(target=None, args=(), **kw):
            # args = (module_path, name, args, ctx, q, limits)
            if len(args) >= 6:
                recorded_limits.update(args[5])
            return real_proc(target=target, args=args, **kw)

        monkeypatch.setattr(t._PLUGIN_MP_CTX, "Process", _fake_proc)
        ok, _ = mgr.call("tester", [], timeout=99999)
        assert ok is True
        assert recorded_limits.get("timeout_s") == \
            t.PLUGIN_SANDBOX_LIMITS["max_timeout_s"]

    def test_crashing_plugin_returns_error_and_audited(
        self, tmp_path: Path, monkeypatch
    ):
        plugins = tmp_path / "plugins"
        plugins.mkdir()
        (plugins / "crash.py").write_text(PLUGIN_SOURCE_CRASH)

        audit = tmp_path / "audit.log"
        monkeypatch.setattr(t, "PLUGIN_AUDIT_LOG", audit)

        mgr = _make_manager(plugins, monkeypatch)
        ok, payload = mgr.call("crash", [])
        assert ok is False
        assert "boom" in payload

        rec = json.loads(audit.read_text().strip().splitlines()[-1])
        assert rec["status"] == "error"
