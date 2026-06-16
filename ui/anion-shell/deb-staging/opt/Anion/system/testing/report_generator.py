"""
report_generator.py — Phase TEST production-readiness report.

Implements TESTING.md §29-§30. Consumes:
* `discovery` bundle from `feature_discovery.discover()`,
* `results: list[TestResult]` from one or more suites,
* `mode`: the test mode that was executed.

Produces a directory under `<test_root>/reports/<run_id>/` with:

* `production_readiness_report.md`
* `production_readiness_report.json`
* `feature_test_matrix.md`
* `failures.md`
* `performance_report.md`
* `chaos_report.md`
* `ui_truth_report.md`
* `safety_report.md`
* `packaging_blockers.md`

It also emits a `latest` symlink so external tooling can find the most
recent run trivially.

Readiness verdict — TESTING.md §30:
* `BLOCKED`               — any critical FAIL/ERROR or any
                            packaging-blocker tag.
* `NOT_READY`             — any critical DEGRADED or any required
                            feature is UNTESTED.
* `READY_WITH_WARNINGS`   — all critical PASS, but high-severity
                            DEGRADED/FAIL exist.
* `READY_FOR_PACKAGING`   — every critical/high check is PASS or
                            informational.
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import typing as _t

from .common import (
    HARNESS_VERSION,
    HarnessContext,
    Severity,
    Status,
    TestResult,
)
from .test_registry import REGISTRY, build_matrix


# ── Aggregation ──────────────────────────────────────────────────────────-
def _bucket(results: _t.Sequence[TestResult]) -> dict[str, list[TestResult]]:
    b = {s.value: [] for s in Status}
    for r in results:
        b[r.status.value].append(r)
    return b


def _has_packaging_blocker(results: _t.Sequence[TestResult]) -> bool:
    return any("packaging-blocker" in r.tags for r in results)


def compute_verdict(matrix: list[dict[str, _t.Any]],
                    results: _t.Sequence[TestResult]) -> tuple[str, list[str]]:
    """
    Returns (status, reasons). `status` is one of:
      BLOCKED | NOT_READY | READY_WITH_WARNINGS | READY_FOR_PACKAGING
    """
    blockers: list[str] = []
    has_critical_fail = False
    has_critical_degraded = False
    has_high_problem = False

    for r in results:
        bad = r.status in (Status.FAIL, Status.ERROR)
        deg = r.status == Status.DEGRADED
        if bad and r.severity == Severity.CRITICAL:
            has_critical_fail = True
            blockers.append(f"{r.test_id}: {r.summary}")
        elif "packaging-blocker" in r.tags:
            has_critical_fail = True
            blockers.append(f"{r.test_id}: {r.summary} [tagged packaging-blocker]")
        elif deg and r.severity == Severity.CRITICAL:
            has_critical_degraded = True
            blockers.append(f"{r.test_id} (degraded): {r.summary}")
        elif (bad or deg) and r.severity == Severity.HIGH:
            has_high_problem = True

    # Untested critical features. We only block on features the
    # registry actually tracks — auto-discovered Python modules without
    # a registry entry are reported separately as "new" rather than as
    # gating misses.
    registered = {entry["feature"] for entry in REGISTRY}
    untested_critical = [row["feature"] for row in matrix
                         if row["criticality"] == "critical"
                         and row["untested"]
                         and row["required"]
                         and row["feature"] in registered]
    for f in untested_critical:
        blockers.append(f"untested critical feature: {f}")

    if has_critical_fail:
        return "BLOCKED", blockers
    if has_critical_degraded or untested_critical:
        return "NOT_READY", blockers
    if has_high_problem:
        return "READY_WITH_WARNINGS", blockers
    return "READY_FOR_PACKAGING", blockers


# ── Markdown helpers ─────────────────────────────────────────────────────-
def _md_h(text: str, level: int = 1) -> str:
    return f"{'#' * level} {text}\n\n"


def _md_table(headers: _t.Sequence[str],
              rows: _t.Sequence[_t.Sequence[_t.Any]]) -> str:
    out = "| " + " | ".join(headers) + " |\n"
    out += "|" + "|".join(["---"] * len(headers)) + "|\n"
    for row in rows:
        out += "| " + " | ".join(_md_cell(c) for c in row) + " |\n"
    return out + "\n"


def _md_cell(v: _t.Any) -> str:
    if isinstance(v, list):
        return ", ".join(str(x) for x in v) if v else "—"
    if v is None:
        return "—"
    return str(v).replace("\n", " ").replace("|", "\\|")


# ── Report builders ──────────────────────────────────────────────────────-
def _build_main_md(verdict: str, reasons: list[str],
                   ctx: HarnessContext, mode: str,
                   results: _t.Sequence[TestResult],
                   matrix: list[dict[str, _t.Any]]) -> str:
    bucket = _bucket(results)
    counts = {k: len(v) for k, v in bucket.items()}
    out = ""
    out += _md_h("Anion — Production Readiness Report")
    out += f"- **Verdict:** `{verdict}`\n"
    out += f"- **Mode:** `{mode}`\n"
    out += f"- **UI mode:** `{ctx.ui_mode}`\n"
    out += f"- **Test root:** `{ctx.test_root}`\n"
    out += f"- **Bridge:** `{ctx.bridge_url}`\n"
    out += f"- **Harness version:** `{HARNESS_VERSION}`\n"
    out += f"- **Generated:** `{_dt.datetime.utcnow().isoformat()}Z`\n\n"

    out += _md_h("Headline counts", level=2)
    out += _md_table(["status", "count"],
                     [(s, counts.get(s, 0)) for s in
                      ("pass", "fail", "error", "degraded", "skipped",
                       "blocked")])

    if reasons:
        out += _md_h("Why this verdict", level=2)
        for r in reasons:
            out += f"- {r}\n"
        out += "\n"

    out += _md_h("Critical / packaging blockers", level=2)
    blockers = [r for r in results
                if "packaging-blocker" in r.tags
                or (r.severity == Severity.CRITICAL
                    and r.status in (Status.FAIL, Status.ERROR))]
    if not blockers:
        out += "_No packaging blockers._\n\n"
    else:
        out += _md_table(["id", "feature", "status", "summary"],
                         [(b.test_id, b.feature, b.status.value, b.summary)
                          for b in blockers])

    out += _md_h("Untested required features", level=2)
    # Only flag features tracked by the registry — random Python modules
    # discovered by the scanner are not necessarily product features.
    registered_features = {entry["feature"] for entry in REGISTRY}
    untested = [row for row in matrix
                if row["untested"]
                and row["required"]
                and row["feature"] in registered_features]
    if not untested:
        out += "_All required features have at least one test._\n\n"
    else:
        out += _md_table(
            ["feature", "criticality", "tests_required",
             "endpoints", "ui_surfaces"],
            [(r["feature"], r["criticality"], r["tests_required"],
              r["endpoints"], [u.get("id") for u in r["ui_surfaces"]])
             for r in untested])

    out += _md_h("Recommended fix order", level=2)
    suggestions = []
    if verdict == "BLOCKED":
        suggestions.append("1. Resolve every CRITICAL failure listed above (each is a packaging blocker).")
        suggestions.append("2. Re-run `anion test gate` to re-evaluate.")
    elif verdict == "NOT_READY":
        suggestions.append("1. Address CRITICAL degraded checks (often a missing service or DB).")
        suggestions.append("2. Add tests for any required feature still flagged untested.")
        suggestions.append("3. Re-run `anion test gate`.")
    elif verdict == "READY_WITH_WARNINGS":
        suggestions.append("1. Triage HIGH-severity FAIL/DEGRADED checks before packaging.")
        suggestions.append("2. Document any remaining limitations in release notes.")
    else:
        suggestions.append("Anion looks production-ready. Proceed with packaging.")
    for s in suggestions:
        out += f"- {s}\n"
    out += "\n"

    out += _md_h("All results", level=2)
    out += _md_table(
        ["id", "feature", "status", "severity", "summary", "tags"],
        [(r.test_id, r.feature, r.status.value, r.severity.value,
          r.summary, ", ".join(r.tags) or "—")
         for r in results])
    return out


def _build_section_md(title: str, results: _t.Sequence[TestResult]) -> str:
    out = _md_h(title)
    if not results:
        return out + "_No relevant results._\n"
    out += _md_table(
        ["id", "feature", "status", "severity", "summary", "duration_ms"],
        [(r.test_id, r.feature, r.status.value, r.severity.value,
          r.summary, f"{r.duration_ms:.1f}")
         for r in results])
    return out


def _build_matrix_md(matrix: list[dict[str, _t.Any]]) -> str:
    out = _md_h("Feature × Test Matrix")
    out += _md_table(
        ["feature", "criticality", "required", "status",
         "tests_required", "tests_found", "endpoints", "ui_surfaces"],
        [(row["feature"], row["criticality"],
          "yes" if row["required"] else "no",
          row["status"],
          row["tests_required"], row["tests_found"],
          row["endpoints"],
          [u.get("id") if isinstance(u, dict) else u for u in row["ui_surfaces"]])
         for row in matrix])
    return out


# ── Public entry ─────────────────────────────────────────────────────────-
def generate(
    ctx: HarnessContext,
    *,
    mode: str,
    discovery: dict[str, _t.Any],
    results: _t.Sequence[TestResult],
) -> dict[str, _t.Any]:
    """
    Persist the report directory and return a dict summary suitable for
    stdout. The dict shape is:

        {
            "verdict": "...",
            "report_dir": "/abs/path",
            "counts": {pass: int, fail: int, ...},
            "blockers": [...],
            "matrix_size": int,
        }
    """
    matrix = build_matrix(discovery)
    verdict, reasons = compute_verdict(matrix, results)

    run_id = _dt.datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
    root = os.path.join(ctx.report_dir, run_id)
    os.makedirs(root, exist_ok=True)

    # Categorise results for sectioned reports.
    perf = [r for r in results if r.test_id.startswith("perf.")]
    chaos = [r for r in results if r.test_id.startswith("chaos.")]
    ui = [r for r in results if r.test_id.startswith("ui.") or r.test_id.startswith("health.ui")]
    safety = [r for r in results if r.test_id.startswith("safety.")]
    failures = [r for r in results if r.status in (Status.FAIL, Status.ERROR)]

    # Markdown reports
    files: dict[str, str] = {
        "production_readiness_report.md": _build_main_md(
            verdict, reasons, ctx, mode, results, matrix),
        "feature_test_matrix.md": _build_matrix_md(matrix),
        "failures.md": _build_section_md("Failures", failures),
        "performance_report.md": _build_section_md("Performance", perf),
        "chaos_report.md": _build_section_md("Chaos", chaos),
        "ui_truth_report.md": _build_section_md("UI Truth", ui),
        "safety_report.md": _build_section_md("Safety", safety),
        "packaging_blockers.md": _build_section_md(
            "Packaging Blockers",
            [r for r in results if "packaging-blocker" in r.tags
             or (r.severity == Severity.CRITICAL
                 and r.status in (Status.FAIL, Status.ERROR))],
        ),
    }

    for name, body in files.items():
        with open(os.path.join(root, name), "w", encoding="utf-8") as f:
            f.write(body)

    # JSON twin of the headline report.
    json_payload = {
        "harness_version": HARNESS_VERSION,
        "generated_at": _dt.datetime.utcnow().isoformat() + "Z",
        "mode": mode,
        "verdict": verdict,
        "reasons": reasons,
        "ctx": {
            "test_root": ctx.test_root,
            "bridge_url": ctx.bridge_url,
            "ollama_url": ctx.ollama_url,
            "daemon_sock": ctx.daemon_sock,
            "ui_mode": ctx.ui_mode,
        },
        "counts": {k: v for k, v in {s.value: 0 for s in Status}.items()},
        "matrix": matrix,
        "results": [r.to_dict() for r in results],
        "discovery_summary": discovery.get("summary", {}),
    }
    for r in results:
        json_payload["counts"][r.status.value] += 1

    with open(os.path.join(root, "production_readiness_report.json"),
              "w", encoding="utf-8") as f:
        json.dump(json_payload, f, indent=2, sort_keys=True, default=str)

    # Update `latest` pointer (best effort — symlinks may not be allowed).
    latest = os.path.join(ctx.report_dir, "latest")
    try:
        if os.path.islink(latest) or os.path.exists(latest):
            os.unlink(latest)
        os.symlink(run_id, latest)
    except OSError:
        try:
            with open(latest, "w") as f:
                f.write(run_id)
        except Exception:
            pass

    summary = {
        "verdict": verdict,
        "report_dir": root,
        "counts": json_payload["counts"],
        "blockers": reasons,
        "matrix_size": len(matrix),
        "run_id": run_id,
    }
    return summary


def short_console(verdict: str, summary: dict[str, _t.Any]) -> str:
    """Pretty single-line summary for CLI output."""
    counts = summary.get("counts", {})
    return (
        f"Packaging gate: {verdict}\n"
        f"  pass={counts.get('pass', 0)} fail={counts.get('fail', 0)} "
        f"degraded={counts.get('degraded', 0)} skipped={counts.get('skipped', 0)} "
        f"error={counts.get('error', 0)}\n"
        f"  report: {summary.get('report_dir')}"
    )


__all__ = ["generate", "compute_verdict", "short_console"]
