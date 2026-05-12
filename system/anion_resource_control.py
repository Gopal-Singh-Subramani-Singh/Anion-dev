#!/usr/bin/env python3
"""
Anion Phase K — Subsystem C: Intelligent Resource Allocation

Extends the existing Phase 8 ResourceMonitor with:
  - Process-level analysis via psutil
  - Safe resource policy engine (nice/ionice/cgroup)
  - Plan-based flow for all resource actions
  - Reversible policies with timeout/expiry
  - Protected process list (never throttle critical services)

All actions go through: plan → approval → execution → event log.
"""

import datetime as dt
import json
import os
import subprocess
import sys
import threading
import time
import uuid
from typing import Any, Dict, List, Optional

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


# ── Protected Processes — NEVER touch ──

PROTECTED_PROCESS_NAMES = {
    "systemd", "init", "dbus-daemon", "dbus-broker",
    "Xorg", "Xwayland", "xdg-desktop-portal", "gnome-shell", "kwin",
    "sway", "wayfire", "weston", "mutter", "gdm", "sddm", "lightdm",
    "pipewire", "pulseaudio", "wireplumber",
    "aniond", "anion_agentd", "anion_coordinator",
    "sshd", "gpg-agent", "ssh-agent", "gnome-keyring-daemon",
    "dconf-service", "gvfsd", "polkitd",
    "NetworkManager", "wpa_supplicant", "dhclient",
    "udevd", "systemd-journald", "systemd-logind",
}

PROTECTED_PROCESS_PREFIXES = [
    "systemd-", "dbus-", "xdg-", "polkit",
]

# Build process category — safe to throttle
BUILD_PROCESS_NAMES = {
    "gcc", "g++", "clang", "clang++", "rustc", "cargo", "make", "cmake",
    "ninja", "javac", "gradle", "mvn", "go", "node", "npm", "npx",
    "webpack", "vite", "esbuild", "tsc", "python", "pip",
}

# Background app names — candidates for throttling
BACKGROUND_APP_NAMES = {
    "firefox", "chrome", "chromium", "brave", "vivaldi", "opera",
    "discord", "slack", "teams", "telegram-desktop", "signal-desktop",
    "spotify", "vlc", "mpv",
    "thunderbird", "evolution", "geary",
}


def _is_protected(proc_name: str) -> bool:
    """Check if a process is protected from throttling."""
    if proc_name in PROTECTED_PROCESS_NAMES:
        return True
    for prefix in PROTECTED_PROCESS_PREFIXES:
        if proc_name.startswith(prefix):
            return True
    return False


# ── Resource Monitor (Extended) ──

