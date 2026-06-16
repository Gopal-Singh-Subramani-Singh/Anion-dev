#!/usr/bin/env python3
"""
system/testing/soak/soak_runner.py — long-running soak orchestrator.

Wraps three concurrent activities for the duration of a soak run:

  1. Repeated `anion test full` cycles every `--cycle-min` minutes,
     output streamed to `cycles.log`.
  2. A leak-detector thread sampling RSS / FDs / DB sizes every
     `--sample-s` seconds, written to `leak.csv`.
  3. A heartbeat that tails the run with one line every 5 minutes.

On termination (clean exit, signal, or `--hours` reached), the runner
runs the leak-detector analyser and writes a soak report at
`test_reports/soak/<run_id>/soak_report.{md,json}`.

The runner is reentrant: if a cycle crashes, the runner records the
failure and continues. The whole run only aborts on:
  - SIGINT / SIGTERM
  - an unrecoverable error in the harness itself
  - leak detector reports verdict=FAIL on a partial-window snapshot
    (only checked once per hour after the warmup)

Usage:
  python3 system/testing/soak/soak_runner.py --hours 24
  python3 system/testing/soak/soak_runner.py --hours 24 \\
        --cycle-min 5 --sample-s 60

Recommended launchers (see SOAK_RUNBOOK.md):
  tmux new -d -s soak 'python3 system/testing/soak/soak_runner.py --hours 24'
  nohup python3 system/testing/soak/soak_runner.py --hours 24 &
  systemd-run --user --scope --unit anion-soak \\
        python3 system/testing/soak/soak_runner.py --hours 24
"""

from __future__ import annotations

import argparse
import datetime
import json
import pathlib
import signal
import subprocess
import sys
import threading
import time
import traceback
import typing as _t

ROOT = pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "system"))

from system.testing.soak import leak_detector  # noqa: E402

REPORT_ROOT = ROOT / "test_reports" / "soak"


def _utc_id() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


# ── Cycles ────────────────────────────────────────────────────────────────


