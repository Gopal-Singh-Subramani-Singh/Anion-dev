#!/usr/bin/env python3
"""
Anion Phase 6: System Intelligence Coordinator

Lightweight system-level loop that observes system state and emits
non-intrusive suggestions. NO autonomous actions — observe + emit only.

D-Bus: org.anion.v1.Coordinator
"""

import datetime as dt
import json
import os
import sys
import time
from typing import Dict, List, Optional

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


class CoordinatorEngine:
    """Core coordinator logic — state aggregation and suggestion rules."""

    def __init__(self, logger: EventLogger, bus):
        self.logger = logger
        self.bus = bus
        self._last_state: Dict = {}
        self._suggestion_cooldowns: Dict[str, float] = {}
        self._suggestion_cooldown_sec = 300  # 5 min default

    # ── State Aggregation ──

    def aggregate_state(self) -> Dict:
        """Collect current system state from all available sources."""
        state = {
            "ts": _iso_now(),
            "active_workspace_id": None,
            "active_workspace_name": "",
            "active_app": "",
            "cpu_load": 0.0,
            "memory_usage": 0.0,
            "recent_activity_level": 0,
        }

        # 1. Active workspace (via D-Bus)
        try:
            ws_srv = self.bus.get("org.anion.v1.Workspace")
            ws_json = ws_srv.GetActiveWorkspace()
            if ws_json and ws_json != "{}":
                ws = json.loads(ws_json)
                state["active_workspace_id"] = ws.get("id")
                state["active_workspace_name"] = ws.get("name", "")
        except Exception:
            pass

        # 2. System load (psutil or /proc fallback)
        cpu, mem = self._read_system_load()
        state["cpu_load"] = cpu
        state["memory_usage"] = mem

        # 3. Recent activity level (event count in last 5 minutes)
        state["recent_activity_level"] = self._count_recent_events(minutes=5)

        # 4. Active app from context service
        try:
            ctx_srv = self.bus.get("org.anion.v1.Context")
            recent_json = ctx_srv.GetRecentContexts(1, "")
            recent = json.loads(recent_json)
            if recent:
                state["active_app"] = recent[0].get("active_app", "")
        except Exception:
            pass

        self._last_state = state
        return state

    def store_state(self, state: Dict):
        """Persist a state snapshot to the coordinator_state table."""
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                """INSERT INTO coordinator_state
                   (ts, active_workspace_id, active_app, cpu_load, memory_usage,
                    recent_activity_level, metadata)
                   VALUES (?,?,?,?,?,?,?)""",
                (state["ts"],
                 state.get("active_workspace_id"),
                 state.get("active_app", ""),
                 state.get("cpu_load", 0.0),
                 state.get("memory_usage", 0.0),
                 state.get("recent_activity_level", 0),
                 json.dumps({"workspace_name": state.get("active_workspace_name", "")}))
            )
            self.logger._conn.commit()

    def get_latest_state(self) -> Dict:
        """Read the most recent state from DB."""
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT * FROM coordinator_state ORDER BY id DESC LIMIT 1")
            row = cur.fetchone()
            if row:
                return dict(row)
        return self._last_state or {}

    # ── Suggestion Rules ──

    def evaluate_suggestions(self, state: Dict) -> List[Dict]:
        """Run simple pattern-based suggestion rules. Returns list of suggestions."""
        suggestions = []

        # Rule 1: Idle + active workspace → suggest resume
        if (state.get("cpu_load", 100) < 5.0
                and state.get("recent_activity_level", 100) == 0
                and state.get("active_workspace_id")):
            suggestions.append({
                "type": "idle_workspace_resume",
                "message": f"You're idle but workspace '{state.get('active_workspace_name', '')}' is active. Resume work?",
                "workspace_id": state["active_workspace_id"],
            })

        # Rule 2: Repeated file switching → suggest grouping
        switch_count = self._count_focus_changes(minutes=2)
        if switch_count >= 5:
            suggestions.append({
                "type": "repeated_switching",
                "message": f"Detected {switch_count} rapid focus changes. Consider grouping related files into a workspace.",
                "switch_count": switch_count,
            })

        # Rule 3 (Phase 7): Remote workspace available
        remote_ws = self._check_remote_workspaces()
        if remote_ws:
            suggestions.append({
                "type": "remote_workspace_available",
                "message": f"Resume workspace '{remote_ws.get('name', '')}' from {remote_ws.get('device_name', 'another device')}",
                "device_id": remote_ws.get("device_id", ""),
                "workspace_id": remote_ws.get("id"),
            })

        # Rule 4 (Phase 7): Remote clipboard available
        remote_clip = self._check_remote_clipboard()
        if remote_clip:
            suggestions.append({
                "type": "clipboard_available",
                "message": f"Clipboard from {remote_clip.get('device_name', 'another device')} available ({remote_clip.get('content_type', 'text')})",
                "device_id": remote_clip.get("device_id", ""),
            })

        # Emit suggestions (with cooldown)
        emitted = []
        for suggestion in suggestions:
            stype = suggestion["type"]
            now = time.time()
            last = self._suggestion_cooldowns.get(stype, 0)
            if now - last < self._suggestion_cooldown_sec:
                continue
            self._suggestion_cooldowns[stype] = now

            self.logger.log_event("system", "system.suggestion_generated", suggestion)
            emitted.append(suggestion)

        return emitted

    # ── Periodic Tick ──

    def tick(self) -> Dict:
        """Single coordinator tick: aggregate → store → suggest → emit."""
        state = self.aggregate_state()
        self.store_state(state)
        suggestions = self.evaluate_suggestions(state)

        self.logger.log_event("system", "system.state_updated", {
            "cpu_load": state["cpu_load"],
            "memory_usage": state["memory_usage"],
            "activity_level": state["recent_activity_level"],
        })

        return {"state": state, "suggestions": suggestions}

    # ── Helpers ──

    def _read_system_load(self) -> tuple:
        """Read CPU and memory usage."""
        if HAS_PSUTIL:
            try:
                cpu = psutil.cpu_percent(interval=None)
                mem = psutil.virtual_memory().percent
                return (cpu, mem)
            except Exception:
                pass

        # /proc fallback
        try:
            with open("/proc/loadavg", "r") as f:
                load1 = float(f.read().split()[0])
                cpu_count = os.cpu_count() or 1
                cpu_pct = min(100.0, (load1 / cpu_count) * 100.0)

            with open("/proc/meminfo", "r") as f:
                lines = f.readlines()
                mem_total = mem_avail = 0
                for line in lines:
                    if line.startswith("MemTotal:"):
                        mem_total = int(line.split()[1])
                    elif line.startswith("MemAvailable:"):
                        mem_avail = int(line.split()[1])
                mem_pct = ((mem_total - mem_avail) / max(mem_total, 1)) * 100.0 if mem_total else 0.0
            return (round(cpu_pct, 1), round(mem_pct, 1))
        except Exception:
            return (0.0, 0.0)

    def _count_recent_events(self, minutes: int = 5) -> int:
        """Count events in the last N minutes."""
        cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute("SELECT COUNT(*) FROM events WHERE timestamp >= ?", (cutoff,))
                return cur.fetchone()[0]
        except Exception:
            return 0

    def _count_focus_changes(self, minutes: int = 2) -> int:
        """Count focus change events in the last N minutes."""
        cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute(
                    "SELECT COUNT(*) FROM events WHERE event='ctx.focus_changed' AND timestamp >= ?",
                    (cutoff,))
                return cur.fetchone()[0]
        except Exception:
            return 0

    def get_recent_suggestions(self, limit: int = 10) -> List[Dict]:
        """Read recent suggestions from the events table."""
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute(
                    "SELECT timestamp, metadata FROM events WHERE event='system.suggestion_generated' ORDER BY id DESC LIMIT ?",
                    (limit,))
                rows = cur.fetchall()
                results = []
                for row in rows:
                    meta = row["metadata"] if isinstance(row["metadata"], dict) else json.loads(row["metadata"] or "{}")
                    meta["ts"] = row["timestamp"]
                    results.append(meta)
                return results
        except Exception:
            return []

    def _check_remote_workspaces(self) -> Optional[Dict]:
        """Check if there are recent remote workspace sync entries."""
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute(
                    """SELECT s.device_id, s.data_json, d.device_name
                       FROM sync_state s
                       LEFT JOIN devices d ON s.device_id = d.device_id
                       WHERE s.category='workspace_metadata' AND s.direction='incoming' AND s.status='completed'
                       ORDER BY s.ts DESC LIMIT 1"""
                )
                row = cur.fetchone()
                if row:
                    data = json.loads(row["data_json"]) if isinstance(row["data_json"], str) else row["data_json"]
                    if isinstance(data, list) and data:
                        ws = data[0]
                        ws["device_id"] = row["device_id"]
                        ws["device_name"] = row["device_name"] or row["device_id"]
                        return ws
        except Exception:
            pass
        return None

    def _check_remote_clipboard(self) -> Optional[Dict]:
        """Check if there's a recent remote clipboard entry."""
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute(
                    """SELECT c.device_id, c.content_type, c.ts, d.device_name
                       FROM clipboard_state c
                       LEFT JOIN devices d ON c.device_id = d.device_id
                       ORDER BY c.ts DESC LIMIT 1"""
                )
                row = cur.fetchone()
                if row:
                    return {
                        "device_id": row["device_id"],
                        "device_name": row["device_name"] or row["device_id"],
                        "content_type": row["content_type"],
                        "ts": row["ts"],
                    }
        except Exception:
            pass
        return None


