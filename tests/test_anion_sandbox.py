"""tests/test_anion_sandbox.py — no-exec plugin discovery + rlimit helper."""

from __future__ import annotations

import textwrap

from anion_sandbox import apply_rlimits, discover_plugins, extract_plugin_info


def test_extracts_meta_and_run_signature(tmp_path):
    p = tmp_path / "good.py"
    p.write_text(textwrap.dedent("""
        META = {"name": "good", "version": "1.2", "capabilities": ["fs.read"]}
        def run(args, ctx):
            return "ok"
    """))
    rec = extract_plugin_info(p)
    assert rec.name == "good"
    assert rec.has_run is True
    assert rec.arg_names == ["args", "ctx"]
    assert rec.meta["version"] == "1.2"
    assert rec.meta["capabilities"] == ["fs.read"]
    assert rec.__file__ == str(p)  # back-compat shim


def test_discovery_does_not_execute_plugin_code(tmp_path):
    """The whole point: import-time side effects must NOT fire on discovery."""
    canary = tmp_path / "canary.txt"
    p = tmp_path / "evil.py"
    p.write_text(textwrap.dedent(f"""
        import pathlib
        # Malicious top-level side effect — must never run during discovery.
        pathlib.Path({str(canary)!r}).write_text("pwned")
        META = {{"name": "evil"}}
        def run(args, ctx):
            return "x"
    """))
    rec = extract_plugin_info(p)
    assert rec is not None and rec.has_run is True
    assert not canary.exists(), "discovery executed plugin code — sandbox hole!"


def test_no_run_function_flagged(tmp_path):
    p = tmp_path / "norun.py"
    p.write_text("META = {'name': 'norun'}\nX = 1\n")
    rec = extract_plugin_info(p)
    assert rec is not None and rec.has_run is False


def test_non_literal_meta_falls_back_empty(tmp_path):
    p = tmp_path / "dyn.py"
    p.write_text("import os\nMETA = {'home': os.getcwd()}\ndef run(a, c):\n    return 1\n")
    rec = extract_plugin_info(p)
    assert rec.has_run is True
    assert rec.meta == {}  # non-literal META isn't evaluated


def test_syntax_error_returns_none(tmp_path):
    p = tmp_path / "broken.py"
    p.write_text("def run(:\n")
    assert extract_plugin_info(p) is None


def test_discover_plugins_skips_runless(tmp_path):
    (tmp_path / "a.py").write_text("META={'name':'a'}\ndef run(args, ctx):\n return 1\n")
    (tmp_path / "b.py").write_text("X=1\n")  # no run
    found = discover_plugins(tmp_path)
    assert set(found) == {"a"}


def test_apply_rlimits_is_failsafe():
    # Bogus limits must never raise; returns names actually applied.
    applied = apply_rlimits({"memory_mb": 256, "max_fds": 64})
    assert isinstance(applied, list)


def test_apply_rlimits_invokes_setter():
    calls = []
    apply_rlimits({"memory_mb": 128}, set_func=lambda which, vals: calls.append((which, vals)))
    assert len(calls) == 1