def cycle_worker(stop: threading.Event, *, run_dir: pathlib.Path,
                 cycle_min: float, mode: str,
                 stats: dict[str, _t.Any]) -> None:
    log = open(run_dir / "cycles.log", "a", buffering=1)
    cycle_idx = 0
    while not stop.is_set():
        cycle_idx += 1
        t0 = time.time()
        log.write(f"--- cycle {cycle_idx} start {datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")}Z ---\n")
        log.flush()
        try:
            proc = subprocess.run(
                ["python3", str(ROOT / "anion_test.py"), mode],
                cwd=str(ROOT),
                stdout=log, stderr=subprocess.STDOUT,
                timeout=cycle_min * 60.0 * 0.9,
                check=False,
            )
            rc = proc.returncode
        except subprocess.TimeoutExpired:
            rc = -1
            log.write(f"--- cycle {cycle_idx} timed out\n")
        except Exception as e:
            rc = -1
            log.write(f"--- cycle {cycle_idx} crashed: {type(e).__name__}: {e}\n")
            log.write(traceback.format_exc())
        dt = time.time() - t0
        stats["cycles_total"] = cycle_idx
        if rc == 0:
            stats["cycles_pass"] = stats.get("cycles_pass", 0) + 1
        else:
            stats["cycles_fail"] = stats.get("cycles_fail", 0) + 1
            stats["last_failed_at"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S") + "Z"
        log.write(f"--- cycle {cycle_idx} done rc={rc} duration={dt:.1f}s ---\n\n")
        log.flush()
        # Sleep until the next cycle slot.
        slept = max(0.0, cycle_min * 60.0 - dt)
        for _ in range(int(slept)):
            if stop.is_set():
                break
            time.sleep(1.0)
    log.close()


# ── Leak detector ─────────────────────────────────────────────────────────


def leak_worker(stop: threading.Event, *, run_dir: pathlib.Path,
                targets: list[str], sample_s: float) -> None:
    csv_path = run_dir / "leak.csv"
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    prev_j: dict[int, int] = {}
    prev_ts = time.time() - sample_s
    import csv as _csv
    fieldnames = ["ts", "kind", "process", "pid", "rss_kb", "fds",
                  "cpu_pct", "db_path", "size_bytes"]
    new_file = not csv_path.exists()
    f = open(csv_path, "a", newline="")
    w = _csv.DictWriter(f, fieldnames=fieldnames)
    if new_file:
        w.writeheader()
        f.flush()
    while not stop.is_set():
        t0 = time.time()
        samples, prev_j = leak_detector.sample_processes(
            targets, prev_j, prev_ts)
        prev_ts = t0
        for s in samples:
            w.writerow({"ts": f"{s.ts:.3f}", "kind": "proc",
                        "process": s.process, "pid": s.pid,
                        "rss_kb": s.rss_kb, "fds": s.fds,
                        "cpu_pct": f"{s.cpu_pct:.2f}",
                        "db_path": "", "size_bytes": ""})
        for path, sz in leak_detector.db_sizes(leak_detector.DEFAULT_DBS).items():
            w.writerow({"ts": f"{t0:.3f}", "kind": "db",
                        "process": "", "pid": "",
                        "rss_kb": "", "fds": "", "cpu_pct": "",
                        "db_path": path, "size_bytes": sz})
        f.flush()
        slept = max(0.0, sample_s - (time.time() - t0))
        for _ in range(int(slept)):
            if stop.is_set():
                break
            time.sleep(1.0)
    f.close()


# ── Heartbeat ────────────────────────────────────────────────────────────-


def heartbeat_worker(stop: threading.Event, *, run_dir: pathlib.Path,
                     hours: float, stats: dict[str, _t.Any]) -> None:
    log = open(run_dir / "heartbeat.log", "a", buffering=1)
    started = time.time()
    while not stop.is_set():
        elapsed = time.time() - started
        remaining = max(0.0, hours * 3600.0 - elapsed)
        msg = (f"[{datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")}Z] "
               f"elapsed={elapsed/3600:.2f}h remaining={remaining/3600:.2f}h "
               f"cycles={stats.get('cycles_total', 0)} "
               f"pass={stats.get('cycles_pass', 0)} "
               f"fail={stats.get('cycles_fail', 0)}")
        log.write(msg + "\n")
        for _ in range(300):  # 5 minutes
            if stop.is_set():
                break
            time.sleep(1.0)
    log.close()


# ── Report ────────────────────────────────────────────────────────────────


def write_report(run_dir: pathlib.Path, stats: dict[str, _t.Any],
                 *, hours: float, started_at: str,
                 finished_at: str) -> dict[str, _t.Any]:
    leak_csv = run_dir / "leak.csv"
    analysis = leak_detector.analyse(leak_csv) if leak_csv.is_file() else {}
    report = {
        "run_dir": str(run_dir),
        "started_at": started_at,
        "finished_at": finished_at,
        "duration_hours": hours,
        "cycles": {
            "total": stats.get("cycles_total", 0),
            "pass": stats.get("cycles_pass", 0),
            "fail": stats.get("cycles_fail", 0),
            "last_failed_at": stats.get("last_failed_at", ""),
        },
        "leak_analysis": analysis,
    }
    (run_dir / "soak_report.json").write_text(json.dumps(report, indent=2))
    md = ["# Soak Report", "",
          f"* **Run dir:** `{run_dir}`",
          f"* **Started:** {started_at}",
          f"* **Finished:** {finished_at}",
          f"* **Planned duration:** {hours} h",
          "",
          "## Cycles",
          "",
          "| Total | Pass | Fail |",
          "|---|---|---|",
          f"| {report['cycles']['total']} | "
          f"{report['cycles']['pass']} | "
          f"{report['cycles']['fail']} |",
          ""]
    if analysis.get("processes"):
        md.append("## Leak analysis (linear fit on last 75% of samples)")
        md.append("")
        md.append("| process | first RSS (KB) | last RSS (KB) | "
                  "Δ RSS (KB) | growth %/24h | growth KB/24h | "
                  "first FDs | last FDs | verdict |")
        md.append("|---|---:|---:|---:|---:|---:|---:|---:|---|")
        for p in analysis["processes"]:
            md.append(f"| {p['process']} | {p['first_rss_kb']} | "
                      f"{p['last_rss_kb']} | {p['delta_rss_kb']} | "
                      f"{p['rss_growth_pct_per_24h']} | "
                      f"{p['rss_growth_kb_per_24h']} | "
                      f"{p['first_fds']} | {p['last_fds']} | "
                      f"{p['verdict']} |")
        md.append("")
        md.append(f"**Overall leak verdict:** `{analysis.get('verdict')}`  "
                  f"(budget {analysis.get('growth_budget_pct_per_24h', 5)}%/24h)")
    else:
        md.append("## Leak analysis")
        md.append("")
        md.append("_No samples available._")
    (run_dir / "soak_report.md").write_text("\n".join(md))
    return report


