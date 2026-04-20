#!/usr/bin/env python3
"""
Anion Phase 3: Context Awareness Service (Extended)

Features:
  - AT-SPI2 event-driven capture (focus, text-changed, caret, selection)
  - Per-app rate limiting (min_interval_ms)
  - Privacy sanitization (regex redaction)
  - File linking (resolve file path from window title → files table)
  - SHA-256 deduplication
  - Background snapshot pruning (keep_minutes)
  - D-Bus API: org.anion.v1.Context
  - Graceful degradation if pyatspi unavailable
"""

import datetime as dt
import hashlib
import json
import os
import re
import time
import threading
from typing import List, Dict, Any, Optional

import gi
gi.require_version('GLib', '2.0')
from gi.repository import GLib

try:
    import pyatspi
    HAS_PYATSPI = True
except ImportError:
    HAS_PYATSPI = False

from pydbus import SessionBus
from pydbus.generic import signal

try:
    from anion_ct import EventLogger
    from aniond import load_policy_config
except ImportError as e:
    print(f"[anion-ctx] Failed to import Anion modules: {e}")
    EventLogger = None
    load_policy_config = lambda: {}

# ---------------------------------------------------------------------------
# Privacy sanitization regexes
# ---------------------------------------------------------------------------
_SANITIZE_PATTERNS = [
    (re.compile(r'[0-9a-fA-F]{32,}'), '[REDACTED_HEX]'),
    (re.compile(r'\b\d{16,}\b'), '[REDACTED_NUM]'),
    (re.compile(r'[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+'), '[REDACTED_EMAIL]'),
    (re.compile(r'\b\d{3}-\d{2}-\d{4}\b'), '[REDACTED_SSN]'),
    (re.compile(r'(?:token|key|secret|password|passwd|api_key)\s*[=:]\s*\S+', re.IGNORECASE), '[REDACTED_SECRET]'),
]

# ---------------------------------------------------------------------------
# File path heuristics for window titles
# ---------------------------------------------------------------------------
_TITLE_FILE_PATTERNS = [
    # "filename.ext - AppName" or "filename.ext — AppName"
    re.compile(r'^(.+?)\s*[-–—]\s*.+$'),
    # "/absolute/path - AppName"
    re.compile(r'^(/[^\s]+)\s*[-–—]'),
    # "~/relative/path - AppName"
    re.compile(r'^(~/[^\s]+)\s*[-–—]'),
]


def sanitize_text(text: str) -> str:
    """Apply privacy redaction regexes to captured text."""
    for pattern, replacement in _SANITIZE_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def extract_file_path_from_title(title: str) -> Optional[str]:
    """Try to extract a file path from a window title."""
    if not title:
        return None
    for pat in _TITLE_FILE_PATTERNS:
        m = pat.match(title)
        if m:
            candidate = m.group(1).strip()
            # Expand ~ and check if it looks like a path
            expanded = os.path.expanduser(candidate)
            if os.path.isfile(expanded):
                return os.path.abspath(expanded)
            # Try common editor patterns: "filename.ext" might be relative
            if '.' in candidate and not ' ' in candidate:
                # Could be just a basename; not enough to resolve
                pass
    return None


def resolve_linked_file_id(logger, file_path: str) -> Optional[int]:
    """Look up a file path in the files table and return its id."""
    if not logger or not file_path:
        return None
    try:
        with logger._lock:
            cur = logger._conn.cursor()
            cur.execute("SELECT id FROM files WHERE path = ?", (file_path,))
            row = cur.fetchone()
            return row[0] if row else None
    except Exception:
        return None


