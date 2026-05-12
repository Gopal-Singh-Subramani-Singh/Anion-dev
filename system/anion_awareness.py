#!/usr/bin/env python3
"""
anion_awareness.py — Phase B: Real System + Live Awareness

Persistent, event-driven awareness layer that continuously monitors:
  1. Active window (xdotool / xprintidle fallback)
  2. Session duration (reset on long idle or reboot)
  3. Idle state detection (xprintidle or /proc/uptime)
  4. CPU / RAM usage (psutil or /proc fallback)
  5. File activity (recent changes from event log)
  6. Time-of-day awareness

All signals flow into the existing event log as standardized events.
No new telemetry framework — reuses EventLogger.

Design constraints:
  - Efficient polling: window check 2s, idle 5s, resources 10s
  - Emit events only on state *change* (no spam)
  - Thread-safe, crash-resilient
  - Does NOT block UI or assistant pipeline
"""

import datetime as dt
import json
import logging
import os
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    import psutil
    HAS_PSUTIL = True
except ImportError:
    psutil = None
    HAS_PSUTIL = False

logger = logging.getLogger("anion-awareness")


# ─── Constants ────────────────────────────────────────────────────────────────

# Polling intervals (seconds)
WINDOW_POLL_INTERVAL = 2.0
IDLE_POLL_INTERVAL = 5.0
RESOURCE_POLL_INTERVAL = 10.0
SESSION_CHECK_INTERVAL = 60.0
TIME_OF_DAY_INTERVAL = 300.0  # 5 minutes

# Thresholds
IDLE_THRESHOLD_SECONDS = 300       # 5 minutes = idle
LONG_IDLE_THRESHOLD_SECONDS = 1800  # 30 minutes = session reset
SESSION_RESET_IDLE_MINUTES = 30
CPU_SPIKE_THRESHOLD = 85.0
RAPID_SWITCH_WINDOW = 30          # seconds
RAPID_SWITCH_COUNT = 6            # switches within window


# ─── Data Models ──────────────────────────────────────────────────────────────

@dataclass
class WindowState:
    """Current active window."""
    app: str = ""
    title: str = ""
    timestamp: float = 0.0


@dataclass
class AwarenessSnapshot:
    """Complete machine awareness state at a point in time."""
    active_window: str = ""
    active_window_title: str = ""
    session_minutes: float = 0.0
    idle_seconds: int = 0
    idle_state: bool = False
    cpu_percent: float = 0.0
    ram_percent: float = 0.0
    time_of_day: str = ""  # morning, afternoon, evening, night
    hour: int = 0
    recent_files: List[str] = field(default_factory=list)
    window_switch_count: int = 0
    timestamp: str = ""


# ─── Helpers ──────────────────────────────────────────────────────────────────

def _iso_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _time_of_day(hour: int) -> str:
    """Classify the current hour into a time-of-day bucket."""
    if 5 <= hour < 12:
        return "morning"
    elif 12 <= hour < 17:
        return "afternoon"
    elif 17 <= hour < 21:
        return "evening"
    else:
        return "night"


def _get_active_window_xdotool() -> Optional[Dict[str, str]]:
    """Get active window info using xdotool."""
    try:
        result = subprocess.run(
            ["xdotool", "getactivewindow", "getwindowname"],
            capture_output=True, text=True, timeout=2,
        )
        title = (result.stdout or "").strip()
        if not title:
            return None

        # Extract app name from title heuristically
        if " - " in title:
            # "file.py - Visual Studio Code" → app = "Visual Studio Code"
            parts = title.rsplit(" - ", 1)
            app = parts[-1].strip() if len(parts) > 1 else "Unknown"
        elif " — " in title:
            parts = title.rsplit(" — ", 1)
            app = parts[-1].strip() if len(parts) > 1 else "Unknown"
        else:
            app = title.split()[0] if title else "Unknown"

        return {"app": app, "title": title}
    except FileNotFoundError:
        return None
    except Exception:
        return None


