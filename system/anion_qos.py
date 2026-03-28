#!/usr/bin/env python3
"""
Anion Phase 6: Quality of Service (Resource Intelligence)

Prioritizes system resources based on user activity using cgroups v2.
Gracefully degrades to monitor-only mode without permissions.

D-Bus: org.anion.v1.QoS
"""

import datetime as dt
import json
import os
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Set

import gi
gi.require_version('GLib', '2.0')
from gi.repository import GLib

from pydbus import SessionBus
from pydbus.generic import signal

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


# ── Config ──

DEFAULT_CONFIG = {
    "enabled": True,
    "max_boost": 500,       # cpu.weight for foreground (default 100)
    "max_throttle": 30,     # cpu.weight for idle background
    "min_weight": 10,       # absolute floor — never starve
    "cgroup_base": "/sys/fs/cgroup/anion.slice",
}

PROTECTED_PIDS: Set[int] = {0, 1}  # init/systemd
MIN_PID = 100  # never touch PIDs below this


def load_qos_config() -> Dict:
    """Load QoS config from ~/.anion/policy.json, key 'qos'."""
    policy_path = os.path.expanduser("~/.anion/policy.json")
    config = DEFAULT_CONFIG.copy()
    try:
        if os.path.exists(policy_path):
            with open(policy_path, "r") as f:
                cfg = json.load(f)
            if isinstance(cfg, dict) and "qos" in cfg:
                qos_cfg = cfg["qos"]
                if isinstance(qos_cfg, dict):
                    for k in ("enabled", "max_boost", "max_throttle", "min_weight"):
                        if k in qos_cfg:
                            config[k] = qos_cfg[k]
    except Exception:
        pass
    return config


class QoSEngine:
    """Resource intelligence engine using cgroups v2."""

    def __init__(self, logger: EventLogger, bus):
        self.logger = logger
        self.bus = bus
        self.config = load_qos_config()
        self.enabled = self.config.get("enabled", True)
        self.cgroup_base = self.config.get("cgroup_base", DEFAULT_CONFIG["cgroup_base"])
        self._cgroup_available = self._check_cgroup_support()
        self._active_adjustments: Dict[int, Dict] = {}  # pid -> {weight, reason}

        if not self._cgroup_available:
            print("[anion-qos] WARNING: cgroups v2 not available or no write access. Monitor-only mode.")

    def _check_cgroup_support(self) -> bool:
        """Check if cgroups v2 is available and writable."""
        cg_base = Path(self.cgroup_base)
        # Check cgroups v2 is mounted
        if not Path("/sys/fs/cgroup/cgroup.controllers").exists():
            return False
        # Check if we can create our slice
        try:
            cg_base.mkdir(parents=True, exist_ok=True)
            test_file = cg_base / ".anion_test"
            test_file.touch()
            test_file.unlink()
            return True
        except (PermissionError, OSError):
            return False

    # ── System Stats ──

    def get_system_stats(self) -> Dict:
        """Read system CPU and memory stats."""
        stats = {"cpu_percent": 0.0, "memory_percent": 0.0, "memory_total_mb": 0, "memory_used_mb": 0}

        if HAS_PSUTIL:
            try:
                stats["cpu_percent"] = psutil.cpu_percent(interval=None)
                mem = psutil.virtual_memory()
                stats["memory_percent"] = mem.percent
                stats["memory_total_mb"] = mem.total // (1024 * 1024)
                stats["memory_used_mb"] = mem.used // (1024 * 1024)
                return stats
            except Exception:
                pass

        # /proc fallback
        try:
            with open("/proc/loadavg", "r") as f:
                load1 = float(f.read().split()[0])
                cpu_count = os.cpu_count() or 1
                stats["cpu_percent"] = round(min(100.0, (load1 / cpu_count) * 100.0), 1)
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
                        (stats["memory_used_mb"] / stats["memory_total_mb"]) * 100.0, 1)
        except Exception:
            pass

        return stats

    # ── Foreground Detection ──

    def get_foreground_pids(self) -> Set[int]:
        """Identify PIDs that should be boosted (foreground/active workspace)."""
        fg_pids: Set[int] = set()

        # Method 1: Active window PID (X11)
        try:
            import subprocess
            result = subprocess.run(
                ["xdotool", "getactivewindow", "getwindowpid"],
                capture_output=True, text=True, timeout=2)
            if result.returncode == 0:
                pid = int(result.stdout.strip())
                if pid > MIN_PID:
                    fg_pids.add(pid)
        except Exception:
            pass

        # Method 2: Workspace file → process mapping
        try:
            ws_srv = self.bus.get("org.anion.v1.Workspace")
            ws_json = ws_srv.GetActiveWorkspace()
            if ws_json and ws_json != "{}":
                ws = json.loads(ws_json)
                entities = ws.get("entities", [])
                file_paths = {e["entity_id"] for e in entities
                              if e.get("entity_type") == "file"}
                if file_paths and HAS_PSUTIL:
                    for proc in psutil.process_iter(['pid', 'open_files']):
                        try:
                            pid = proc.info['pid']
                            if pid <= MIN_PID:
                                continue
                            open_files = proc.info.get('open_files') or []
                            for of in open_files:
                                if of.path in file_paths:
                                    fg_pids.add(pid)
                                    break
                        except (psutil.NoSuchProcess, psutil.AccessDenied):
                            continue
        except Exception:
            pass

        return fg_pids

    # ── cgroups v2 Integration ──

    def apply_adjustments(self) -> List[Dict]:
        """Apply CPU weight adjustments based on foreground detection."""
        if not self.enabled:
            return []

        fg_pids = self.get_foreground_pids()
        if not fg_pids:
            return []

        if not self._cgroup_available:
            # Monitor-only: log what we would do but don't apply
            adjustments = []
            for pid in fg_pids:
                adjustments.append({
                    "pid": pid,
                    "action": "would_boost",
                    "weight": self.config["max_boost"],
                    "mode": "monitor_only",
                })
            return adjustments

        adjustments = []
        max_boost = int(self.config.get("max_boost", 500))
        min_weight = max(int(self.config.get("min_weight", 10)), 10)

        for pid in fg_pids:
            if pid in PROTECTED_PIDS or pid < MIN_PID:
                continue
            if not self._is_process_alive(pid):
                continue

            try:
                cg_dir = Path(self.cgroup_base) / f"pid-{pid}"
                cg_dir.mkdir(parents=True, exist_ok=True)

                # Write CPU weight
                weight_file = cg_dir / "cpu.weight"
                weight = max(min_weight, min(max_boost, max_boost))
                weight_file.write_text(str(weight))

                # Move process to this cgroup
                procs_file = cg_dir / "cgroup.procs"
                procs_file.write_text(str(pid))

                adjustment = {"pid": pid, "action": "boost", "weight": weight}
                self._active_adjustments[pid] = adjustment
                adjustments.append(adjustment)

            except (PermissionError, OSError) as e:
                self.logger.log_event("system", "qos.error", {
                    "pid": pid, "error": str(e), "action": "boost"})

        if adjustments:
            self.logger.log_event("system", "qos.adjustment_applied", {
                "adjustments": adjustments, "ts": _iso_now()})

        return adjustments

    def reset_adjustments(self):
        """Remove all cgroup adjustments — instant reversal."""
        if not self._cgroup_available:
            self._active_adjustments.clear()
            return

        for pid in list(self._active_adjustments.keys()):
            try:
                cg_dir = Path(self.cgroup_base) / f"pid-{pid}"
                if cg_dir.exists():
                    # Move process back to parent cgroup
                    parent_procs = Path(self.cgroup_base) / "cgroup.procs"
                    if parent_procs.exists() and self._is_process_alive(pid):
                        parent_procs.write_text(str(pid))
            except Exception:
                pass

        self._active_adjustments.clear()
        self.logger.log_event("system", "qos.adjustments_reset", {"ts": _iso_now()})

    def _is_process_alive(self, pid: int) -> bool:
        """Check if a process exists."""
        try:
            os.kill(pid, 0)
            return True
        except (ProcessLookupError, PermissionError):
            return False

    # ── Status ──

    def get_status(self) -> Dict:
        """Return current QoS status."""
        return {
            "enabled": self.enabled,
            "cgroup_available": self._cgroup_available,
            "active_adjustments": list(self._active_adjustments.values()),
            "config": {
                "max_boost": self.config.get("max_boost"),
                "max_throttle": self.config.get("max_throttle"),
                "min_weight": self.config.get("min_weight"),
            },
            "system_stats": self.get_system_stats(),
        }

    # ── Tick ──

    def tick(self):
        """Periodic QoS evaluation."""
        if not self.enabled:
            return
        # Clean up stale adjustments for dead processes
        stale = [pid for pid in self._active_adjustments if not self._is_process_alive(pid)]
        for pid in stale:
            del self._active_adjustments[pid]
        # Apply new adjustments
        self.apply_adjustments()