class AnionContextService:
    """
    <node>
      <interface name='org.anion.v1.Context'>
        <method name='GetRecentContexts'>
          <arg type='i' name='limit' direction='in'/>
          <arg type='s' name='since_ts' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='GetContextById'>
          <arg type='i' name='snapshot_id' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='AttachContextToIntent'>
          <arg type='s' name='intent_id' direction='in'/>
          <arg type='ai' name='snapshot_id_list' direction='in'/>
          <arg type='b' name='result' direction='out'/>
        </method>
        <method name='SearchContextual'>
          <arg type='s' name='query' direction='in'/>
          <arg type='i' name='limit' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='CreateSnapshot'>
          <arg type='s' name='reason' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <signal name='ContextSnapshotCreated'>
          <arg type='i' name='snapshot_id'/>
          <arg type='s' name='ts'/>
        </signal>
        <signal name='FocusChanged'>
          <arg type='s' name='old_app'/>
          <arg type='s' name='new_app'/>
          <arg type='s' name='ts'/>
        </signal>
      </interface>
    </node>
    """
    ContextSnapshotCreated = signal()
    FocusChanged = signal()

    def __init__(self, bus):
        if EventLogger:
            self.logger = EventLogger()
        else:
            self.logger = None

        self.config = load_policy_config().get("context", {}) if load_policy_config else {}
        self.enabled = self.config.get("enabled", True)
        self.snippet_max_chars = self.config.get("snippet_max_chars", 1024)
        self.min_interval_ms = self.config.get("min_interval_ms", 2000)
        self.keep_minutes = self.config.get("keep_minutes", 10080)
        self.sanitize_private = self.config.get("sanitize_private", True)
        self.excluded_apps = set(x.lower() for x in self.config.get("excluded_apps", []))
        self.excluded_titles = [p for p in self.config.get("excluded_window_titles", [])]
        self.active_app = ""
        self.active_app_title = ""
        self.bus = bus
        self.session_id = os.environ.get("WAYLAND_DISPLAY", os.environ.get("DISPLAY", "session-0"))

        # Per-app rate limiting: {app_name_lower: last_snapshot_epoch_ms}
        self._last_snapshot_ts: Dict[str, float] = {}
        # Last hash for per-window dedup
        self._last_hash_by_app: Dict[str, str] = {}

        # Phase 1 Hardening: Signal deduplication
        self._last_emitted_snapshot_id: Optional[int] = None

        # Phase 1 Hardening: Debounce layer for AT-SPI burst events
        self._debounce_interval_ms = 500
        self._debounce_timers: Dict[str, int] = {}  # app_key -> GLib source_id
        self._debounce_pending: Dict[str, tuple] = {}  # app_key -> (app_name, title, text, role)
        self._debounce_lock = threading.Lock()

        # Phase 1 Hardening: Fallback polling state
        self._fallback_polling = False
        self._fallback_timer_id: Optional[int] = None

        # Phase 1 Hardening: Registered AT-SPI listeners for cleanup
        self._registered_listeners: list = []

    # ── helpers ──

    def _iso_now(self) -> str:
        return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def _hash_text(self, text: str) -> str:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def _is_excluded(self, app_name: str, window_title: str) -> bool:
        if app_name.lower() in self.excluded_apps:
            return True
        for p in self.excluded_titles:
            if p.lower() in window_title.lower():
                return True
        return False

    def _is_rate_limited(self, app_name: str) -> bool:
        key = app_name.lower()
        now_ms = time.monotonic() * 1000
        last = self._last_snapshot_ts.get(key, 0)
        if (now_ms - last) < self.min_interval_ms:
            return True
        self._last_snapshot_ts[key] = now_ms
        return False

    # ── D-Bus methods ──

    def GetRecentContexts(self, limit: int, since_ts: str) -> str:
        if not self.logger:
            return "[]"
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            if since_ts:
                cur.execute(
                    "SELECT * FROM context_snapshots WHERE ts >= ? ORDER BY id DESC LIMIT ?",
                    (since_ts, limit),
                )
            else:
                cur.execute(
                    "SELECT * FROM context_snapshots ORDER BY id DESC LIMIT ?",
                    (limit,),
                )
            rows = [dict(r) for r in cur.fetchall()]
        return json.dumps(rows)

    def GetContextById(self, snapshot_id: int) -> str:
        if not self.logger:
            return "{}"
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT * FROM context_snapshots WHERE id = ?", (snapshot_id,))
            row = cur.fetchone()
        return json.dumps(dict(row)) if row else "{}"

    def AttachContextToIntent(self, intent_id: str, snapshot_id_list: List[int]) -> bool:
        if not self.logger:
            return False
        self.logger.log_event("system", "ctx.query_attached", {
            "intent_id": intent_id,
            "snapshot_ids": snapshot_id_list,
        })
        return True

    def SearchContextual(self, query: str, limit: int) -> str:
        if not self.logger:
            return "[]"
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            q = f"%{query}%"
            cur.execute(
                "SELECT * FROM context_snapshots WHERE focused_text_snippet LIKE ? OR active_window_title LIKE ? ORDER BY id DESC LIMIT ?",
                (q, q, limit),
            )
            rows = [dict(r) for r in cur.fetchall()]
        return json.dumps(rows)

    def CreateSnapshot(self, reason: str) -> str:
        """Trigger a manual snapshot of the current active context."""
        app = self.active_app or "System"
        title = self.active_app_title or "Manual Trigger"
        text = f"Manual snapshot requested: {reason}"
        self.record_snapshot(app, title, text, "manual")
        return json.dumps({"ok": True, "reason": reason})

    # ── Snapshot creation ──

    def record_snapshot_debounced(self, app_name: str, window_title: str, text: str, role: str):
        """Debounced entry point — coalesces rapid AT-SPI events per app."""
        if not self.enabled or not self.logger:
            return
        if self._is_excluded(app_name, window_title):
            return

        app_key = app_name.lower()
        with self._debounce_lock:
            self._debounce_pending[app_key] = (app_name, window_title, text, role)
            # Cancel any existing debounce timer for this app
            old_timer = self._debounce_timers.get(app_key)
            if old_timer is not None:
                GLib.source_remove(old_timer)
            # Schedule the actual snapshot after debounce interval
            timer_id = GLib.timeout_add(self._debounce_interval_ms, self._debounce_fire, app_key)
            self._debounce_timers[app_key] = timer_id

    def _debounce_fire(self, app_key: str) -> bool:
        """Called after debounce interval — fires the actual snapshot."""
        with self._debounce_lock:
            self._debounce_timers.pop(app_key, None)
            pending = self._debounce_pending.pop(app_key, None)
        if pending:
            self.record_snapshot(*pending)
        return False  # Don't repeat

    def record_snapshot(self, app_name: str, window_title: str, text: str, role: str):
        t0 = time.monotonic()
        if not self.enabled or not self.logger:
            return
        if self._is_excluded(app_name, window_title):
            return
        if self._is_rate_limited(app_name):
            return

        # Sanitize
        if self.sanitize_private:
            text = sanitize_text(text)

        text_hash = self._hash_text(text)

        # Per-app dedup (same app+hash = skip)
        app_key = app_name.lower()
        if self._last_hash_by_app.get(app_key) == text_hash:
            return
        self._last_hash_by_app[app_key] = text_hash

        snippet = text[: self.snippet_max_chars]
        ts = self._iso_now()

        # File linking
        file_path = extract_file_path_from_title(window_title)
        linked_file_id = resolve_linked_file_id(self.logger, file_path) if file_path else None

        meta = {}
        if file_path:
            meta["resolved_path"] = file_path

        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                """INSERT INTO context_snapshots(ts, session_id, source, active_app, active_window_title,
                   focused_role, focused_text_snippet, full_text_hash, full_text_path,
                   linked_file_id, metadata)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (ts, self.session_id, "atspi", app_name, window_title, role,
                 snippet, text_hash, file_path or "", linked_file_id,
                 json.dumps(meta)),
            )
            snapshot_id = cur.lastrowid
            self.logger._conn.commit()

        latency_ms = (time.monotonic() - t0) * 1000

        # Emit context.updated observability event
        self.logger.log_event("system", "context.updated", {
            "snapshot_id": snapshot_id,
            "ts": ts,
            "active_app": app_name,
            "latency_ms": round(latency_ms, 2),
        })

        self.logger.log_event("system", "ctx.snapshot_created", {
            "snapshot_id": snapshot_id,
            "ts": ts,
            "active_app": app_name,
            "snippet_hash": text_hash,
            "linked_file_id": linked_file_id,
        })

        # Signal deduplication: don't emit the same snapshot_id twice
        if self._last_emitted_snapshot_id != snapshot_id:
            self._last_emitted_snapshot_id = snapshot_id
            self.ContextSnapshotCreated(snapshot_id, ts)
            # Emit signal observability event
            self.logger.log_event("system", "context.signal_emitted", {
                "snapshot_id": snapshot_id,
                "signal": "ContextSnapshotCreated",
                "latency_ms": round(latency_ms, 2),
            })

    def handle_focus_change(self, app_name: str, window_title: str):
        if not self.enabled or not self.logger:
            return
        if app_name == self.active_app and window_title == self.active_app_title:
            return

        old_app = self.active_app
        old_title = self.active_app_title
        self.active_app = app_name
        self.active_app_title = window_title
        ts = self._iso_now()

        self.logger.log_event("system", "ctx.focus_changed", {
            "ts": ts,
            "old_app": old_app,
            "new_app": app_name,
            "old_title": old_title,
            "new_title": window_title,
        })
        self.FocusChanged(old_app, app_name, ts)

    # ── Background prune ──

    def prune_old_snapshots(self):
        """Delete snapshots older than keep_minutes. Returns count deleted."""
        if not self.logger:
            return 0
        cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=self.keep_minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT id FROM context_snapshots WHERE ts < ?", (cutoff,))
            old_ids = [r[0] for r in cur.fetchall()]
            if old_ids:
                cur.execute(f"DELETE FROM context_snapshots WHERE id IN ({','.join('?' * len(old_ids))})", old_ids)
                cur.execute(f"DELETE FROM context_index WHERE snapshot_id IN ({','.join('?' * len(old_ids))})", old_ids)
                self.logger._conn.commit()

        for sid in old_ids:
            self.logger.log_event("system", "ctx.snapshot_pruned", {
                "pruned_snapshot_id": sid,
                "reason": "retention_window",
            })
        return len(old_ids)

    def clear_all_snapshots(self):
        """Delete ALL snapshots. Returns count deleted."""
        if not self.logger:
            return 0
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT COUNT(*) FROM context_snapshots")
            count = cur.fetchone()[0]
            cur.execute("DELETE FROM context_snapshots")
            cur.execute("DELETE FROM context_index")
            self.logger._conn.commit()
        return count

    def prune_before(self, before_ts: str):
        """Delete snapshots before a specific timestamp. Returns count."""
        if not self.logger:
            return 0
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT id FROM context_snapshots WHERE ts < ?", (before_ts,))
            old_ids = [r[0] for r in cur.fetchall()]
            if old_ids:
                cur.execute(f"DELETE FROM context_snapshots WHERE id IN ({','.join('?' * len(old_ids))})", old_ids)
                cur.execute(f"DELETE FROM context_index WHERE snapshot_id IN ({','.join('?' * len(old_ids))})", old_ids)
                self.logger._conn.commit()
        return len(old_ids)


# ---------------------------------------------------------------------------
# AT-SPI2 event handlers
# ---------------------------------------------------------------------------
service_instance: Optional[AnionContextService] = None


def get_app_name(acc) -> str:
    try:
        app = acc.getApplication()
        return app.name if app else acc.name
    except Exception:
        return "Unknown"


def get_window_title(acc) -> str:
    try:
        curr = acc
        while curr:
            if curr.getRole() in (pyatspi.ROLE_WINDOW, pyatspi.ROLE_FRAME):
                return curr.name
            curr = curr.parent
        return "Unknown"
    except Exception:
        return "Unknown"


def _safe_get_text(acc, timeout_sec: float = 0.5) -> Optional[str]:
    """Get text from accessible with a timeout to avoid blocking."""
    result = [None]

    def _read():
        try:
            ti = acc.queryText()
            result[0] = ti.getText(0, -1)
        except (NotImplementedError, Exception):
            pass

    t = threading.Thread(target=_read, daemon=True)
    t.start()
    t.join(timeout=timeout_sec)
    if t.is_alive():
        # Timed out
        if service_instance and service_instance.logger:
            service_instance.logger.log_event("system", "ctx.error", {
                "op": "atspi_read_text",
                "message": f"AT-SPI2 getText timed out after {timeout_sec}s",
            })
        return None
    return result[0]


_TEXT_ROLES = frozenset({'text', 'document text', 'paragraph', 'terminal', 'document web',
                         'document spreadsheet', 'document presentation', 'entry',
                         'password text', 'spin button', 'combo box'})


def _handle_text_event(acc):
    """Common handler for any event where we might capture text."""
    if not service_instance:
        return
    app_name = get_app_name(acc)
    window_title = get_window_title(acc)
    role = acc.getRoleName()

    if role in _TEXT_ROLES and role != 'password text':
        text = _safe_get_text(acc)
        if text and text.strip():
            # Use debounced entry point for burst coalescing
            service_instance.record_snapshot_debounced(app_name, window_title, text, role)


def on_focus_changed(event):
    if not service_instance:
        return
    acc = event.source
    try:
        if event.type.startswith("object:state-changed:focused") and event.detail1:
            app_name = get_app_name(acc)
            window_title = get_window_title(acc)
            service_instance.handle_focus_change(app_name, window_title)
            _handle_text_event(acc)
    except Exception as e:
        print(f"[anion-ctx] Error handling focus event: {e}")


def on_text_changed(event):
    if not service_instance:
        return
    try:
        _handle_text_event(event.source)
    except Exception as e:
        print(f"[anion-ctx] Error handling text-changed: {e}")


def on_caret_moved(event):
    if not service_instance:
        return
    try:
        _handle_text_event(event.source)
    except Exception as e:
        print(f"[anion-ctx] Error handling caret-moved: {e}")


def on_selection_changed(event):
    if not service_instance:
        return
    try:
        _handle_text_event(event.source)
    except Exception as e:
        print(f"[anion-ctx] Error handling selection-changed: {e}")


# ---------------------------------------------------------------------------
# Fallback polling (when AT-SPI is unavailable or crashes)
# ---------------------------------------------------------------------------
import subprocess as _subproc

def _fallback_poll_tick() -> bool:
    """Fallback: capture active window title via xdotool when AT-SPI is unavailable."""
    if not service_instance or not service_instance.logger:
        return True
    try:
        result = _subproc.run(
            ["xdotool", "getactivewindow", "getwindowname"],
            capture_output=True, text=True, timeout=3,
        )
        title = (result.stdout or "").strip()
        if title:
            # Extract app name from title heuristically
            app_name = title.split(" - ")[-1].strip() if " - " in title else "Unknown"
            service_instance.handle_focus_change(app_name, title)
            # Record a minimal snapshot
            service_instance.record_snapshot(app_name, title, title, "fallback_poll")
    except FileNotFoundError:
        pass  # xdotool not installed — silent degrade
    except Exception as e:
        print(f"[anion-ctx] Fallback poll error: {e}")
    return True  # keep timer


def _start_fallback_polling(svc: 'AnionContextService'):
    """Switch to polling mode when AT-SPI is unavailable."""
    if svc._fallback_polling:
        return
    svc._fallback_polling = True
    svc._fallback_timer_id = GLib.timeout_add(5000, _fallback_poll_tick)
    if svc.logger:
        svc.logger.log_event("system", "context.fallback_polling", {
            "reason": "atspi_unavailable",
            "poll_interval_ms": 5000,
        })
    print("[anion-ctx] Switched to fallback polling mode (5s interval).")


# ---------------------------------------------------------------------------
# Background prune timer
# ---------------------------------------------------------------------------
def _prune_tick():
    """Called periodically by GLib to prune old snapshots."""
    if service_instance:
        try:
            n = service_instance.prune_old_snapshots()
            if n > 0:
                print(f"[anion-ctx] Pruned {n} old snapshot(s).")
        except Exception as e:
            print(f"[anion-ctx] Prune error: {e}")
    return True  # keep timer running


# ---------------------------------------------------------------------------
# Listener cleanup
# ---------------------------------------------------------------------------
def _cleanup_listeners(svc: 'AnionContextService'):
    """Deregister all AT-SPI listeners to prevent subscription leaks."""
    if not HAS_PYATSPI:
        return
    for handler, event_type in svc._registered_listeners:
        try:
            pyatspi.Registry.deregisterEventListener(handler, event_type)
        except Exception:
            pass
    svc._registered_listeners.clear()
    # Cancel any debounce timers
    with svc._debounce_lock:
        for timer_id in svc._debounce_timers.values():
            try:
                GLib.source_remove(timer_id)
            except Exception:
                pass
        svc._debounce_timers.clear()
        svc._debounce_pending.clear()
    # Cancel fallback timer
    if svc._fallback_timer_id is not None:
        try:
            GLib.source_remove(svc._fallback_timer_id)
        except Exception:
            pass
        svc._fallback_timer_id = None


def _register_listener(svc: 'AnionContextService', handler, event_type: str):
    """Register an AT-SPI listener and track it for cleanup."""
    pyatspi.Registry.registerEventListener(handler, event_type)
    svc._registered_listeners.append((handler, event_type))


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    global service_instance
    print("[anion-ctx] Starting...")

    sys_path = os.path.dirname(os.path.abspath(__file__))
    if sys_path not in os.sys.path:
        os.sys.path.insert(0, sys_path)

    bus = SessionBus()
    service_instance = AnionContextService(bus)
    bus.publish("org.anion.v1.Context", service_instance)

    print("[anion-ctx] D-Bus service org.anion.v1.Context started.")

    # Schedule background prune every 5 minutes (300000 ms)
    GLib.timeout_add(300_000, _prune_tick)

    if HAS_PYATSPI:
        try:
            _register_listener(service_instance, on_focus_changed, "object:state-changed:focused")
            _register_listener(service_instance, on_text_changed, "object:text-changed:insert")
            _register_listener(service_instance, on_text_changed, "object:text-changed:delete")
            _register_listener(service_instance, on_caret_moved, "object:text-caret-moved")
            _register_listener(service_instance, on_selection_changed, "object:text-selection-changed")
            print("[anion-ctx] Registered AT-SPI2 listeners (focus, text-changed, caret, selection).")

            loop = GLib.MainLoop()
            try:
                loop.run()
            except KeyboardInterrupt:
                print("[anion-ctx] Stopping...")
            finally:
                _cleanup_listeners(service_instance)
        except Exception as e:
            print(f"[anion-ctx] AT-SPI registration failed: {e}. Switching to fallback polling.")
            _start_fallback_polling(service_instance)
            loop = GLib.MainLoop()
            try:
                loop.run()
            except KeyboardInterrupt:
                print("[anion-ctx] Stopping...")
            finally:
                _cleanup_listeners(service_instance)
    else:
        print("[anion-ctx] WARNING: pyatspi not found. Using fallback polling.")
        _start_fallback_polling(service_instance)
        loop = GLib.MainLoop()
        try:
            loop.run()
        except KeyboardInterrupt:
            print("[anion-ctx] Stopping...")
        finally:
            _cleanup_listeners(service_instance)


if __name__ == "__main__":
    import sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    main()
