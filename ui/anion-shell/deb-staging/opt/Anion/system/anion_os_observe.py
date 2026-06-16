#!/usr/bin/env python3
"""
anion_os_observe.py — Tier "for Linux": OS-level observability.

The metrics work so far measured Anion's *own* behaviour. To be a control
plane *for Linux* you also have to see the host. This samples cheap, local OS
signals and publishes them as gauges into the same metrics registry that backs
``GET /metrics``:

  * systemd failed-unit count          (systemctl --failed)
  * 1-minute load average              (os.getloadavg — stdlib)
  * process count                      (/proc — stdlib)
  * memory used %                      (/proc/meminfo — stdlib)
  * pending package updates            (apt/dnf/pacman, best-effort)

Pure-stdlib, no psutil. External commands go through an injectable runner so
the parsers are unit-testable without a real host. Everything is best-effort:
a missing tool yields ``None``/``-1`` rather than an error.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
from collections.abc import Callable

# A runner takes argv and returns stdout (empty string on any failure).
Runner = Callable[[list[str]], str]


def _default_runner(args: list[str]) -> str:
    try:
        proc = subprocess.run(args, capture_output=True, text=True, timeout=10)
        return proc.stdout
    except (OSError, subprocess.SubprocessError):
        return ""


# ── Pure parsers (host-free, unit-testable) ─────────────────────────


def parse_failed_units(text: str) -> list[str]:
    """Parse ``systemctl --failed --no-legend --plain`` output -> unit names."""
    units: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("●"):
            line = line.lstrip("●").strip()
        if not line:
            continue
        first = line.split()[0]
        if first.endswith((".service", ".socket", ".timer", ".mount", ".target")):
            units.append(first)
    return units


def parse_meminfo(text: str) -> dict[str, int]:
    """Parse ``/proc/meminfo`` into a {key: kB} dict."""
    out: dict[str, int] = {}
    for line in text.splitlines():
        parts = line.split(":")
        if len(parts) == 2:
            val = parts[1].strip().split()
            if val and val[0].isdigit():
                out[parts[0].strip()] = int(val[0])
    return out


def mem_used_percent(meminfo: dict[str, int]) -> float | None:
    total = meminfo.get("MemTotal")
    avail = meminfo.get("MemAvailable")
    if not total or avail is None:
        return None
    return round((total - avail) / total * 100.0, 1)


def parse_apt_pending(text: str) -> int:
    """Count upgradable packages from ``apt-get -s upgrade`` (Inst lines)."""
    return sum(1 for line in text.splitlines() if line.startswith("Inst "))


class OSObserver:
    """Samples local OS signals and publishes them as metrics gauges."""

    def __init__(self, runner: Runner | None = None, registry=None,
                 proc_path: str = "/proc"):
        self._run = runner or _default_runner
        self._registry = registry
        self._proc = proc_path

    def _reg(self):
        if self._registry is not None:
            return self._registry
        try:
            from anion_metrics import get_registry
            return get_registry()
        except Exception:
            return None

    # ── Individual signals ──────────────────────────────────────────

    def failed_units(self) -> list[str]:
        return parse_failed_units(
            self._run(["systemctl", "--failed", "--no-legend", "--plain"]))

    def load_average(self) -> float | None:
        try:
            return round(os.getloadavg()[0], 2)
        except (OSError, AttributeError):
            return None

    def process_count(self) -> int | None:
        try:
            return sum(1 for e in os.listdir(self._proc) if e.isdigit())
        except OSError:
            return None

    def memory_used_percent(self) -> float | None:
        try:
            with open(os.path.join(self._proc, "meminfo"), encoding="utf-8") as f:
                return mem_used_percent(parse_meminfo(f.read()))
        except OSError:
            return None

    def pending_updates(self) -> int:
        """Best-effort pending package count. -1 when undeterminable."""
        if shutil.which("apt-get"):
            return parse_apt_pending(self._run(["apt-get", "-s", "upgrade"]))
        if shutil.which("dnf"):
            # dnf check-update exits 100 when updates exist; count pkg lines.
            text = self._run(["dnf", "-q", "check-update"])
            return sum(1 for ln in text.splitlines() if ln and ln[0].isalnum() and "." in ln.split()[0])
        if shutil.which("pacman"):
            text = self._run(["pacman", "-Qu"])
            return sum(1 for ln in text.splitlines() if ln.strip())
        return -1

    # ── Snapshot + publish ──────────────────────────────────────────

    def snapshot(self) -> dict:
        failed = self.failed_units()
        return {
            "systemd_failed_units": failed,
            "systemd_failed_count": len(failed),
            "load1": self.load_average(),
            "processes": self.process_count(),
            "mem_used_percent": self.memory_used_percent(),
            "pending_updates": self.pending_updates(),
        }

    def sample(self) -> dict:
        """Take a snapshot AND publish gauges to the metrics registry."""
        snap = self.snapshot()
        reg = self._reg()
        if reg is not None:
            reg.set_gauge("anion_os_systemd_failed_units", snap["systemd_failed_count"])
            if snap["load1"] is not None:
                reg.set_gauge("anion_os_load1", snap["load1"])
            if snap["processes"] is not None:
                reg.set_gauge("anion_os_processes", snap["processes"])
            if snap["mem_used_percent"] is not None:
                reg.set_gauge("anion_os_mem_used_percent", snap["mem_used_percent"])
            if snap["pending_updates"] >= 0:
                reg.set_gauge("anion_os_pending_updates", snap["pending_updates"])
        return snap


# ── Continuous sampling ─────────────────────────────────────────────


class PeriodicSampler:
    """Background thread that calls ``OSObserver.sample()`` on an interval.

    Turns on-demand OS observability into continuous: the daemon starts one of
    these so ``/metrics`` gauges stay fresh without anyone polling ``/api/os``.
    Daemon thread, fail-safe (a bad sample never kills the loop).
    """

    def __init__(self, observer: OSObserver | None = None, interval: float = 30.0):
        self.observer = observer or OSObserver()
        self.interval = max(1.0, float(interval))
        self.samples = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.observer.sample()
                self.samples += 1
            except Exception:
                pass
            self._stop.wait(self.interval)

    def start(self) -> bool:
        if self._thread is not None and self._thread.is_alive():
            return False
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True,
                                        name="anion-os-sampler")
        self._thread.start()
        return True

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None


_global_sampler: PeriodicSampler | None = None


def start_os_sampler(interval: float = 30.0) -> PeriodicSampler:
    """Start (once) the global OS sampler. Safe to call from the daemon boot."""
    global _global_sampler
    if _global_sampler is None:
        _global_sampler = PeriodicSampler(interval=interval)
        _global_sampler.start()
    return _global_sampler
