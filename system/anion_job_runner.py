#!/usr/bin/env python3
"""
anion_job_runner.py — Coordinate: long-running recurring job runner.

``aria_scheduler`` does one-shot timers/reminders. This is the missing piece
for schedule-based automations ("summarize my inbox every morning"): durable,
recurring jobs that fire on an interval, survive across runs (persisted to
JSON), and execute registered callables on a single background thread.

Design (minimal + honest):
  * Interval-based recurrence (every N seconds). Calendar/cron expressions are
    a later refinement; interval covers "every morning" via 86400s + an anchor.
  * Job *definitions* persist (id, func name, interval, next_run, enabled);
    the callables are registered in-process by name at boot, so we never
    pickle/exec arbitrary code from disk.
  * One scheduler thread ticks; each due job runs, then reschedules. A failing
    job is recorded and rescheduled, never crashes the loop.
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass

JobFunc = Callable[[], None]


@dataclass
class Job:
    id: str
    func: str
    interval_s: float
    next_run: float
    enabled: bool = True
    last_run: float = 0.0
    last_error: str = ""
    runs: int = 0


def _default_store() -> str:
    home = os.environ.get("ANION_HOME") or os.path.expanduser("~/.anion")
    return os.path.join(home, "jobs.json")


class JobRunner:
    def __init__(self, store_path: str | None = None, *, now: Callable[[], float] = time.time):
        self._lock = threading.RLock()
        self._store_path = store_path or _default_store()
        self._jobs: dict[str, Job] = {}
        self._funcs: dict[str, JobFunc] = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._now = now
        self._load()

    # ── Registration / definition ──────────────────────────────────

    def register(self, name: str, func: JobFunc) -> None:
        """Bind a callable to a name jobs can reference."""
        with self._lock:
            self._funcs[name] = func

    def schedule(self, job_id: str, func: str, interval_s: float,
                 *, enabled: bool = True, first_delay: float | None = None) -> Job:
        with self._lock:
            start = self._now() + (interval_s if first_delay is None else first_delay)
            job = Job(id=job_id, func=func, interval_s=max(1.0, float(interval_s)),
                      next_run=start, enabled=enabled)
            self._jobs[job_id] = job
            self._save()
            return job

    def remove(self, job_id: str) -> bool:
        with self._lock:
            existed = self._jobs.pop(job_id, None) is not None
            if existed:
                self._save()
            return existed

    def list_jobs(self) -> list[Job]:
        with self._lock:
            return list(self._jobs.values())

    # ── Execution ───────────────────────────────────────────────────

    def run_due(self, *, at: float | None = None) -> int:
        """Run every enabled job whose next_run has passed. Returns count run."""
        now = at if at is not None else self._now()
        with self._lock:
            due = [j for j in self._jobs.values() if j.enabled and j.next_run <= now]
        ran = 0
        for job in due:
            func = self._funcs.get(job.func)
            try:
                if func is None:
                    raise KeyError(f"no registered func '{job.func}'")
                func()
                job.last_error = ""
                ran += 1
            except Exception as exc:
                job.last_error = f"{type(exc).__name__}: {exc}"
            finally:
                with self._lock:
                    job.last_run = now
                    job.runs += 1
                    # Reschedule onto the next future slot (skip missed slots).
                    n = job.next_run + job.interval_s
                    while n <= now:
                        n += job.interval_s
                    job.next_run = n
                    self._save()
        return ran

    def _loop(self, tick: float) -> None:
        while not self._stop.is_set():
            try:
                self.run_due()
            except Exception:
                pass
            self._stop.wait(tick)

    def start(self, tick: float = 1.0) -> bool:
        if self._thread is not None and self._thread.is_alive():
            return False
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, args=(max(0.05, tick),),
                                        daemon=True, name="anion-job-runner")
        self._thread.start()
        return True

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None

    # ── Persistence ─────────────────────────────────────────────────

    def _save(self) -> None:
        try:
            os.makedirs(os.path.dirname(self._store_path), exist_ok=True)
            with open(self._store_path, "w", encoding="utf-8") as f:
                json.dump([asdict(j) for j in self._jobs.values()], f, indent=2)
        except OSError:
            pass

    def _load(self) -> None:
        try:
            with open(self._store_path, encoding="utf-8") as f:
                for d in json.load(f):
                    self._jobs[d["id"]] = Job(**d)
        except (OSError, json.JSONDecodeError, TypeError):
            pass


_global_runner: JobRunner | None = None
_global_lock = threading.Lock()


def get_job_runner() -> JobRunner:
    global _global_runner
    with _global_lock:
        if _global_runner is None:
            _global_runner = JobRunner()
        return _global_runner


def reset_job_runner() -> None:
    """For tests."""
    global _global_runner
    with _global_lock:
        if _global_runner is not None:
            _global_runner.stop()
        _global_runner = None
