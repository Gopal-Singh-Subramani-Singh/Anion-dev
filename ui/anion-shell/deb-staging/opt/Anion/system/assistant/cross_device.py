#!/usr/bin/env python3
"""
assistant/cross_device.py — Phase Cx: Cross-Device Continuity Activation

Transforms cross-device into seamless thread continuation.
Users should never think "my data synced" — they should think
"I'm still in the same work."

Data Model:
  ThreadDeviceState = {
      thread_id, device_id, last_active, files, actions, confidence
  }

Activation Triggers:
  1. Resume Same Thread — same thread, different device, recent
  2. Device Switch Resume — last session on another device
  3. Cross-Device Drift — same thread modified on multiple devices
  4. Idle Recovery — user returns after idle, last work on another device

Confidence System:
  confidence = thread_confidence + recency_weight + file_overlap + workspace_match
  suppress if < 0.65
"""

import json
import logging
import os
import sqlite3
import time
import uuid
from typing import Any

logger = logging.getLogger("anion-cross-device")

# ── Configurable thresholds ──

CROSS_DEVICE_CONFIDENCE_THRESHOLD = 0.65
RECENCY_WINDOW_SEC = 3600 * 2  # 2 hours default
CONFLICT_SIMILARITY_THRESHOLD = 0.5


# ── Device Identity ──

_cached_device_id: str | None = None


def get_device_id() -> str:
    """Get or create persistent UUID per machine.

    Cached in-process after first read to avoid repeated disk I/O.
    """
    global _cached_device_id
    if _cached_device_id is not None:
        return _cached_device_id

    path = os.path.expanduser("~/.config/anion/device_id")
    if os.path.exists(path):
        try:
            with open(path) as f:
                _cached_device_id = f.read().strip()
                return _cached_device_id
        except Exception:
            pass

    os.makedirs(os.path.dirname(path), exist_ok=True)
    device_id = str(uuid.uuid4())
    try:
        with open(path, "w") as f:
            f.write(device_id)
    except Exception:
        pass
    _cached_device_id = device_id
    return device_id


def resolve_device_name(device_id: str, devices_list: list[dict] = None) -> str:
    """Resolve a device_id to a human-friendly name.

    Uses the registered device list (from DeviceEngine) if available.
    Falls back to role-based names ("laptop", "desktop", "server")
    or a truncated ID.

    Rule: Never expose raw UUIDs to users.
    """
    if devices_list:
        for d in devices_list:
            did = d.get("device_id", "")
            if did == device_id:
                name = d.get("device_name", "")
                role = d.get("device_role", "")
                if name:
                    return name
                if role:
                    return f"your {role}"

    # Fallback: truncated
    if device_id and len(device_id) > 8:
        return f"device-{device_id[:6]}"
    return "another device"


# ── Cross-Device Engine ──