class ResourceMonitor:
    """Extended resource monitor with process-level analysis."""

    def __init__(self, logger: EventLogger):
        self.logger = logger
        self._lock = threading.Lock()
        self._last_sample: Dict = {}
        self._last_sample_ts: float = 0.0
        self._sample_ttl: float = 3.0

    def snapshot(self) -> Dict[str, Any]:
        """Full system resource snapshot."""
        now = time.time()
        with self._lock:
            if now - self._last_sample_ts < self._sample_ttl and self._last_sample:
                return self._last_sample.copy()

        stats = {
            "cpu_percent": 0.0,
            "memory_percent": 0.0,
            "memory_total_mb": 0,
            "memory_used_mb": 0,
            "swap_percent": 0.0,
            "load_avg": [0.0, 0.0, 0.0],
            "ts": _iso_now(),
        }

        if HAS_PSUTIL:
            try:
                stats["cpu_percent"] = psutil.cpu_percent(interval=None)
                mem = psutil.virtual_memory()
                stats["memory_percent"] = mem.percent
                stats["memory_total_mb"] = mem.total // (1024 * 1024)
                stats["memory_used_mb"] = mem.used // (1024 * 1024)
                swap = psutil.swap_memory()
                stats["swap_percent"] = swap.percent
                stats["load_avg"] = list(os.getloadavg())
            except Exception:
                self._read_proc_fallback(stats)
        else:
            self._read_proc_fallback(stats)

        with self._lock:
            self._last_sample = stats
            self._last_sample_ts = now

        return stats

    def top_processes(self, limit: int = 5) -> List[Dict[str, Any]]:
        """Get top processes by CPU usage."""
        if not HAS_PSUTIL:
            return []

        procs = []
        try:
            for proc in psutil.process_iter(["pid", "name", "cpu_percent", "memory_percent"]):
                try:
                    info = proc.info
                    procs.append({
                        "pid": info["pid"],
                        "name": info["name"] or "",
                        "cpu_percent": round(info.get("cpu_percent", 0) or 0, 1),
                        "memory_percent": round(info.get("memory_percent", 0) or 0, 1),
                        "protected": _is_protected(info["name"] or ""),
                    })
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
        except Exception:
            pass

        # Sort by CPU descending
        procs.sort(key=lambda p: p["cpu_percent"], reverse=True)
        return procs[:limit]

    def detect_pressure(self) -> Optional[Dict[str, Any]]:
        """Detect resource pressure states.

        Returns pressure info or None if system is nominal.
        """
        stats = self.snapshot()
        cpu = stats.get("cpu_percent", 0)
        mem = stats.get("memory_percent", 0)
        swap = stats.get("swap_percent", 0)

        pressures = []

        if cpu >= 90:
            pressures.append({
                "type": "cpu_critical",
                "value": cpu,
                "message": f"CPU usage is critical at {cpu:.0f}%",
            })
        elif cpu >= 70:
            pressures.append({
                "type": "cpu_elevated",
                "value": cpu,
                "message": f"CPU usage is elevated at {cpu:.0f}%",
            })

        if mem >= 90:
            pressures.append({
                "type": "memory_critical",
                "value": mem,
                "message": f"Memory usage is critical at {mem:.0f}%",
            })
        elif mem >= 80:
            pressures.append({
                "type": "memory_elevated",
                "value": mem,
                "message": f"Memory usage is elevated at {mem:.0f}%",
            })

        if swap >= 50:
            pressures.append({
                "type": "swap_pressure",
                "value": swap,
                "message": f"Swap usage at {swap:.0f}% — system may be memory-constrained",
            })

        if not pressures:
            return None

        # Get top processes for context
        top = self.top_processes(5)

        return {
            "pressures": pressures,
            "top_processes": top,
            "stats": stats,
            "severity": "critical" if any(p["type"].endswith("critical") for p in pressures) else "elevated",
        }

    def _read_proc_fallback(self, stats: Dict):
        """Fallback to /proc for resource data."""
        try:
            stats["load_avg"] = list(os.getloadavg())
            cpu_count = os.cpu_count() or 1
            stats["cpu_percent"] = round(min(100.0, (stats["load_avg"][0] / cpu_count) * 100.0), 1)
        except Exception:
            pass

        try:
            with open("/proc/meminfo", "r") as f:
                for line in f:
                    if line.startswith("MemTotal:"):
                        stats["memory_total_mb"] = int(line.split()[1]) // 1024
                    elif line.startswith("MemAvailable:"):
                        avail = int(line.split()[1]) // 1024
                        stats["memory_used_mb"] = stats["memory_total_mb"] - avail
                    elif line.startswith("SwapTotal:"):
                        swap_total = int(line.split()[1])
                    elif line.startswith("SwapFree:"):
                        swap_free = int(line.split()[1])
            if stats["memory_total_mb"] > 0:
                stats["memory_percent"] = round(
                    (stats["memory_used_mb"] / stats["memory_total_mb"]) * 100.0, 1
                )
        except Exception:
            pass


# ── Resource Policy Engine ──