class AnionCoordinatorService:
    """
    <node>
      <interface name='org.anion.v1.Coordinator'>
        <method name='GetSystemState'>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='GetSuggestions'>
          <arg type='i' name='limit' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='Tick'>
          <arg type='s' name='result' direction='out'/>
        </method>
        <signal name='StateUpdated'>
          <arg type='s' name='ts'/>
        </signal>
        <signal name='SuggestionGenerated'>
          <arg type='s' name='suggestion_json'/>
        </signal>
      </interface>
    </node>
    """
    StateUpdated = signal()
    SuggestionGenerated = signal()

    def __init__(self, engine: CoordinatorEngine):
        self.engine = engine

    def GetSystemState(self) -> str:
        state = self.engine.get_latest_state()
        return json.dumps(state)

    def GetSuggestions(self, limit: int) -> str:
        return json.dumps(self.engine.get_recent_suggestions(limit))

    def Tick(self) -> str:
        result = self.engine.tick()
        ts = result["state"].get("ts", "")
        GLib.idle_add(self.StateUpdated, ts)
        for s in result.get("suggestions", []):
            GLib.idle_add(self.SuggestionGenerated, json.dumps(s))
        return json.dumps(result)


def _coordinator_tick(engine: CoordinatorEngine, service: AnionCoordinatorService) -> bool:
    """GLib timer callback."""
    try:
        result = engine.tick()
        ts = result["state"].get("ts", "")
        GLib.idle_add(service.StateUpdated, ts)
        for s in result.get("suggestions", []):
            GLib.idle_add(service.SuggestionGenerated, json.dumps(s))
    except Exception as e:
        print(f"[anion-coordinator] Tick error: {e}")
    return True


def main():
    print("[anion-coordinator] Starting...")
    sys_path = os.path.dirname(os.path.abspath(__file__))
    if sys_path not in sys.path:
        sys.path.insert(0, sys_path)

    bus = SessionBus()
    logger = EventLogger()
    engine = CoordinatorEngine(logger, bus)
    service = AnionCoordinatorService(engine)
    bus.publish("org.anion.v1.Coordinator", service)

    logger.log_event("system", "coordinator.started", {})
    print("[anion-coordinator] D-Bus service org.anion.v1.Coordinator started.")

    # Run coordinator tick every 30 seconds
    GLib.timeout_add(30_000, _coordinator_tick, engine, service)

    loop = GLib.MainLoop()
    try:
        loop.run()
    except KeyboardInterrupt:
        print("[anion-coordinator] Stopping...")


if __name__ == "__main__":
    main()
