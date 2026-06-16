"""
system.testing — Phase TEST production-grade testing harness for Anion.

This package implements full-system validation: feature discovery, health
checks, UI truth tests, assistant/ARIA workflow tests, semantic filesystem
tests, safety tests, chaos tests, performance tests, end-to-end scenario
runners, and a final production-readiness gate.

Design principles
-----------------
1. **Truth over green checks.** Tests never fake success. If a service is
   unavailable, the result is `degraded` or `skipped` with an honest reason.
2. **Isolated test environment.** Tests that create state use
   `~/.anion/test_runs/<timestamp>/` and never pollute production data.
3. **Self-contained.** Uses only the standard library plus what is already
   installed for Anion. Optional integrations (pytest, httpx) are detected.
4. **Discover-first.** Every test run begins with feature discovery so new
   modules show up automatically as `UNTESTED`.

Public entry points
-------------------
- `system.testing.test_runner.TestRunner` — orchestrates a run.
- `anion_test.py` (repo root) — CLI front-end exposed as `anion test ...`.
"""

from __future__ import annotations

# Public version of the harness.  Bumped whenever the contract of the
# generated reports changes in a backwards-incompatible way.
HARNESS_VERSION = "1.0.0"

__all__ = ["HARNESS_VERSION"]