def _get_idle_time_xprintidle() -> Optional[int]:
    """Get idle time in milliseconds using xprintidle."""
    try:
        result = subprocess.run(
            ["xprintidle"],
            capture_output=True, text=True, timeout=2,
        )
        ms = int((result.stdout or "0").strip())
        return ms
    except FileNotFoundError:
        return None
    except Exception:
        return None


def _get_idle_time_proc() -> Optional[int]:
    """Fallback: estimate idle from /proc/stat (very rough)."""
    try:
        with open("/proc/uptime", "r") as f:
            parts = f.read().split()
            idle_seconds = float(parts[1])
            return int(idle_seconds * 1000)
    except Exception:
        return None


def _get_cpu_ram() -> Dict[str, float]:
    """Get CPU and RAM usage."""
    stats = {"cpu": 0.0, "ram": 0.0}
    if HAS_PSUTIL:
        try:
            stats["cpu"] = psutil.cpu_percent(interval=None)
            mem = psutil.virtual_memory()
            stats["ram"] = mem.percent
        except Exception:
            pass
    else:
        # /proc fallback
        try:
            with open("/proc/loadavg", "r") as f:
                load1 = float(f.read().split()[0])
                cpu_count = os.cpu_count() or 1
                stats["cpu"] = round(min(100.0, (load1 / cpu_count) * 100.0), 1)
        except Exception:
            pass
        try:
            with open("/proc/meminfo", "r") as f:
                total = avail = 0
                for line in f:
                    if line.startswith("MemTotal:"):
                        total = int(line.split()[1])
                    elif line.startswith("MemAvailable:"):
                        avail = int(line.split()[1])
                if total > 0:
                    stats["ram"] = round(((total - avail) / total) * 100.0, 1)
        except Exception:
            pass
    return stats


# ─── Awareness Engine ─────────────────────────────────────────────────────────

