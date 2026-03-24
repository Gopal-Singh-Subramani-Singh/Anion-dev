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

    # ── Snapshot creation ──

    def record_snapshot(self, app_name: str, window_title: str, text: str, role: str):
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

        self.logger.log_event("system", "ctx.snapshot_created", {
            "snapshot_id": snapshot_id,
            "ts": ts,
            "active_app": app_name,
            "snippet_hash": text_hash,
            "linked_file_id": linked_file_id,
        })
        self.ContextSnapshotCreated(snapshot_id, ts)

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
            service_instance.record_snapshot(app_name, window_title, text, role)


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
            pyatspi.Registry.registerEventListener(on_focus_changed, "object:state-changed:focused")
            pyatspi.Registry.registerEventListener(on_text_changed, "object:text-changed:insert")
            pyatspi.Registry.registerEventListener(on_text_changed, "object:text-changed:delete")
            pyatspi.Registry.registerEventListener(on_caret_moved, "object:text-caret-moved")
            pyatspi.Registry.registerEventListener(on_selection_changed, "object:text-selection-changed")
            print("[anion-ctx] Registered AT-SPI2 listeners (focus, text-changed, caret, selection).")
            GLib.MainLoop().run()
        except Exception as e:
            print(f"[anion-ctx] Failed to start AT-SPI registry loop: {e}")
    else:
        print("[anion-ctx] WARNING: pyatspi not found. AT-SPI2 text capture is disabled.")
        GLib.MainLoop().run()


if __name__ == "__main__":
    import sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    main()
