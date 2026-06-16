#!/usr/bin/env python3
"""
system/testing/soak/leak_detector.py — long-run leak surveillance.

Samples per-process RSS, file descriptors, and DB sizes at a fixed
cadence and writes one CSV row per sample. After the run, a linear fit
over the second half of the samples produces an MB/hour growth rate
and a verdict per metric.

Used by `soak_runner.py` and standalone for ad-hoc memory probes:

    python3 -m system.testing.soak.leak_detector \\
        --target aniond --target anion-bridge \\
        --duration-hours 24 --interval-s 60 \\
        --out test_reports/soak/<run_id>/leak.csv

Linux-only (uses /proc).
"""

from __future__ import annotations

import argparse
import csv
import dataclasses
import json
import os
import pathlib
import re
import statistics
import sys
import time
import typing as _t

ROOT = pathlib.Path(__file__).resolve().parents[3]
DEFAULT_TARGETS = ["aniond", "anion_http_bridge", "anion-bridge",
                   "anion_agentd", "ollama"]
DEFAULT_DBS = [
    pathlib.Path.home() / ".anion" / "anion.db",
    pathlib.Path.home() / ".anion" / "audit.db",
    pathlib.Path.home() / ".anion" / "aifs.db",
    pathlib.Path.home() / ".anion" / "memory_items.db",
    pathlib.Path.home() / ".anion" / "context" / "events.db",
    pathlib.Path.home() / ".anion" / "anion_ct.db",
    pathlib.Path.home() / ".anion" / "aria.db",
    pathlib.Path.home() / ".anion" / "cross_device_timeline.db",
]


# ── /proc helpers ────────────────────────────────────────────────────────-


def _read_status(pid: int) -> dict[str, str]:
    try:
        text = pathlib.Path(f"/proc/{pid}/status").read_text(errors="ignore")
    except OSError:
        return {}
    out: dict[str, str] = {}
    for line in text.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            out[k.strip()] = v.strip()
    return out


def _read_cmdline(pid: int) -> str:
    try:
        raw = pathlib.Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return ""
    return raw.replace(b"\x00", b" ").decode(errors="ignore").strip()


def _fd_count(pid: int) -> int:
    try:
        return len(os.listdir(f"/proc/{pid}/fd"))
    except OSError:
        return 0

def _read_cwd(pid: int) -> str:
    try:
        return os.readlink(f"/proc/{pid}/cwd")
    except OSError:
        return ""

def _top_fd_targets(pid: int) -> str:
    try:
        targets = []
        fd_dir = f"/proc/{pid}/fd"
        for fd in os.listdir(fd_dir):
            try:
                targets.append(os.readlink(os.path.join(fd_dir, fd)))
            except OSError:
                pass
        from collections import Counter
        counts = Counter(targets)
        return ";".join(f"{k}({v})" for k, v in counts.most_common(3))
    except OSError:
        return ""

def _thread_count(pid: int) -> int:
    try:
        return len(os.listdir(f"/proc/{pid}/task"))
    except OSError:
        return 0


def _rss_kb(status: dict[str, str]) -> int:
    raw = status.get("VmRSS", "0 kB").split()[0]
    try:
        return int(raw)
    except ValueError:
        return 0


def _matches_target(cmdline: str, name: str, targets: list[str]) -> bool:
    """Match by basename of argv[0] OR by whole-word match in argv[1+].

    Avoids substring bleeding into unrelated processes (e.g. `aniond`
    matching `android` paths or `code` matching unrelated binaries).
    """
    cmd_l = cmdline.lower()
    name_l = name.lower()
    parts = cmdline.split()
    argv0 = parts[0] if parts else ""
    base = os.path.basename(argv0).lower()
    rest = " ".join(parts[1:]).lower()
    for t in targets:
        tl = t.lower()
        # Exact match on argv[0] basename.
        if base == tl:
            return True
        # Exact match on /proc/<pid>/status Name (16-char limited).
        if name_l == tl[:15]:
            return True
        # Whole-word match in argv[1+] for python entrypoints
        # (e.g. `python3 /…/aniond.py …`).
        if re.search(rf"(?:^|[/\s]){re.escape(tl)}(?:\.py)?(?:$|[\s])",
                     rest):
            return True
        # `python3 -m <module>` with our module name (allow a dotted
        # package prefix, e.g. `-m system.anion_http_bridge`).
        if re.search(rf"-m\s+(?:[\w.]+\.)?{re.escape(tl)}\b", cmd_l):
            return True
    return False