class CrossDeviceEngine:
    """Cross-device thread continuity engine.

    Tracks which threads have been active on which devices,
    detects resume opportunities and divergent work,
    and produces user-facing suggestions.

    Usage:
        engine = CrossDeviceEngine(conn)
        engine.record_thread_activity(thread_id, context)
        resume = engine.detect_cross_device_resume(context)
    """

    def __init__(self, conn: sqlite3.Connection, devices_list: list[dict] = None):
        self._conn = conn
        self._devices_list = devices_list or []
        self.device_id = get_device_id()
        self._schema_ensured = False
        self._ensure_schema()

    def _ensure_schema(self):
        if not self._conn or self._schema_ensured:
            return
        try:
            with self._conn:
                self._conn.execute("""
                CREATE TABLE IF NOT EXISTS cross_device_activity (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    thread_id TEXT,
                    device_id TEXT,
                    last_active REAL,
                    files TEXT,
                    actions TEXT,
                    confidence REAL,
                    workspace TEXT DEFAULT '',
                    UNIQUE(thread_id, device_id)
                )
                """)
                self._conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_cda_thread ON cross_device_activity(thread_id)
                """)
                self._conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_cda_device ON cross_device_activity(device_id)
                """)
                self._conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_cda_active ON cross_device_activity(last_active)
                """)
            self._schema_ensured = True
        except Exception as e:
            logger.debug("Schema ensure failed: %s", e)

    # ── Core Recording ──

    def record_thread_activity(self, thread_id: str, context: dict[str, Any]):
        """Log activity for this device on the given thread.

        Called on: thread activity, session end, periodic sync.
        """
        if not self._conn:
            return

        now = time.time()
        files = context.get("files", [])
        actions = context.get("actions", [])
        confidence = context.get("confidence", 1.0)
        workspace = context.get("workspace", "")

        try:
            with self._conn:
                self._conn.execute("""
                    INSERT INTO cross_device_activity
                        (thread_id, device_id, last_active, files, actions, confidence, workspace)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(thread_id, device_id) DO UPDATE SET
                        last_active = excluded.last_active,
                        files = excluded.files,
                        actions = excluded.actions,
                        confidence = excluded.confidence,
                        workspace = excluded.workspace
                """, (
                    thread_id, self.device_id, now,
                    json.dumps(files), json.dumps(actions),
                    confidence, workspace,
                ))
        except Exception as e:
            logger.debug("record_thread_activity failed: %s", e)

    # ── Query ──

    def get_thread_activity(self, thread_id: str) -> list[dict]:
        """Return activity across devices for a given thread."""
        if not self._conn:
            return []
        try:
            cur = self._conn.cursor()
            cur.execute(
                "SELECT thread_id, device_id, last_active, files, actions, confidence, workspace "
                "FROM cross_device_activity WHERE thread_id = ? ORDER BY last_active DESC",
                (thread_id,)
            )
            rows = cur.fetchall()
            result = []
            for r in rows:
                result.append({
                    "thread_id": r[0],
                    "device_id": r[1],
                    "last_active": r[2],
                    "files": json.loads(r[3]) if r[3] else [],
                    "actions": json.loads(r[4]) if r[4] else [],
                    "confidence": r[5],
                    "workspace": r[6] if len(r) > 6 else "",
                    "device_name": resolve_device_name(r[1], self._devices_list),
                })
            return result
        except Exception as e:
            logger.debug("get_thread_activity failed: %s", e)
            return []

    def get_latest_cross_device_thread(self) -> dict | None:
        """Get the most recently active thread across ALL devices.

        Used by the launcher "continue" command.
        """
        if not self._conn:
            return None
        try:
            cur = self._conn.cursor()
            cur.execute(
                "SELECT thread_id, device_id, last_active, files, actions, confidence, workspace "
                "FROM cross_device_activity ORDER BY last_active DESC LIMIT 1"
            )
            row = cur.fetchone()
            if row:
                return {
                    "thread_id": row[0],
                    "device_id": row[1],
                    "last_active": row[2],
                    "files": json.loads(row[3]) if row[3] else [],
                    "actions": json.loads(row[4]) if row[4] else [],
                    "confidence": row[5],
                    "workspace": row[6] if len(row) > 6 else "",
                    "device_name": resolve_device_name(row[1], self._devices_list),
                }
        except Exception:
            pass
        return None

    # ── Trigger 1+2: Resume Detection ──

    def detect_cross_device_resume(self, context: dict[str, Any]) -> dict | None:
        """Detect if user is continuing work from another device.

        Covers Trigger 1 (Resume Same Thread) and Trigger 2 (Device Switch Resume).
        """
        thread_id = context.get("thread_id")
        if not thread_id:
            return None

        activities = self.get_thread_activity(thread_id)
        if not activities:
            return None

        # Filter for other devices
        other_device_acts = [act for act in activities if act["device_id"] != self.device_id]
        if not other_device_acts:
            return None

        latest_other = other_device_acts[0]
        now = time.time()

        # Recency check
        time_diff = now - latest_other["last_active"]
        if time_diff > RECENCY_WINDOW_SEC:
            return None

        # Confidence gate
        confidence = self._compute_confidence(context, latest_other, time_diff)
        if confidence < CROSS_DEVICE_CONFIDENCE_THRESHOLD:
            return None

        time_ago_str = self._format_time_ago(time_diff)
        device_name = latest_other.get("device_name", "another device")

        return {
            "type": "resume",
            "thread": thread_id,
            "device": device_name,
            "time_ago": time_ago_str,
            "files": latest_other["files"],
            "action": "continue",
            "confidence": confidence,
            "message": f"You were working on this on your {device_name} {time_ago_str} ago — continue here?",
        }

    # ── Trigger 3: Conflict Detection ──

    def detect_cross_device_conflict(self, thread_id: str) -> dict | None:
        """Detect divergent work across devices.

        DO NOT merge automatically. Surface to user with compare data.
        """
        activities = self.get_thread_activity(thread_id)
        if len(activities) < 2:
            return None

        local_act = next((a for a in activities if a["device_id"] == self.device_id), None)
        other_act = next((a for a in activities if a["device_id"] != self.device_id), None)

        if not local_act or not other_act:
            return None

        local_files = set(local_act["files"])
        other_files = set(other_act["files"])

        if not local_files and not other_files:
            return None

        total = len(local_files | other_files)
        if total == 0:
            return None

        overlap = len(local_files & other_files)
        similarity = overlap / total

        if similarity < CONFLICT_SIMILARITY_THRESHOLD:
            other_name = other_act.get("device_name", "another device")
            return {
                "type": "conflict",
                "thread_id": thread_id,
                "local_device": "this device",
                "other_device": other_name,
                "local_files": sorted(local_files),
                "other_files": sorted(other_files),
                "shared_files": sorted(local_files & other_files),
                "local_time": local_act["last_active"],
                "other_time": other_act["last_active"],
                "message": "Work on this thread diverged across devices — review changes?",
                "formatted_compare": self._format_compare(local_files, other_files, other_name),
            }

        return None

    # ── Trigger 4: Idle Recovery ──

    def detect_idle_recovery(self, context: dict[str, Any]) -> dict | None:
        """Detect if user returns after idle and last work was on another device.

        Condition: session is young (<5 min), idle_recovery flag, and
        the most recent cross-device activity is recent.
        """
        session_min = context.get("session_duration_minutes", 0)
        if session_min > 10:
            return None

        if not self._conn:
            return None

        try:
            cur = self._conn.cursor()
            cur.execute(
                "SELECT thread_id, device_id, last_active, files, confidence, workspace "
                "FROM cross_device_activity "
                "WHERE device_id != ? "
                "ORDER BY last_active DESC LIMIT 1",
                (self.device_id,)
            )
            row = cur.fetchone()
            if not row:
                return None

            time_diff = time.time() - row[2]
            if time_diff > RECENCY_WINDOW_SEC * 2:  # 4h window for idle recovery
                return None

            # Need decent confidence
            if row[4] < 0.5:
                return None

            device_name = resolve_device_name(row[1], self._devices_list)
            time_ago_str = self._format_time_ago(time_diff)
            files = json.loads(row[3]) if row[3] else []

            return {
                "type": "idle_recovery",
                "thread_id": row[0],
                "device": device_name,
                "time_ago": time_ago_str,
                "files": files,
                "confidence": row[4],
                "message": f"You were working on this earlier from your {device_name}.",
            }
        except Exception:
            return None

    # ── Suggestion Builder ──

    def build_cross_device_suggestion(self, thread: dict, activity: dict) -> dict:
        """Produce user-facing suggestion chip."""
        device_name = activity.get("device", activity.get("device_name", "another device"))
        thread_name = thread.get("thread_name", thread.get("thread", "this thread"))
        confidence = activity.get("confidence", 0.7)
        files = activity.get("files", [])

        file_names = [os.path.basename(f) for f in files[:2]] if files else []
        label = f"Continue {thread_name} (from {device_name})"

        return {
            "label": label,
            "confidence": confidence,
            "type": "cross_device_resume",
            "files": file_names,
            "payload": f"Continue {thread_name}",
        }

    # ── Ambient Bar Label ──

    def build_ambient_label(self, thread_ctx: dict) -> str | None:
        """Build cross-device ambient bar label if applicable.

        Format: anion · workspace · thread-name · ↔ device
        Rules: only if high confidence, no clutter, no raw device IDs.
        """
        thread_id = thread_ctx.get("thread_id", "")
        if not thread_id:
            return None

        activities = self.get_thread_activity(thread_id)
        if not activities:
            return None

        other_acts = [a for a in activities if a["device_id"] != self.device_id]
        if not other_acts:
            return None

        latest = other_acts[0]
        time_diff = time.time() - latest["last_active"]

        # Only show if recent and confident
        if time_diff > RECENCY_WINDOW_SEC:
            return None
        if latest.get("confidence", 0) < CROSS_DEVICE_CONFIDENCE_THRESHOLD:
            return None

        ws = thread_ctx.get("workspace", "workspace")
        thread_name = thread_ctx.get("thread_name", "work")
        device_name = latest.get("device_name", "device")

        return f"anion · {ws} · {thread_name} · ↔ {device_name}"

    # ── Internal Helpers ──

    def _compute_confidence(
        self, context: dict, other_activity: dict, time_diff: float
    ) -> float:
        """Compute cross-device confidence score.

        confidence = thread_confidence + recency_weight + file_overlap + workspace_match
        """
        thread_confidence = context.get("confidence", 0.5)

        # Recency: 0→0.2 linearly decaying
        recency_weight = max(0, 1 - (time_diff / RECENCY_WINDOW_SEC)) * 0.2

        # File overlap: 0.2 if there are files
        file_overlap = 0.2 if other_activity.get("files") else 0.0

        # Workspace match: 0.1 if same workspace
        workspace_match = 0.0
        ctx_ws = context.get("workspace", "")
        other_ws = other_activity.get("workspace", "")
        if ctx_ws and other_ws and ctx_ws == other_ws:
            workspace_match = 0.15
        elif ctx_ws:
            workspace_match = 0.1

        return thread_confidence + recency_weight + file_overlap + workspace_match

    @staticmethod
    def _format_time_ago(seconds: float) -> str:
        """Format seconds into human-readable relative time."""
        if seconds < 60:
            return "just now"
        elif seconds < 3600:
            return f"{int(seconds / 60)}m"
        elif seconds < 86400:
            return f"{int(seconds / 3600)}h"
        else:
            return f"{int(seconds / 86400)}d"

    @staticmethod
    def _format_compare(local_files: set, other_files: set, other_name: str) -> str:
        """Format a file comparison view for conflict display."""
        lines = []
        only_local = local_files - other_files
        only_other = other_files - local_files
        shared = local_files & other_files

        if shared:
            lines.append(f"Shared: {', '.join(sorted(shared))}")
        if only_local:
            lines.append(f"Only here: {', '.join(sorted(only_local))}")
        if only_other:
            lines.append(f"Only on {other_name}: {', '.join(sorted(only_other))}")

        return "\n".join(lines)

    # ── Cross-Device Context for Prompt Builder ──

    def get_cross_device_prompt_context(self, thread_id: str) -> str | None:
        """Build a compact cross-device context block for the prompt builder.

        Returns a single line like:
          "Thread also active on laptop 14m ago (user.py, auth_tests.py)"
        """
        if not thread_id:
            return None

        activities = self.get_thread_activity(thread_id)
        other_acts = [a for a in activities if a["device_id"] != self.device_id]
        if not other_acts:
            return None

        latest = other_acts[0]
        time_diff = time.time() - latest["last_active"]
        if time_diff > RECENCY_WINDOW_SEC:
            return None

        device_name = latest.get("device_name", "another device")
        time_ago = self._format_time_ago(time_diff)
        files = latest.get("files", [])
        file_names = [os.path.basename(f) for f in files[:3]]
        file_str = f" ({', '.join(file_names)})" if file_names else ""

        return f"Thread also active on {device_name} {time_ago} ago{file_str}"

    # ── Cross-Device Data Plane (Tier 1, Step 6) ──
    # The detectors above only *observe* divergence. These two methods are the
    # actual state transfer: export this device's thread state to ship to a
    # peer, and apply a peer's state into the local table with a last-writer-
    # wins merge (the cheap, honest default; CRDT is a deferred Tier-3 choice).

    def export_state_items(self) -> list[dict[str, Any]]:
        """This device's thread-activity rows, ready to ship to a peer."""
        if not self._conn:
            return []
        try:
            cur = self._conn.cursor()
            cur.execute(
                "SELECT thread_id, device_id, last_active, files, actions, confidence, workspace "
                "FROM cross_device_activity WHERE device_id = ?",
                (self.device_id,),
            )
            return [
                {
                    "thread_id": r[0], "device_id": r[1], "last_active": r[2],
                    "files": json.loads(r[3]) if r[3] else [],
                    "actions": json.loads(r[4]) if r[4] else [],
                    "confidence": r[5], "workspace": r[6] if len(r) > 6 else "",
                }
                for r in cur.fetchall()
            ]
        except Exception as e:
            logger.debug("export_state_items failed: %s", e)
            return []

    def apply_state_items(self, items: list[dict[str, Any]]) -> dict[str, int]:
        """Apply peer state via last-writer-wins on (thread_id, device_id).

        A newer local row is never clobbered by a staler incoming one.
        Returns ``{"applied": n, "skipped": m}``.
        """
        applied = skipped = 0
        if not self._conn or not items:
            return {"applied": 0, "skipped": 0}
        for it in items:
            tid = it.get("thread_id")
            did = it.get("device_id")
            if not tid or not did:
                skipped += 1
                continue
            try:
                last_active = float(it.get("last_active", 0) or 0)
                cur = self._conn.cursor()
                row = cur.execute(
                    "SELECT last_active FROM cross_device_activity "
                    "WHERE thread_id=? AND device_id=?",
                    (tid, did),
                ).fetchone()
                if row is not None and float(row[0] or 0) >= last_active:
                    skipped += 1               # local copy is newer or equal — keep it
                    continue
                with self._conn:
                    self._conn.execute(
                        """INSERT INTO cross_device_activity
                               (thread_id, device_id, last_active, files, actions, confidence, workspace)
                           VALUES (?,?,?,?,?,?,?)
                           ON CONFLICT(thread_id, device_id) DO UPDATE SET
                               last_active=excluded.last_active,
                               files=excluded.files,
                               actions=excluded.actions,
                               confidence=excluded.confidence,
                               workspace=excluded.workspace""",
                        (
                            tid, did, last_active,
                            json.dumps(it.get("files", [])),
                            json.dumps(it.get("actions", [])),
                            float(it.get("confidence", 1.0) or 0),
                            it.get("workspace", "") or "",
                        ),
                    )
                applied += 1
            except Exception as e:
                logger.debug("apply_state_items row failed: %s", e)
                skipped += 1
        return {"applied": applied, "skipped": skipped}


# ── Module-level convenience functions ──
# These avoid reinstantiating engine per call by accepting a pre-built engine.

def record_thread_activity(
    thread_id: str, context: dict[str, Any], conn: sqlite3.Connection
):
    engine = CrossDeviceEngine(conn)
    engine.record_thread_activity(thread_id, context)


def get_thread_activity(thread_id: str, conn: sqlite3.Connection) -> list[dict]:
    engine = CrossDeviceEngine(conn)
    return engine.get_thread_activity(thread_id)


def detect_cross_device_resume(
    context: dict[str, Any], conn: sqlite3.Connection
) -> dict | None:
    engine = CrossDeviceEngine(conn)
    return engine.detect_cross_device_resume(context)


def detect_cross_device_conflict(
    thread_id: str, conn: sqlite3.Connection
) -> dict | None:
    engine = CrossDeviceEngine(conn)
    return engine.detect_cross_device_conflict(thread_id)


def build_cross_device_suggestion(thread: dict, activity: dict) -> dict:
    engine = CrossDeviceEngine(None)
    return engine.build_cross_device_suggestion(thread, activity)
