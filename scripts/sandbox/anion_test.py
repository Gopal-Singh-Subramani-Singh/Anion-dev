#!/usr/bin/env python3
"""
anion_test.py — Phase TEST CLI front-end.

Usage:

    python3 anion_test.py discover
    python3 anion_test.py quick
    python3 anion_test.py full
    python3 anion_test.py e2e
    python3 anion_test.py chaos
    python3 anion_test.py soak --hours 1
    python3 anion_test.py gate
    python3 anion_test.py report

This is a thin wrapper around `system.testing.test_runner.TestRunner`.
It prints a JSON summary to stdout (machine-readable) and a Markdown
verdict line to stderr (human-readable). Detailed reports are written
under `~/.anion/test_runs/<timestamp>/reports/<run_id>/`.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SYS_DIR = os.path.join(HERE, "system")
if SYS_DIR not in sys.path:
    sys.path.insert(0, SYS_DIR)
if HERE not in sys.path:
    sys.path.insert(0, HERE)


def _err(msg: str) -> None:
    print(msg, file=sys.stderr)


def _print_summary(outcome) -> int:
    summary = outcome.summary
    verdict = summary.get("verdict", "UNKNOWN")
    # Human-readable to stderr.
    from system.testing.report_generator import short_console
    _err(short_console(verdict, summary))
    # Machine-readable to stdout.
    payload = {
        "mode": outcome.mode,
        "verdict": verdict,
        "report_dir": summary.get("report_dir"),
        "counts": summary.get("counts", {}),
        "blockers": summary.get("blockers", []),
        "discovery_summary": (outcome.discovery or {}).get("summary", {}),
        "test_root": outcome.ctx.test_root,
    }
    print(json.dumps(payload, indent=2, default=str))
    # Exit codes mirror `gate` semantics.
    return _exit_code_for_verdict(verdict)


def _exit_code_for_verdict(v: str) -> int:
    return {
        "READY_FOR_PACKAGING":  0,
        "READY_WITH_WARNINGS":  0,
        "NOT_READY":            2,
        "BLOCKED":              3,
        "UNKNOWN":              4,
    }.get(v, 4)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="anion_test", description="Anion Phase TEST harness")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("discover", help="Scan the repo and emit feature manifests")
    sub.add_parser("quick",    help="Quick smoke test (~ < 2 min)")
    sub.add_parser("full",     help="Full suite (health + UI + assistant + safety + perf)")
    sub.add_parser("e2e",      help="Full suite + scenario runs")
    sub.add_parser("chaos",    help="Full suite + chaos / degraded-state tests")
    soak = sub.add_parser("soak", help="Long-running stability test")
    soak.add_argument("--hours", type=float, default=1.0,
                      help="duration in hours (default 1)")
    sub.add_parser("gate",     help="Packaging gate (subset gating tests)")
    sub.add_parser("report",   help="Re-render the latest run report")

    args = parser.parse_args(argv)

    from system.testing.test_runner import TestRunner

    runner = TestRunner(quick=(args.cmd == "quick"))

    if args.cmd == "soak":
        os.environ["ANION_TEST_SOAK_HOURS"] = str(args.hours)
        outcome = runner.run("soak")
    else:
        outcome = runner.run(args.cmd)

    return _print_summary(outcome)


if __name__ == "__main__":
    sys.exit(main())