def _resolve_pids(targets: list[str]) -> list[dict[str, _t.Any]]:
    out: list[dict[str, _t.Any]] = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        pid = int(entry)
        cmdline = _read_cmdline(pid)
        if not cmdline:
            continue
        st = _read_status(pid)
        name = st.get("Name", "")
        if _matches_target(cmdline, name, targets):
            out.append({"pid": pid, "name": name, "cmdline": cmdline[:160]})
    return out


# ── Sampling ──────────────────────────────────────────────────────────────


@dataclasses.dataclass
class Sample:
    ts: float                         # unix seconds
    process: str                      # display name (target match)
    pid: int
    rss_kb: int
    fds: int
    cpu_pct: float                    # delta-based, computed by caller
    cmdline: str = ""
    cwd: str = ""
    top_fd_targets: str = ""
    thread_count: int = 0


def _proc_cpu_jiffies(pid: int) -> int:
    """utime+stime in jiffies; -1 if unreadable."""
    try:
        text = pathlib.Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return -1
    # The 14th and 15th fields after comm are utime, stime.
    # comm can contain spaces and parens, so split the right side.
    rh = text.rsplit(")", 1)[-1].strip().split()
    if len(rh) < 14:
        return -1
    try:
        return int(rh[11]) + int(rh[12])
    except ValueError:
        return -1


def sample_processes(targets: list[str],
                     prev_jiffies: dict[int, int],
                     prev_ts: float) -> tuple[
                         list[Sample], dict[int, int]]:
    """Return one Sample per matching process plus updated jiffy map."""
    now = time.time()
    out: list[Sample] = []
    new_j: dict[int, int] = {}
    procs = _resolve_pids(targets)
    elapsed = max(now - prev_ts, 1e-3)
    for p in procs:
        pid = p["pid"]
        st = _read_status(pid)
        rss = _rss_kb(st)
        fds = _fd_count(pid)
        j_now = _proc_cpu_jiffies(pid)
        new_j[pid] = j_now
        cpu_pct = 0.0
        if j_now > 0 and pid in prev_jiffies and prev_jiffies[pid] > 0:
            jhz = os.sysconf("SC_CLK_TCK") or 100
            d = max(0, j_now - prev_jiffies[pid])
            cpu_pct = (d / jhz) / elapsed * 100.0
        cwd = _read_cwd(pid)
        top_fds = _top_fd_targets(pid)
        threads = _thread_count(pid)
        # Display name: cmdline basename or status name.
        disp = p["name"] or pathlib.Path(p["cmdline"].split()[0]).name
        out.append(Sample(ts=now, process=disp, pid=pid,
                          rss_kb=rss, fds=fds, cpu_pct=cpu_pct,
                          cmdline=p["cmdline"], cwd=cwd,
                          top_fd_targets=top_fds, thread_count=threads))
    return out, new_j


def db_sizes(paths: list[pathlib.Path]) -> dict[str, int]:
    out: dict[str, int] = {}
    for p in paths:
        try:
            if p.is_file():
                out[str(p)] = p.stat().st_size
        except OSError:
            continue
    return out


# ── Analysis ──────────────────────────────────────────────────────────────


def linear_fit(xs: list[float], ys: list[float]) -> tuple[float, float]:
    """Return (slope, intercept) — least-squares linear regression."""
    n = len(xs)
    if n < 2:
        return 0.0, ys[0] if ys else 0.0
    mx = statistics.mean(xs)
    my = statistics.mean(ys)
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    den = sum((x - mx) ** 2 for x in xs)
    if den == 0:
        return 0.0, my
    slope = num / den
    return slope, my - slope * mx