class AnionQoSService:
    """
    <node>
      <interface name='org.anion.v1.QoS'>
        <method name='GetStatus'>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='Enable'>
          <arg type='b' name='result' direction='out'/>
        </method>
        <method name='Disable'>
          <arg type='b' name='result' direction='out'/>
        </method>
        <method name='ResetAll'>
          <arg type='b' name='result' direction='out'/>
        </method>
        <signal name='AdjustmentApplied'>
          <arg type='s' name='adjustment_json'/>
        </signal>
      </interface>
    </node>
    """
    AdjustmentApplied = signal()

    def __init__(self, engine: QoSEngine):
        self.engine = engine

    def GetStatus(self) -> str:
        return json.dumps(self.engine.get_status())

    def Enable(self) -> bool:
        self.engine.enabled = True
        self.engine.logger.log_event("system", "qos.enabled", {})
        return True

    def Disable(self) -> bool:
        self.engine.enabled = False
        self.engine.reset_adjustments()
        self.engine.logger.log_event("system", "qos.disabled", {})
        return True

    def ResetAll(self) -> bool:
        self.engine.reset_adjustments()
        return True


def _qos_tick(engine: QoSEngine, service: AnionQoSService) -> bool:
    """GLib timer callback."""
    try:
        engine.tick()
    except Exception as e:
        print(f"[anion-qos] Tick error: {e}")
    return True


def main():
    print("[anion-qos] Starting...")
    sys_path = os.path.dirname(os.path.abspath(__file__))
    if sys_path not in sys.path:
        sys.path.insert(0, sys_path)

    bus = SessionBus()
    logger = EventLogger()
    engine = QoSEngine(logger, bus)
    service = AnionQoSService(engine)
    bus.publish("org.anion.v1.QoS", service)

    logger.log_event("system", "qos.started", {
        "cgroup_available": engine._cgroup_available,
        "enabled": engine.enabled,
    })
    print(f"[anion-qos] D-Bus service org.anion.v1.QoS started (cgroups={'yes' if engine._cgroup_available else 'no'}).")

    # Run QoS tick every 10 seconds
    GLib.timeout_add(10_000, _qos_tick, engine, service)

    loop = GLib.MainLoop()
    try:
        loop.run()
    except KeyboardInterrupt:
        engine.reset_adjustments()
        print("[anion-qos] Stopping...")


if __name__ == "__main__":
    main()