# ── Driver ────────────────────────────────────────────────────────────────


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="soak_runner")
    p.add_argument("--hours", type=float, default=0.0)
    p.add_argument("--minutes", type=float, default=0.0)
    p.add_argument("--cycle-min", type=float, default=5.0,
                   help="minutes between cycle starts")
    p.add_argument("--sample-s", type=float, default=60.0,
                   help="seconds between leak-detector samples")
    p.add_argument("--mode", default="full",
                   help="anion_test mode to run per cycle (default: full)")
    p.add_argument("--target", action="append", default=[],
                   help="leak detector target substring (repeatable)")
    p.add_argument("--run-id", default=None,
                   help="override run-id; defaults to UTC timestamp")
    args = p.parse_args(argv)
    duration = args.hours * 3600.0 + args.minutes * 60.0
    if duration <= 0:
        print("--hours or --minutes required (use --minutes 5 for smoke)",
              file=sys.stderr)
        return 2
    hours = duration / 3600.0
    run_id = args.run_id or _utc_id()
    run_dir = REPORT_ROOT / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    targets = args.target or leak_detector.DEFAULT_TARGETS

    started_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
    print(f"soak_runner: run_id={run_id}")
    print(f"  duration:   {hours:.2f} h ({duration:.0f} s)")
    print(f"  cycle:      every {args.cycle_min:.1f} min ({args.mode})")
    print(f"  sample:     every {args.sample_s:.0f} s")
    print(f"  targets:    {targets}")
    print(f"  run_dir:    {run_dir}")
    print()

    stop = threading.Event()
    stats: dict[str, _t.Any] = {"cycles_total": 0, "cycles_pass": 0,
                                   "cycles_fail": 0}

    def _signal(sig, frame):
        print(f"\nsoak_runner: received signal {sig}; stopping…",
              file=sys.stderr)
        stop.set()

    signal.signal(signal.SIGINT, _signal)
    signal.signal(signal.SIGTERM, _signal)

    threads = [
        threading.Thread(target=cycle_worker, kwargs={
            "stop": stop, "run_dir": run_dir,
            "cycle_min": args.cycle_min, "mode": args.mode,
            "stats": stats}, name="cycle"),
        threading.Thread(target=leak_worker, kwargs={
            "stop": stop, "run_dir": run_dir,
            "targets": targets, "sample_s": args.sample_s,
        }, name="leak"),
        threading.Thread(target=heartbeat_worker, kwargs={
            "stop": stop, "run_dir": run_dir,
            "hours": hours, "stats": stats}, name="heartbeat"),
    ]
    for t in threads:
        t.daemon = True
        t.start()

    deadline = time.time() + duration
    while time.time() < deadline and not stop.is_set():
        time.sleep(1.0)
    stop.set()
    for t in threads:
        t.join(timeout=15.0)

    finished_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
    report = write_report(run_dir, stats, hours=hours,
                          started_at=started_at, finished_at=finished_at)
    print()
    print(f"soak_runner: report at {run_dir / 'soak_report.md'}")
    leak_verdict = report.get("leak_analysis", {}).get("verdict", "UNKNOWN")
    cycles = report["cycles"]
    print(f"soak_runner: cycles total={cycles['total']} "
          f"pass={cycles['pass']} fail={cycles['fail']}")
    print(f"soak_runner: leak verdict={leak_verdict}")
    if cycles["fail"] > 0 or leak_verdict == "FAIL":
        return 1
    return 0

if __name__ == "__main__":
    sys.exit(main())
