#!/usr/bin/env python3
"""
Anion Phase 8 Hardening: Resource Monitor

Local telemetry integration for resource-aware decision-making:
  - CPU / memory / disk I/O sampling
  - Load level classification (nominal / elevated / critical)
  - Deterministic backpressure decisions for task deferral
  - Configurable thresholds via ~/.anion/policy.json

Uses psutil when available, /proc fallback otherwise.
Same graceful degradation pattern as anion_qos.py.

Design rules:
  - All decisions are deterministic (same metrics → same decision)
  - No external network calls
  - Fail-safe: always returns nominal if metrics unavailable
"""

import datetime as dt
import json
import os
import sys
import time
import threading
from typing import Dict, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from anion_ct import EventLogger

try:
    import psutil
    HAS_PSUTIL = True
except ImportError:
    psutil = None
    HAS_PSUTIL = False


def _iso_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ── Load Levels ──

LOAD_NOMINAL = "nominal"
LOAD_ELEVATED = "elevated"
LOAD_CRITICAL = "critical"

# ── Default Thresholds ──

DEFAULT_THRESHOLDS = {
    "cpu_elevated": 70.0,
    "cpu_critical": 90.0,
    "mem_elevated": 75.0,
    "mem_critical": 90.0,
}

# ── Task Priorities ──

PRIORITY_CRITICAL = 4
PRIORITY_HIGH = 3
PRIORITY_MEDIUM = 2
PRIORITY_LOW = 1


def load_resource_config() -> Dict:
    """Load resource monitor config from ~/.anion/policy.json, key 'resource_monitor'."""
    policy_path = os.path.expanduser("~/.anion/policy.json")
    config = DEFAULT_THRESHOLDS.copy()
    try:
        if os.path.exists(policy_path):
            with open(policy_path, "r") as f:
                cfg = json.load(f)
            if isinstance(cfg, dict) and "resource_monitor" in cfg:
                rm_cfg = cfg["resource_monitor"]
                if isinstance(rm_cfg, dict):
                    for k in DEFAULT_THRESHOLDS:
                        if k in rm_cfg:
                            config[k] = float(rm_cfg[k])
    except Exception:
        pass
    return config