class AwarenessEngine:
    """Persistent awareness engine that monitors machine state.

    Runs background threads to poll system signals and emits
    standardized events into the existing EventLogger.

    Usage:
        engine = AwarenessEngine(event_logger)
        engine.start()
        ...
        snapshot = engine.get_snapshot()
        ...
        engine.stop()
    """

    def __init__(self, event_logger=None, on_session_reset=None, window_manager=None):
        self._logger = event_logger
        self._on_session_reset = on_session_reset
        self._wm = window_manager  # Phase G
        self._stop = threading.Event()
        self._lock = threading.RLock()

        # ── State ──
        self._session_start: float = time.time()
        self._last_activity: float = time.time()

        # Window tracking
        self._current_window = WindowState()
        self._window_history: List[Tuple[str, float]] = []  # (app, timestamp)
        self._window_switch_timestamps: List[float] = []

        # Idle tracking
        self._idle_seconds: int = 0
        self._is_idle: bool = False
        self._was_idle: bool = False

        # Resource tracking
        self._cpu: float = 0.0
        self._ram: float = 0.0
        self._last_cpu_spike: float = 0.0

        # Time awareness
        self._current_tod: str = ""
        self._current_hour: int = -1

        # Recent files (from event log)
        self._recent_files: List[str] = []

        # Threads
        self._threads: List[threading.Thread] = []

        # Suspend/resume detection
        self._last_tick: float = time.monotonic()

    # ── Public API ──

    def start(self) -> None:
        """Start all awareness polling threads."""
        self._stop.clear()
        self._session_start = time.time()

        threads = [
            ("awareness-window", self._window_loop),
            ("awareness-idle", self._idle_loop),
            ("awareness-resources", self._resource_loop),
            ("awareness-session", self._session_loop),
            ("awareness-time", self._time_of_day_loop),
        ]

        for name, target in threads:
            t = threading.Thread(target=target, name=name, daemon=True)
            t.start()
            self._threads.append(t)

        self._emit_event("awareness_started", {
            "session_start": _iso_now(),
            "has_psutil": HAS_PSUTIL,
        })
        logger.info("Awareness engine started with %d threads", len(self._threads))

    def stop(self) -> None:
        """Stop all awareness threads."""
        self._stop.set()
        for t in self._threads:
            t.join(timeout=3.0)
        self._threads.clear()
        self._emit_event("awareness_stopped", {})
        logger.info("Awareness engine stopped")

    def get_snapshot(self) -> AwarenessSnapshot:
        """Get the current complete awareness snapshot."""
        with self._lock:
            hour = dt.datetime.now().hour
            return AwarenessSnapshot(
                active_window=self._current_window.app,
                active_window_title=self._current_window.title,
                session_minutes=round((time.time() - self._session_start) / 60.0, 1),
                idle_seconds=self._idle_seconds,
                idle_state=self._is_idle,
                cpu_percent=round(self._cpu, 1),
                ram_percent=round(self._ram, 1),
                time_of_day=_time_of_day(hour),
                hour=hour,
                recent_files=list(self._recent_files),
                window_switch_count=self._count_recent_switches(),
                timestamp=_iso_now(),
            )

    def get_context_dict(self) -> Dict[str, Any]:
        """Get awareness data as a dict for context engine integration."""
        snap = self.get_snapshot()
        out = {
            "active_window": snap.active_window,
            "active_window_title": snap.active_window_title,
            "session_duration_minutes": snap.session_minutes,
            "idle_seconds": snap.idle_seconds,
            "idle_state": snap.idle_state,
            "idle_minutes": snap.idle_seconds / 60.0,
            "cpu_percent": snap.cpu_percent,
            "ram_percent": snap.ram_percent,
            "time_of_day": snap.time_of_day,
            "hour": snap.hour,
            "recent_files": snap.recent_files,
            "window_switch_count": snap.window_switch_count,
            "session_active": not snap.idle_state,
        }
        
        # Phase G: Inject desktop state
        if self._wm:
            try:
                out["desktop"] = self._wm.get_context_dict()
            except Exception:
                pass
                
        return out

    def reset_session(self, reason: str = "manual_or_idle") -> None:
        """Reset session timer (called on long idle recovery or reboot)."""
        # Phase C: Trigger callback before resetting so we can capture the ending session
        if self._on_session_reset:
            try:
                self._on_session_reset(reason)
            except Exception as e:
                import logging
                logging.getLogger("anion-awareness").error(f"Session reset callback failed: {e}")

        with self._lock:
            self._session_start = time.time()
        self._emit_event("session_reset", {"reason": reason})

    # ── Private: Event emission ──

    def _emit_event(self, event_type: str, data: Dict[str, Any]) -> None:
        """Log an awareness event to the event system."""
        if not self._logger:
            return
        try:
            data["subsystem"] = "awareness"
            data["timestamp"] = _iso_now()
            self._logger.log_event("system", f"awareness.{event_type}", data)
        except Exception as e:
            logger.error("Failed to emit awareness event %s: %s", event_type, e)

    # ── Private: Polling loops ──

    def _window_loop(self) -> None:
        """Poll active window every 2 seconds, emit on change."""
        while not self._stop.wait(WINDOW_POLL_INTERVAL):
            try:
                self._check_suspend_resume()
                info = _get_active_window_xdotool()
                if info is None:
                    continue

                with self._lock:
                    old = self._current_window
                    new_app = info["app"]
                    new_title = info["title"]

                    # Only emit on actual change
                    if new_app != old.app or new_title != old.title:
                        now = time.time()
                        self._current_window = WindowState(
                            app=new_app, title=new_title, timestamp=now
                        )
                        self._window_switch_timestamps.append(now)
                        # Trim old timestamps
                        cutoff = now - RAPID_SWITCH_WINDOW
                        self._window_switch_timestamps = [
                            t for t in self._window_switch_timestamps if t > cutoff
                        ]
                        self._last_activity = now

                        self._emit_event("window_focus", {
                            "app": new_app,
                            "title": new_title[:200],
                            "previous_app": old.app,
                        })

                        # Detect rapid switching
                        switch_count = self._count_recent_switches()
                        if switch_count >= RAPID_SWITCH_COUNT:
                            self._emit_event("rapid_window_switching", {
                                "count": switch_count,
                                "window_seconds": RAPID_SWITCH_WINDOW,
                            })

            except Exception as e:
                logger.error("Window poll error: %s", e)

    def _idle_loop(self) -> None:
        """Poll idle state every 5 seconds."""
        while not self._stop.wait(IDLE_POLL_INTERVAL):
            try:
                idle_ms = _get_idle_time_xprintidle()
                if idle_ms is None:
                    # No xprintidle — estimate from last known activity
                    idle_ms = int((time.time() - self._last_activity) * 1000)

                idle_seconds = idle_ms // 1000

                with self._lock:
                    self._idle_seconds = idle_seconds
                    was_idle = self._is_idle
                    now_idle = idle_seconds >= IDLE_THRESHOLD_SECONDS

                    if now_idle != was_idle:
                        self._is_idle = now_idle
                        self._emit_event("idle_state", {
                            "idle": now_idle,
                            "idle_seconds": idle_seconds,
                        })

                        if not now_idle and was_idle:
                            # Returning from idle
                            self._last_activity = time.time()
                            self._emit_event("idle_recovery", {
                                "idle_duration_seconds": idle_seconds,
                            })

                    # Check for session reset on very long idle
                    if idle_seconds >= LONG_IDLE_THRESHOLD_SECONDS and not self._was_idle:
                        self._was_idle = True
                        self.reset_session(reason="suspend_gap")
                    elif idle_seconds < LONG_IDLE_THRESHOLD_SECONDS:
                        self._was_idle = False

            except Exception as e:
                logger.error("Idle poll error: %s", e)

    def _resource_loop(self) -> None:
        """Poll CPU/RAM every 10 seconds."""
        last_cpu = 0.0
        last_ram = 0.0
        # Significant change thresholds
        CPU_CHANGE_THRESHOLD = 15.0  # emit event if CPU changes by 15%+
        RAM_CHANGE_THRESHOLD = 10.0

        while not self._stop.wait(RESOURCE_POLL_INTERVAL):
            try:
                stats = _get_cpu_ram()
                cpu = stats["cpu"]
                ram = stats["ram"]

                with self._lock:
                    self._cpu = cpu
                    self._ram = ram

                # Emit only on significant change
                cpu_delta = abs(cpu - last_cpu)
                ram_delta = abs(ram - last_ram)

                if cpu_delta >= CPU_CHANGE_THRESHOLD or ram_delta >= RAM_CHANGE_THRESHOLD:
                    self._emit_event("resource_usage", {
                        "cpu": round(cpu, 1),
                        "ram": round(ram, 1),
                    })
                    last_cpu = cpu
                    last_ram = ram

                # CPU spike detection
                if cpu >= CPU_SPIKE_THRESHOLD:
                    now = time.time()
                    with self._lock:
                        if now - self._last_cpu_spike > 60:  # 1 min cooldown
                            self._last_cpu_spike = now
                            self._emit_event("cpu_spike", {
                                "cpu": round(cpu, 1),
                                "threshold": CPU_SPIKE_THRESHOLD,
                            })

            except Exception as e:
                logger.error("Resource poll error: %s", e)

    def _session_loop(self) -> None:
        """Track session duration, emit periodic updates."""
        while not self._stop.wait(SESSION_CHECK_INTERVAL):
            try:
                with self._lock:
                    minutes = (time.time() - self._session_start) / 60.0

                # Emit every 30 minutes
                if int(minutes) > 0 and int(minutes) % 30 == 0:
                    self._emit_event("session_duration", {
                        "minutes": round(minutes, 1),
                        "hours": round(minutes / 60.0, 2),
                    })

            except Exception as e:
                logger.error("Session loop error: %s", e)

    def _time_of_day_loop(self) -> None:
        """Track time-of-day changes."""
        while not self._stop.wait(TIME_OF_DAY_INTERVAL):
            try:
                hour = dt.datetime.now().hour
                tod = _time_of_day(hour)

                with self._lock:
                    if tod != self._current_tod:
                        old_tod = self._current_tod
                        self._current_tod = tod
                        self._current_hour = hour

                        if old_tod:  # Don't emit on first check
                            self._emit_event("time_of_day_changed", {
                                "previous": old_tod,
                                "current": tod,
                                "hour": hour,
                            })

            except Exception as e:
                logger.error("Time-of-day loop error: %s", e)

    # ── Private: Helpers ──

    def _count_recent_switches(self) -> int:
        """Count window switches in the last RAPID_SWITCH_WINDOW seconds."""
        cutoff = time.time() - RAPID_SWITCH_WINDOW
        return len([t for t in self._window_switch_timestamps if t > cutoff])

    def _check_suspend_resume(self) -> None:
        """Detect suspend/resume by checking for time gaps."""
        now = time.monotonic()
        gap = now - self._last_tick
        self._last_tick = now

        # If more than 30 seconds passed in a 2-second polling loop,
        # the system was likely suspended
        if gap > 30:
            self._emit_event("suspend_resume_detected", {
                "gap_seconds": round(gap, 1),
            })
            self.reset_session(reason="long_idle_recovery")

    def refresh_recent_files(self) -> None:
        """Pull recent file events from the event log."""
        if not self._logger:
            return
        try:
            rows = self._logger.events_tail(
                n=20,
                source="system",
                contains="fs.",
                exclude_telemetry=True,
            )
            files = []
            for r in rows:
                meta = r.get("metadata", "")
                if isinstance(meta, str):
                    try:
                        meta = json.loads(meta)
                    except Exception:
                        continue
                if isinstance(meta, dict):
                    path = meta.get("path", "")
                    if path and path not in files:
                        files.append(path)
            with self._lock:
                self._recent_files = files[:10]
        except Exception as e:
            logger.error("Failed to refresh recent files: %s", e)


