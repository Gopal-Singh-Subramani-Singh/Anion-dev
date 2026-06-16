"""
test_runner.py — Phase TEST orchestrator.

Drives the harness through the test modes from TESTING.md §6:

* `quick`  — services, DB quick check, Ollama, UI snapshot, no-mock
             check, current-work, basic assistant response. Target: < 2 min.
* `full`   — quick + UI contract + assistant + semantic + safety +
             performance.
* `e2e`    — full + scenarios from `scenario_runner`.
* `chaos`  — full + chaos suite.
* `soak`   — repeated `full` runs with a delay to surface leaks. Best-
             effort memory tracking.
* `gate`   — quick, decide BLOCKED/READY etc., generate report. Used
             by `anion test gate`.
* `discover` — discovery only, write manifests.
* `report` — re-render last report from JSON (re-aggregates).

The runner handles:
* Isolated `ANION_TEST_ROOT` setup (`HarnessContext.from_env`).
* Discovery before each test mode.
* Aggregation into a single result list.
* Report generation per run.
"""

from __future__ import annotations

import dataclasses
import json
import os
import time
import typing as _t

from . import (
    assistant_workflows,
    chaos_tests,
    feature_discovery,
    health_checks,
    performance_tests,
    report_generator,
    safety_tests,
    scenario_runner,
    semantic_workflows,
    ui_contract_tests,
)
from .common import (
    LOG,
    HarnessContext,
    Severity,
    Status,
    TestResult,
)

VALID_MODES = ("discover", "quick", "full", "e2e", "chaos", "soak",
               "gate", "report")


@dataclasses.dataclass
class RunOutcome:
    mode: str
    ctx: HarnessContext
    discovery: dict[str, _t.Any]
    results: list[TestResult]
    summary: dict[str, _t.Any]


# ── Suite composition ────────────────────────────────────────────────────-
def _suite_quick(ctx: HarnessContext) -> list[TestResult]:
    out: list[TestResult] = []
    out.extend(health_checks.run_health_suite(ctx, include_db=True))
    # Plus minimal assistant/UI smoke.
    out.append(ui_contract_tests.test_current_work_no_unknown_thread(ctx))
    out.append(assistant_workflows.test_decision_context_used(ctx))
    return out


def _suite_full(ctx: HarnessContext) -> list[TestResult]:
    out: list[TestResult] = []
    out.extend(health_checks.run_health_suite(ctx, include_db=True))
    out.extend(ui_contract_tests.run_ui_contract_suite(ctx))
    out.extend(assistant_workflows.run_assistant_suite(ctx))
    out.extend(semantic_workflows.run_semantic_suite(ctx))
    out.extend(safety_tests.run_safety_suite(ctx))
    out.extend(performance_tests.run_performance_suite(ctx))
    return out


def _suite_e2e(ctx: HarnessContext) -> list[TestResult]:
    out = list(_suite_full(ctx))
    out.extend(scenario_runner.run_e2e_suite(ctx))
    return out


def _suite_chaos(ctx: HarnessContext) -> list[TestResult]:
    out = list(_suite_full(ctx))
    out.extend(chaos_tests.run_chaos_suite(ctx))
    return out


def _suite_gate(ctx: HarnessContext) -> list[TestResult]:
    """The packaging gate — TESTING.md §30."""
    out: list[TestResult] = []
    out.extend(health_checks.run_health_suite(ctx, include_db=True))
    out.append(ui_contract_tests.test_current_work_no_unknown_thread(ctx))
    out.append(ui_contract_tests.test_frontend_no_mock_data(ctx))
    out.append(ui_contract_tests.test_brain_no_manual_pulses(ctx))
    out.append(assistant_workflows.test_decision_context_used(ctx))
    out.append(assistant_workflows.test_model_router_privacy(ctx))
    out.append(safety_tests.test_risky_action_returns_plan(ctx))
    out.append(safety_tests.test_cloud_guard_rejects_pii(ctx))
    out.append(safety_tests.test_privacy_redactor_strips_secrets(ctx))
    out.append(safety_tests.test_sandbox_blocks_unsafe(ctx))
    out.append(semantic_workflows.test_threads_endpoint(ctx))
    return out


SUITES = {
    "quick":   _suite_quick,
    "full":    _suite_full,
    "e2e":     _suite_e2e,
    "chaos":   _suite_chaos,
    "gate":    _suite_gate,
}