class ResourceMonitor:
    """Resource intelligence engine for load-aware decision-making."""

    def __init__(self, logger: EventLogger):
        self.logger = logger
        self.config = load_resource_config()
        self._last_level: str = LOAD_NOMINAL
        self._last_sample: Dict = {}
        self._last_sample_ts: float = 0.0
        self._sample_ttl: float = 5.0  # Cache samples for 5 seconds
        self._lock = threading.Lock()

    # ── Sampling ──

    def sample(self) -> Dict:
        """Sample current system resource usage.

        Returns:
            {cpu_percent, memory_percent, memory_total_mb, memory_used_mb,
             load_level, ts}
        """
        now = time.time()
        # Return cached sample if fresh
        with self._lock:
            if now - self._last_sample_ts < self._sample_ttl and self._last_sample:
                return self._last_sample.copy()

        stats = {
            "cpu_percent": 0.0,
            "memory_percent": 0.0,
            "memory_total_mb": 0,
            "memory_used_mb": 0,
            "ts": _iso_now(),
        }

        if HAS_PSUTIL:
            try:
                stats["cpu_percent"] = psutil.cpu_percent(interval=None)
                mem = psutil.virtual_memory()
                stats["memory_percent"] = mem.percent
                stats["memory_total_mb"] = mem.total // (1024 * 1024)
                stats["memory_used_mb"] = mem.used // (1024 * 1024)
            except Exception:
                self._read_proc_stats(stats)
        else:
            self._read_proc_stats(stats)

        stats["load_level"] = self._classify_level(
            stats["cpu_percent"], stats["memory_percent"]
        )

        with self._lock:
            self._last_sample = stats
            self._last_sample_ts = now

        return stats

    def _read_proc_stats(self, stats: Dict):
        """Fallback: read from /proc."""
        try:
            with open("/proc/loadavg", "r") as f:
                load1 = float(f.read().split()[0])
                cpu_count = os.cpu_count() or 1
                stats["cpu_percent"] = round(min(100.0, (load1 / cpu_count) * 100.0), 1)
        except Exception:
            pass

        try:
            with open("/proc/meminfo", "r") as f:
                lines = f.readlines()
                for line in lines:
                    if line.startswith("MemTotal:"):
                        stats["memory_total_mb"] = int(line.split()[1]) // 1024
                    elif line.startswith("MemAvailable:"):
                        avail = int(line.split()[1]) // 1024
                        stats["memory_used_mb"] = stats["memory_total_mb"] - avail
                if stats["memory_total_mb"] > 0:
                    stats["memory_percent"] = round(
                        (stats["memory_used_mb"] / stats["memory_total_mb"]) * 100.0, 1
                    )
        except Exception:
            pass

    # ── Load Classification ──

    def _classify_level(self, cpu_pct: float, mem_pct: float) -> str:
        """Classify system load level based on thresholds.

        Deterministic: same inputs → same output.
        """
        cpu_crit = self.config.get("cpu_critical", 90.0)
        mem_crit = self.config.get("mem_critical", 90.0)
        cpu_elev = self.config.get("cpu_elevated", 70.0)
        mem_elev = self.config.get("mem_elevated", 75.0)

        if cpu_pct >= cpu_crit or mem_pct >= mem_crit:
            return LOAD_CRITICAL
        elif cpu_pct >= cpu_elev or mem_pct >= mem_elev:
            return LOAD_ELEVATED
        else:
            return LOAD_NOMINAL

    def get_load_level(self) -> str:
        """Get current load level classification.

        Returns: 'nominal', 'elevated', or 'critical'
        """
        stats = self.sample()
        level = stats.get("load_level", LOAD_NOMINAL)

        # Emit event on level change
        if level != self._last_level:
            self.logger.log_event("system", "resource.level_changed", {
                "previous_level": self._last_level,
                "new_level": level,
                "cpu_percent": stats["cpu_percent"],
                "memory_percent": stats["memory_percent"],
            })
            self._last_level = level

        return level

    # ── Backpressure Decisions ──

    def should_defer(self, task_priority: int) -> bool:
        """Determine if a task should be deferred based on current load.

        Deterministic decision matrix:
          - critical load: defer everything except PRIORITY_CRITICAL (4)
          - elevated load: defer PRIORITY_LOW (1) only
          - nominal load: never defer

        Args:
            task_priority: 1 (low) to 4 (critical)

        Returns:
            True if the task should be deferred
        """
        level = self.get_load_level()

        if level == LOAD_CRITICAL:
            should = task_priority < PRIORITY_CRITICAL
        elif level == LOAD_ELEVATED:
            should = task_priority <= PRIORITY_LOW
        else:
            should = False

        if should:
            self.logger.log_event("system", "resource.backpressure_applied", {
                "task_priority": task_priority,
                "load_level": level,
                "action": "deferred",
            })

        return should

    def get_backpressure_config(self) -> Dict:
        """Return current throttle factors for queues based on load level.

        Returns:
            {level, suggestion_interval_factor, llm_allowed, queue_max_factor}
        """
        level = self.get_load_level()

        if level == LOAD_CRITICAL:
            return {
                "level": level,
                "suggestion_interval_factor": 4.0,  # 4x slower suggestion generation
                "llm_allowed": False,  # No LLM calls
                "queue_max_factor": 0.5,  # Halve queue capacity
            }
        elif level == LOAD_ELEVATED:
            return {
                "level": level,
                "suggestion_interval_factor": 2.0,
                "llm_allowed": True,  # LLM allowed but throttled
                "queue_max_factor": 0.75,
            }
        else:
            return {
                "level": level,
                "suggestion_interval_factor": 1.0,
                "llm_allowed": True,
                "queue_max_factor": 1.0,
            }

    # ── Status ──

    def get_status(self) -> Dict:
        """Return full resource monitor status."""
        stats = self.sample()
        return {
            "current_stats": stats,
            "load_level": stats.get("load_level", LOAD_NOMINAL),
            "thresholds": self.config,
            "backpressure": self.get_backpressure_config(),
            "has_psutil": HAS_PSUTIL,
        }