class ResourcePolicyEngine:
    """Generates safe resource management policies.

    Policies are suggestions/plans that require user approval.
    """

    def __init__(self, logger: EventLogger, monitor: ResourceMonitor):
        self.logger = logger
        self.monitor = monitor

    def suggest_policy(self, context: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Suggest a resource management policy based on current conditions.

        Returns a policy suggestion or None if no action needed.
        """
        pressure = self.monitor.detect_pressure()
        if not pressure:
            return None

        top = pressure.get("top_processes", [])
        severity = pressure.get("severity", "")

        # Identify background apps consuming resources
        background_hogs = [
            p for p in top
            if not p["protected"] and p["name"] in BACKGROUND_APP_NAMES
            and p["cpu_percent"] > 10
        ]

        # Detect build processes
        build_procs = [
            p for p in top
            if p["name"] in BUILD_PROCESS_NAMES and p["cpu_percent"] > 20
        ]

        active_app = context.get("active_app", "") or context.get("active_window", "")

        if build_procs and background_hogs:
            return {
                "policy_type": "build_priority",
                "title": "Prioritize current build",
                "description": (
                    f"Your build ({build_procs[0]['name']}) is competing with "
                    f"background apps. Want me to reduce background CPU until it finishes?"
                ),
                "actions": [
                    {"kind": "renice", "process": p["name"], "pid": p["pid"], "value": 15}
                    for p in background_hogs[:3]
                ],
                "duration": "until build ends or 30 minutes",
                "reversible": True,
                "severity": severity,
                "top_processes": top[:5],
            }

        if background_hogs and severity == "critical":
            return {
                "policy_type": "focus_compute",
                "title": "Focus compute on current work",
                "description": (
                    f"System is under heavy load. "
                    f"Background apps are consuming significant resources."
                ),
                "actions": [
                    {"kind": "renice", "process": p["name"], "pid": p["pid"], "value": 10}
                    for p in background_hogs[:3]
                ],
                "duration": "30 minutes",
                "reversible": True,
                "severity": severity,
                "top_processes": top[:5],
            }

        if severity == "critical":
            return {
                "policy_type": "pressure_alert",
                "title": "System under pressure",
                "description": (
                    f"System resources are critically constrained. "
                    f"Top consumer: {top[0]['name']} at {top[0]['cpu_percent']}% CPU."
                ),
                "actions": [],  # No automatic action for unknown processes
                "duration": "advisory",
                "reversible": True,
                "severity": severity,
                "top_processes": top[:5],
            }

        return None

    def build_resource_plan(self, policy: Dict[str, Any]) -> Dict[str, Any]:
        """Build a structured plan from a policy suggestion."""
        steps = []

        for action in policy.get("actions", []):
            kind = action.get("kind", "")
            proc = action.get("process", "")
            pid = action.get("pid", 0)

            if kind == "renice" and not _is_protected(proc):
                value = action.get("value", 10)
                steps.append({
                    "tool": "resource.renice",
                    "args": {"pid": pid, "process": proc, "value": value},
                    "description": f"Lower priority of {proc} (PID {pid}) to nice={value}",
                    "risk": "SAFE",
                })
            elif kind == "ionice" and not _is_protected(proc):
                steps.append({
                    "tool": "resource.ionice",
                    "args": {"pid": pid, "process": proc, "class": "idle"},
                    "description": f"Set IO priority of {proc} to idle",
                    "risk": "SAFE",
                })
            elif kind == "cgroup_cpu_limit" and not _is_protected(proc):
                quota = action.get("quota", "50%")
                steps.append({
                    "tool": "resource.cgroup_limit",
                    "args": {"pid": pid, "process": proc, "cpu_quota": quota},
                    "description": f"Limit {proc} CPU to {quota}",
                    "risk": "MODERATE",
                })

        plan = {
            "intent": policy.get("title", "Resource management"),
            "intent_class": "resource_control",
            "steps": steps,
            "summary": policy.get("description", ""),
            "duration": policy.get("duration", "30 minutes"),
            "reversible": True,
        }

        return plan


# ── Cgroup Controller ──

class CgroupController:
    """Safe cgroup v2 controls.

    Only applies to non-critical background processes.
    All operations are reversible.
    """

    def __init__(self, logger: EventLogger):
        self.logger = logger
        self._cgroup_available: Optional[bool] = None

    def is_available(self) -> bool:
        """Check if cgroup v2 is available."""
        if self._cgroup_available is not None:
            return self._cgroup_available
        self._cgroup_available = os.path.isdir("/sys/fs/cgroup") and os.path.exists(
            "/sys/fs/cgroup/cgroup.controllers"
        )
        return self._cgroup_available

    def apply_renice(self, pid: int, process_name: str, nice_value: int) -> Dict[str, Any]:
        """Apply nice value to a process."""
        if _is_protected(process_name):
            return {"ok": False, "error": f"Cannot renice protected process: {process_name}"}

        if nice_value < 0 or nice_value > 19:
            return {"ok": False, "error": f"Nice value must be 0-19, got {nice_value}"}

        try:
            # Get current nice value for rollback
            proc = psutil.Process(pid) if HAS_PSUTIL else None
            old_nice = proc.nice() if proc else 0

            result = subprocess.run(
                ["renice", "-n", str(nice_value), "-p", str(pid)],
                capture_output=True, text=True, timeout=5,
            )

            if result.returncode != 0:
                return {"ok": False, "error": f"renice failed: {result.stderr.strip()}"}

            self.logger.log_event("system", "resource.renice_applied", {
                "pid": pid,
                "process": process_name,
                "old_nice": old_nice,
                "new_nice": nice_value,
            })

            return {
                "ok": True,
                "pid": pid,
                "process": process_name,
                "old_nice": old_nice,
                "new_nice": nice_value,
            }

        except Exception as e:
            return {"ok": False, "error": str(e)}

    def apply_ionice(self, pid: int, process_name: str, io_class: str = "idle") -> Dict[str, Any]:
        """Apply IO priority to a process."""
        if _is_protected(process_name):
            return {"ok": False, "error": f"Cannot ionice protected process: {process_name}"}

        class_map = {"idle": "3", "best-effort": "2", "realtime": "1"}
        io_class_num = class_map.get(io_class, "3")

        try:
            result = subprocess.run(
                ["ionice", "-c", io_class_num, "-p", str(pid)],
                capture_output=True, text=True, timeout=5,
            )

            if result.returncode != 0:
                return {"ok": False, "error": f"ionice failed: {result.stderr.strip()}"}

            self.logger.log_event("system", "resource.ionice_applied", {
                "pid": pid,
                "process": process_name,
                "io_class": io_class,
            })

            return {"ok": True, "pid": pid, "process": process_name, "io_class": io_class}

        except Exception as e:
            return {"ok": False, "error": str(e)}

    def reset_nice(self, pid: int, process_name: str) -> Dict[str, Any]:
        """Reset nice value to 0."""
        return self.apply_renice(pid, process_name, 0)

    def reset_ionice(self, pid: int, process_name: str) -> Dict[str, Any]:
        """Reset IO priority to default (best-effort)."""
        return self.apply_ionice(pid, process_name, "best-effort")

    def apply_limit(self, target: Dict, cpu_quota: Optional[int] = None,
                    memory_max: Optional[str] = None) -> Dict[str, Any]:
        """Apply cgroup limits. Requires cgroup v2."""
        if not self.is_available():
            return {"ok": False, "error": "cgroup v2 not available"}

        proc_name = target.get("process", "")
        if _is_protected(proc_name):
            return {"ok": False, "error": f"Cannot limit protected process: {proc_name}"}

        # cgroup v2 requires root — we use renice/ionice as safe fallback
        return {"ok": False, "error": "cgroup control requires elevated privileges — use renice/ionice instead"}

    def reset_limit(self, target: Dict) -> Dict[str, Any]:
        """Reset cgroup limits."""
        pid = target.get("pid", 0)
        proc_name = target.get("process", "")
        results = []
        results.append(self.reset_nice(pid, proc_name))
        results.append(self.reset_ionice(pid, proc_name))
        return {"ok": True, "results": results}


# ── Active Policy Tracker ──

class ActivePolicyTracker:
    """Tracks active resource policies with expiry and cleanup."""

    def __init__(self, logger: EventLogger):
        self.logger = logger
        self._active_policies: Dict[str, Dict] = {}
        self._lock = threading.Lock()

    def activate_policy(self, policy_id: str, policy: Dict[str, Any],
                        duration_minutes: int = 30) -> Dict:
        """Activate a resource policy with timeout."""
        now = time.time()
        expires = now + (duration_minutes * 60)

        record = {
            "policy_id": policy_id,
            "policy_type": policy.get("policy_type", ""),
            "title": policy.get("title", ""),
            "actions": policy.get("actions", []),
            "started_at": _iso_now(),
            "expires_at": dt.datetime.fromtimestamp(
                expires, tz=dt.timezone.utc
            ).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "status": "active",
            "duration_minutes": duration_minutes,
        }

        with self._lock:
            self._active_policies[policy_id] = record

        # Store in DB
        self._db_store(record)

        self.logger.log_event("system", "resource.policy_activated", {
            "policy_id": policy_id,
            "policy_type": record["policy_type"],
            "duration_minutes": duration_minutes,
        })

        return record

    def deactivate_policy(self, policy_id: str, cgroup: CgroupController) -> Dict:
        """Deactivate a resource policy, resetting all limits."""
        with self._lock:
            policy = self._active_policies.pop(policy_id, None)

        if not policy:
            return {"ok": False, "error": f"Policy {policy_id} not found"}

        # Reset all actions
        for action in policy.get("actions", []):
            pid = action.get("pid", 0)
            proc = action.get("process", "")
            if pid and proc:
                cgroup.reset_nice(pid, proc)
                cgroup.reset_ionice(pid, proc)

        policy["status"] = "deactivated"
        self._db_update_status(policy_id, "deactivated")

        self.logger.log_event("system", "resource.policy_deactivated", {
            "policy_id": policy_id,
        })

        return {"ok": True, "policy_id": policy_id}

    def cleanup_expired(self, cgroup: CgroupController) -> int:
        """Deactivate expired policies. Returns count of cleaned policies."""
        now = time.time()
        expired = []

        with self._lock:
            for pid, policy in list(self._active_policies.items()):
                try:
                    expires_str = policy.get("expires_at", "")
                    expires_dt = dt.datetime.strptime(
                        expires_str, "%Y-%m-%dT%H:%M:%SZ"
                    ).replace(tzinfo=dt.timezone.utc)
                    if expires_dt.timestamp() <= now:
                        expired.append(pid)
                except Exception:
                    pass

        for pid in expired:
            self.deactivate_policy(pid, cgroup)

        return len(expired)

    def list_active(self) -> List[Dict]:
        """List all active policies."""
        with self._lock:
            return list(self._active_policies.values())

    def get_ambient_status(self) -> Optional[str]:
        """Get a compact status string for the ambient bar."""
        with self._lock:
            if not self._active_policies:
                return None

            policy = next(iter(self._active_policies.values()))
            title = policy.get("title", "Resource policy")
            try:
                expires_str = policy.get("expires_at", "")
                expires_dt = dt.datetime.strptime(
                    expires_str, "%Y-%m-%dT%H:%M:%SZ"
                ).replace(tzinfo=dt.timezone.utc)
                remaining = int((expires_dt.timestamp() - time.time()) / 60)
                if remaining > 0:
                    return f"{title} · {remaining}m left"
            except Exception:
                pass
            return title

    def _db_store(self, record: Dict):
        """Store policy in DB."""
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute("""
                    INSERT OR REPLACE INTO resource_policies
                    (id, policy_type, targets_json, started_at, expires_at, status, rollback_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                """, (
                    record["policy_id"],
                    record["policy_type"],
                    json.dumps(record.get("actions", [])),
                    record["started_at"],
                    record["expires_at"],
                    record["status"],
                    json.dumps({"actions": record.get("actions", [])}),
                ))
                self.logger._conn.commit()
        except Exception:
            pass

    def _db_update_status(self, policy_id: str, status: str):
        """Update policy status in DB."""
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute(
                    "UPDATE resource_policies SET status=? WHERE id=?",
                    (status, policy_id)
                )
                self.logger._conn.commit()
        except Exception:
            pass


# ── DB Table Init ──

def ensure_resource_tables(logger: EventLogger):
    """Create Phase K resource policy tables."""
    try:
        with logger._lock:
            cur = logger._conn.cursor()
            cur.execute("""
                CREATE TABLE IF NOT EXISTS resource_policies (
                    id TEXT PRIMARY KEY,
                    policy_type TEXT NOT NULL,
                    targets_json TEXT DEFAULT '[]',
                    started_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'active',
                    rollback_json TEXT DEFAULT '{}'
                )
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_rp_status ON resource_policies(status);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_rp_expires ON resource_policies(expires_at);")
            logger._conn.commit()
    except Exception:
        pass