def analyse(csv_path: pathlib.Path,
            *, growth_budget_pct_per_24h: float = 5.0,
            min_window_hours: float = 4.0) -> dict[str, _t.Any]:
    """Read leak.csv, compute per-PID RSS growth (linear fit on the
    last 75 % of samples) and return a summary dict.

    Verdicts are only issued when the analysis window covers at least
    `min_window_hours` of wall time — short windows extrapolate noise
    into spurious growth percentages, so we report INDETERMINATE rather
    than fail the soak gate prematurely.
    """
    if not csv_path.is_file():
        return {"error": f"no csv at {csv_path}"}
    rows = list(csv.DictReader(open(csv_path)))
    by_proc: dict[str, list[dict[str, _t.Any]]] = {}
    # Group by (process, pid) so two `python3` daemons don't get
    # merged into one nonsense series. Bucket key includes pid.
    for r in rows:
        if r.get("kind") != "proc":
            continue
        pid = (r.get("pid") or "").strip()
        proc = (r.get("process") or "").strip()
        if not pid or not proc:
            continue
        key = f"{proc}#{pid}"
        by_proc.setdefault(key, []).append(r)
    out: dict[str, _t.Any] = {"processes": [], "verdict": "PASS"}
    # Establish a per-run sample baseline: the longest-living PID
    # observed defines "long-running"; anything with fewer than 50% of
    # its samples is treated as ephemeral and excluded from the verdict.
    max_samples = max((len(s) for s in by_proc.values()), default=0)
    longevity_floor = max(10, int(max_samples * 0.5))
    for proc, samples in by_proc.items():
        samples.sort(key=lambda r: float(r["ts"]))
        n = len(samples)
        if n < longevity_floor:
            # Ephemeral PID — not a long-running daemon, skip.
            continue
        cut = max(2, int(n * 0.25))
        fit_rows = samples[cut:]
        ts = [float(r["ts"]) for r in fit_rows]
        rss = [int(r["rss_kb"]) for r in fit_rows]
        fds = [int(r["fds"]) for r in fit_rows]
        if len(ts) < 2 or rss[0] == 0:
            continue
        window_hours = (ts[-1] - ts[0]) / 3600.0
        slope_kb_per_s, _ = linear_fit(ts, [float(v) for v in rss])
        kb_per_h = slope_kb_per_s * 3600.0
        kb_per_24h = kb_per_h * 24.0
        baseline = max(rss[0], 1)
        pct_24h = (kb_per_24h / baseline) * 100.0
        slope_fd, _ = linear_fit(ts, [float(v) for v in fds])
        fd_per_h = slope_fd * 3600.0
        if window_hours < min_window_hours:
            verdict = "INDETERMINATE"
        else:
            # Require BOTH a meaningful absolute MB/24h growth AND
            # a percentage above budget. Sub-50 MB/24h is noise even
            # at high percentages on small baselines.
            abs_mb_per_24h = abs(kb_per_24h) / 1024.0
            pct_abs = abs(pct_24h)
            min_abs_mb_per_24h = 50.0
            if pct_24h > growth_budget_pct_per_24h \
                    and abs_mb_per_24h >= min_abs_mb_per_24h:
                verdict = "FAIL"
                out["verdict"] = "FAIL"
            elif pct_24h > growth_budget_pct_per_24h * 0.6 \
                    and abs_mb_per_24h >= min_abs_mb_per_24h:
                verdict = "WARN"
                if out["verdict"] == "PASS":
                    out["verdict"] = "WARN"
            else:
                verdict = "PASS"
        out["processes"].append({
            "process": proc,
            "samples_used": len(fit_rows),
            "window_hours": round(window_hours, 3),
            "first_rss_kb": rss[0],
            "last_rss_kb": rss[-1],
            "delta_rss_kb": rss[-1] - rss[0],
            "rss_growth_kb_per_24h": round(kb_per_24h, 1),
            "rss_growth_pct_per_24h": round(pct_24h, 2),
            "fd_growth_per_hour": round(fd_per_h, 3),
            "first_fds": fds[0],
            "last_fds": fds[-1],
            "verdict": verdict,
        })
    out["growth_budget_pct_per_24h"] = growth_budget_pct_per_24h
    out["min_window_hours"] = min_window_hours
    # If every process verdict is INDETERMINATE, the overall verdict
    # is also INDETERMINATE (not PASS).
    statuses = {p["verdict"] for p in out["processes"]}
    if statuses and statuses <= {"INDETERMINATE"}:
        out["verdict"] = "INDETERMINATE"
    return out