# ─── Standalone service entry point ──────────────────────────────────────────

def main():
    """Run awareness engine as a standalone service."""
    logging.basicConfig(
        level=logging.INFO,
        format="[%(asctime)s] %(name)s %(levelname)s: %(message)s",
    )

    from anion_ct import EventLogger
    event_logger = EventLogger()

    # Enable WAL mode for better concurrency
    try:
        with event_logger._lock:
            cur = event_logger._conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute("PRAGMA synchronous=NORMAL;")
            cur.execute("PRAGMA cache_size=10000;")
            event_logger._conn.commit()
        logger.info("SQLite WAL mode enabled")
    except Exception as e:
        logger.warning("Failed to enable WAL mode: %s", e)

    engine = AwarenessEngine(event_logger)
    engine.start()

    print("[awareness] Anion Awareness Engine running. Press Ctrl+C to stop.")

    try:
        while True:
            time.sleep(30)
            # Periodic file refresh
            engine.refresh_recent_files()
            # Log snapshot summary periodically
            snap = engine.get_snapshot()
            logger.info(
                "Snapshot: window=%s session=%.0fm idle=%ds cpu=%.0f%% ram=%.0f%% tod=%s",
                snap.active_window, snap.session_minutes,
                snap.idle_seconds, snap.cpu_percent, snap.ram_percent,
                snap.time_of_day,
            )
    except KeyboardInterrupt:
        print("\n[awareness] Shutting down...")
        engine.stop()


if __name__ == "__main__":
    main()