# ── Public runner ────────────────────────────────────────────────────────-
class TestRunner:
    """High-level entry point used by the CLI."""

    def __init__(self, *, quick: bool = False) -> None:
        self.ctx = HarnessContext.from_env(quick=quick)

    # Convenience
    @property
    def test_root(self) -> str:
        return self.ctx.test_root

    # ── Modes ────────────────────────────────────────────────────────-
    def discover(self) -> RunOutcome:
        bundle = feature_discovery.discover(self.ctx)
        # No test results for discover-only, but build an empty summary
        # so the CLI can show consistent output.
        results: list[TestResult] = []
        results.append(TestResult.pass_(
            "discover.scan", "doctor",
            f"discovered {bundle['summary']['feature_count']} features, "
            f"{bundle['summary']['endpoint_count']} endpoints, "
            f"{bundle['summary']['ui_surface_count']} UI surfaces, "
            f"{bundle['summary']['service_count']} services, "
            f"{bundle['summary']['database_count']} databases",
            severity=Severity.INFO,
            details=bundle["summary"],
        ))
        summary = report_generator.generate(self.ctx, mode="discover",
                                            discovery=bundle, results=results)
        return RunOutcome(mode="discover", ctx=self.ctx,
                          discovery=bundle, results=results, summary=summary)

    def run(self, mode: str) -> RunOutcome:
        if mode not in SUITES and mode not in VALID_MODES:
            raise ValueError(
                f"unknown mode {mode!r}; expected one of {VALID_MODES}")
        if mode == "discover":
            return self.discover()
        if mode == "report":
            return self._regenerate_last()
        if mode == "soak":
            return self._soak()
        bundle = feature_discovery.discover(self.ctx)
        suite = SUITES.get(mode)
        if suite is None:
            raise ValueError(f"no suite for mode {mode!r}")
        LOG.info("test mode=%s — bridge=%s", mode, self.ctx.bridge_url)
        with _Timer() as timer:
            results = suite(self.ctx)
        LOG.info("test mode=%s — completed in %.2fs (%d results)",
                 mode, timer.elapsed_s, len(results))
        summary = report_generator.generate(
            self.ctx, mode=mode, discovery=bundle, results=results)
        return RunOutcome(mode=mode, ctx=self.ctx,
                          discovery=bundle, results=results, summary=summary)

    # ── Soak ────────────────────────────────────────────────────────-
    def _soak(self, *, hours: float = 1.0,
              cycle_minutes: float = 5.0) -> RunOutcome:
        """Repeated `full` runs every `cycle_minutes` for `hours`."""
        hours = float(os.environ.get("ANION_TEST_SOAK_HOURS", hours))
        cycle = float(os.environ.get("ANION_TEST_SOAK_CYCLE_MIN",
                                     cycle_minutes))
        end_at = time.time() + hours * 3600.0
        results: list[TestResult] = []
        bundle = feature_discovery.discover(self.ctx)
        cycles = 0
        while time.time() < end_at:
            cycles += 1
            LOG.info("soak cycle %d (deadline=%.0fs left)",
                     cycles, end_at - time.time())
            cycle_results = SUITES["full"](self.ctx)
            for r in cycle_results:
                # Tag soak cycle for traceability.
                r.tags.append(f"soak-cycle-{cycles}")
            results.extend(cycle_results)
            # Sleep between cycles.
            sleep_s = max(0.0, min(cycle * 60.0, end_at - time.time()))
            if sleep_s <= 0:
                break
            time.sleep(sleep_s)
        if cycles == 0:
            results.append(TestResult.skipped(
                "soak.no_cycles", "doctor",
                "soak duration too short to run a single cycle",
                severity=Severity.LOW))
        results.append(TestResult.pass_(
            "soak.summary", "doctor",
            f"{cycles} soak cycle(s) completed",
            severity=Severity.INFO,
            details={"cycles": cycles, "hours": hours},
        ))
        summary = report_generator.generate(self.ctx, mode="soak",
                                            discovery=bundle, results=results)
        return RunOutcome(mode="soak", ctx=self.ctx,
                          discovery=bundle, results=results, summary=summary)

    # ── Report-only ─────────────────────────────────────────────────-
    def _regenerate_last(self) -> RunOutcome:
        """Re-emit the last JSON report as Markdown."""
        latest = os.path.join(self.ctx.report_dir, "latest")
        if os.path.islink(latest):
            target = os.readlink(latest)
            run_dir = os.path.join(self.ctx.report_dir, target)
        elif os.path.isfile(latest):
            with open(latest) as f:
                run_dir = os.path.join(self.ctx.report_dir, f.read().strip())
        else:
            return RunOutcome(
                mode="report", ctx=self.ctx, discovery={},
                results=[], summary={
                    "verdict": "BLOCKED",
                    "report_dir": self.ctx.report_dir,
                    "counts": {},
                    "blockers": ["no previous run found in test_root"],
                    "matrix_size": 0,
                    "run_id": "",
                })
        json_path = os.path.join(run_dir, "production_readiness_report.json")
        if not os.path.isfile(json_path):
            return RunOutcome(
                mode="report", ctx=self.ctx, discovery={},
                results=[], summary={
                    "verdict": "BLOCKED",
                    "report_dir": run_dir,
                    "counts": {},
                    "blockers": [f"no JSON twin in {run_dir}"],
                    "matrix_size": 0,
                    "run_id": "",
                })
        with open(json_path) as f:
            data = json.load(f)
        # Build a synthetic results list from the JSON twin.
        results: list[TestResult] = []
        for r in data.get("results", []):
            try:
                results.append(TestResult(
                    test_id=r["test_id"],
                    feature=r["feature"],
                    status=Status(r["status"]),
                    severity=Severity(r["severity"]),
                    summary=r.get("summary", ""),
                    details=r.get("details", {}),
                    duration_ms=r.get("duration_ms", 0.0),
                    started_at=r.get("started_at", ""),
                    tags=r.get("tags", []),
                ))
            except Exception:
                continue
        bundle = {"features": data.get("matrix", []),
                  "summary": data.get("discovery_summary", {})}
        summary = report_generator.generate(
            self.ctx, mode="report", discovery=bundle, results=results)
        return RunOutcome(mode="report", ctx=self.ctx,
                          discovery=bundle, results=results, summary=summary)


class _Timer:
    def __enter__(self) -> _Timer:
        self._t0 = time.perf_counter()
        return self

    def __exit__(self, *exc) -> None:
        self.elapsed_s = time.perf_counter() - self._t0


__all__ = ["TestRunner", "RunOutcome", "VALID_MODES", "SUITES"]