# ── Driver ────────────────────────────────────────────────────────────────


def run(out_csv: pathlib.Path, *, targets: list[str],
        dbs: list[pathlib.Path],
        duration_hours: float, interval_s: float) -> int:
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    end_at = time.time() + duration_hours * 3600.0
    prev_j: dict[int, int] = {}
    prev_ts = time.time() - interval_s
    fieldnames = ["ts", "kind", "process", "pid", "rss_kb", "fds",
                  "cpu_pct", "db_path", "size_bytes",
                  "cmdline", "cwd", "top_fd_targets", "thread_count"]
    new_file = not out_csv.exists()
    f = open(out_csv, "a", newline="")
    w = csv.DictWriter(f, fieldnames=fieldnames)
    if new_file:
        w.writeheader()
        f.flush()
    sample_count = 0
    try:
        while time.time() < end_at:
            t0 = time.time()
            samples, new_j = sample_processes(targets, prev_j, prev_ts)
            prev_j = new_j
            prev_ts = t0
            for s in samples:
                w.writerow({"ts": f"{s.ts:.3f}", "kind": "proc",
                            "process": s.process, "pid": s.pid,
                            "rss_kb": s.rss_kb, "fds": s.fds,
                            "cpu_pct": f"{s.cpu_pct:.2f}",
                            "db_path": "", "size_bytes": "",
                            "cmdline": s.cmdline, "cwd": s.cwd,
                            "top_fd_targets": s.top_fd_targets,
                            "thread_count": s.thread_count})
            for path, sz in db_sizes(dbs).items():
                w.writerow({"ts": f"{t0:.3f}", "kind": "db",
                            "process": "", "pid": "",
                            "rss_kb": "", "fds": "", "cpu_pct": "",
                            "db_path": path, "size_bytes": sz,
                            "cmdline": "", "cwd": "",
                            "top_fd_targets": "", "thread_count": ""})
            f.flush()
            sample_count += 1
            slept = max(0.0, interval_s - (time.time() - t0))
            time.sleep(slept)
    except KeyboardInterrupt:
        print("leak detector: interrupted by user", file=sys.stderr)
    finally:
        f.close()
    return sample_count


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="leak_detector")
    p.add_argument("--target", action="append", default=[],
                   help="cmdline substring to match (repeatable). "
                        f"Defaults to {DEFAULT_TARGETS}")
    p.add_argument("--duration-hours", type=float, default=0.0)
    p.add_argument("--duration-seconds", type=float, default=0.0)
    p.add_argument("--interval-s", type=float, default=60.0)
    p.add_argument("--out", default="test_reports/soak/leak.csv")
    p.add_argument("--analyse", action="store_true",
                   help="don't run; just analyse the existing CSV")
    p.add_argument("--growth-budget-pct-per-24h", type=float, default=5.0)
    args = p.parse_args(argv)
    out_csv = pathlib.Path(args.out)
    targets = args.target or DEFAULT_TARGETS
    if args.analyse:
        report = analyse(out_csv,
                         growth_budget_pct_per_24h=args.growth_budget_pct_per_24h)
        print(json.dumps(report, indent=2))
        return 0 if report.get("verdict") == "PASS" else 1
    dur = args.duration_hours * 3600.0 + args.duration_seconds
    if dur <= 0:
        print("--duration-hours or --duration-seconds required", file=sys.stderr)
        return 2
    print(f"leak detector: out={out_csv} duration={dur:.0f}s "
          f"interval={args.interval_s:.0f}s targets={targets}")
    n = run(out_csv, targets=targets, dbs=DEFAULT_DBS,
            duration_hours=dur / 3600.0, interval_s=args.interval_s)
    print(f"leak detector: collected {n} samples")
    report = analyse(out_csv,
                     growth_budget_pct_per_24h=args.growth_budget_pct_per_24h)
    summary = out_csv.with_suffix(".analysis.json")
    summary.write_text(json.dumps(report, indent=2))
    print(f"leak detector: analysis at {summary}")
    return 0 if report.get("verdict") == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
