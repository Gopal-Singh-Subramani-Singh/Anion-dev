#!/usr/bin/env python3
"""
Anion Phase 8 Hardening: Recovery Foundations

Structured state capture and deterministic reconstruction for:
  - workspaces (active workspace + entities)
  - plans (recent plan state from coordinator)
  - context (recent event window)
  - actions (recent execution results)

This module captures *logical control-plane state*, not filesystem snapshots.
Filesystem-level rollback is handled by anion_snapshots.py.

Design rules:
  - All state is serialized to JSON and stored in recovery_checkpoints table
  - Bounded retention: max 50 checkpoints per scope, auto-pruned
  - All operations are idempotent and fail-safe
  - No imports from aniond.py (avoids circular deps)
"""

import datetime as dt
import json
import os
import sys
import time
import threading
from typing import Any, Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from anion_ct import EventLogger


def _iso_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ── Constants ──

VALID_SCOPES = {"workspace", "plan", "context", "action"}
MAX_CHECKPOINTS_PER_SCOPE = 50
DEFAULT_MAX_AGE_HOURS = 168  # 7 days
MAX_CONTEXT_EVENTS = 200  # Max events captured per context checkpoint
MAX_ACTIONS = 50  # Max actions captured per action checkpoint


class RecoveryEngine:
    """Core recovery operations for Anion control-plane state."""

    def __init__(self, logger: EventLogger):
        self.logger = logger
        self._lock = threading.Lock()

    # ── State Capture ──

    def capture_state(self, scope: str, metadata: Optional[Dict] = None) -> Dict:
        """Capture current state for a given scope.

        Args:
            scope: One of 'workspace', 'plan', 'context', 'action'
            metadata: Optional metadata to attach to checkpoint

        Returns:
            {ok, checkpoint_id, scope, created_at, size_bytes} or {ok: False, error}
        """
        if scope not in VALID_SCOPES:
            return {"ok": False, "error": f"Invalid scope: {scope}. Must be one of {VALID_SCOPES}"}

        try:
            # Capture scope-specific state
            if scope == "workspace":
                state_data = self._capture_workspace_state()
            elif scope == "plan":
                state_data = self._capture_plan_state()
            elif scope == "context":
                state_data = self._capture_context_state()
            elif scope == "action":
                state_data = self._capture_action_state()
            else:
                state_data = {}

            if not state_data:
                return {"ok": False, "error": f"No state data available for scope: {scope}"}

            now = _iso_now()
            data_json = json.dumps(state_data, default=str)
            size_bytes = len(data_json.encode("utf-8"))
            meta_json = json.dumps(metadata or {})

            with self._lock:
                with self.logger._lock:
                    cur = self.logger._conn.cursor()
                    cur.execute(
                        """INSERT INTO recovery_checkpoints
                           (scope, checkpoint_data, created_at, metadata, size_bytes)
                           VALUES (?,?,?,?,?)""",
                        (scope, data_json, now, meta_json, size_bytes)
                    )
                    checkpoint_id = cur.lastrowid
                    self.logger._conn.commit()

            # Prune old checkpoints
            self._prune_scope(scope)

            self.logger.log_event("system", "recovery.checkpoint_created", {
                "checkpoint_id": checkpoint_id,
                "scope": scope,
                "size_bytes": size_bytes,
                "items_captured": len(state_data) if isinstance(state_data, (list, dict)) else 1,
            })

            return {
                "ok": True,
                "checkpoint_id": checkpoint_id,
                "scope": scope,
                "created_at": now,
                "size_bytes": size_bytes,
            }

        except Exception as e:
            return {"ok": False, "error": f"Capture failed: {e}"}

    def _capture_workspace_state(self) -> Dict:
        """Capture active workspace + all active workspace metadata."""
        state = {"workspaces": [], "active_workspace_id": None}
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                # All active workspaces
                cur.execute(
                    "SELECT id, name, is_active, is_pinned, active_score, last_active_ts, status "
                    "FROM workspaces WHERE status='active' ORDER BY last_active_ts DESC LIMIT 20"
                )
                workspaces = []
                for row in cur.fetchall():
                    ws = dict(row)
                    ws_id = ws["id"]
                    # Get entities for each workspace
                    cur.execute(
                        "SELECT entity_id, entity_type, score, role, last_seen_ts "
                        "FROM workspace_entities WHERE workspace_id=? ORDER BY score DESC LIMIT 50",
                        (ws_id,)
                    )
                    ws["entities"] = [dict(r) for r in cur.fetchall()]
                    workspaces.append(ws)
                    if ws.get("is_active"):
                        state["active_workspace_id"] = ws_id

                state["workspaces"] = workspaces
                state["workspace_count"] = len(workspaces)
        except Exception:
            pass
        return state

    def _capture_plan_state(self) -> Dict:
        """Capture recent plan/goal state from coordinator and goals table."""
        state = {"goals": [], "coordinator_state": None}
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                # Recent goals (schema: title, description, status, priority, created_at)
                cur.execute(
                    "SELECT id, title, status, created_at "
                    "FROM goals ORDER BY created_at DESC LIMIT 10"
                )
                state["goals"] = [dict(r) for r in cur.fetchall()]

                # Latest coordinator state
                cur.execute(
                    "SELECT state_json, ts FROM coordinator_state ORDER BY ts DESC LIMIT 1"
                )
                row = cur.fetchone()
                if row:
                    state["coordinator_state"] = dict(row)

                # Recent goal steps
                cur.execute(
                    "SELECT goal_id, step_index, intent, action_type, status, result "
                    "FROM goal_steps ORDER BY id DESC LIMIT 30"
                )
                state["recent_steps"] = [dict(r) for r in cur.fetchall()]
        except Exception:
            pass
        return state

    def _capture_context_state(self) -> Dict:
        """Capture recent event window for context recovery."""
        state = {"events": [], "capture_window_minutes": 30}
        try:
            cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute(
                    "SELECT timestamp, source, event, metadata FROM events "
                    "WHERE timestamp >= ? ORDER BY timestamp DESC LIMIT ?",
                    (cutoff, MAX_CONTEXT_EVENTS)
                )
                state["events"] = [dict(r) for r in cur.fetchall()]
                state["event_count"] = len(state["events"])

                # Also capture latest context snapshots
                cur.execute(
                    "SELECT id, snapshot_type, data, ts FROM context_snapshots "
                    "ORDER BY ts DESC LIMIT 5"
                )
                state["context_snapshots"] = [dict(r) for r in cur.fetchall()]
        except Exception:
            pass
        return state

    def _capture_action_state(self) -> Dict:
        """Capture recent execution results and rollback info."""
        state = {"recent_actions": [], "recent_events": []}
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                # Recent exec events
                cur.execute(
                    "SELECT timestamp, source, event, metadata FROM events "
                    "WHERE event LIKE 'exec.%' OR event LIKE 'action.%' "
                    "ORDER BY timestamp DESC LIMIT ?",
                    (MAX_ACTIONS,)
                )
                state["recent_actions"] = [dict(r) for r in cur.fetchall()]
                state["action_count"] = len(state["recent_actions"])

                # Recent suggestion feedback
                cur.execute(
                    "SELECT suggestion_id, suggestion_type, action, feedback_ts "
                    "FROM suggestion_feedback ORDER BY feedback_ts DESC LIMIT 20"
                )
                state["recent_feedback"] = [dict(r) for r in cur.fetchall()]
        except Exception:
            pass
        return state

    # ── List Checkpoints ──

    def list_checkpoints(self, scope: Optional[str] = None, limit: int = 20) -> List[Dict]:
        """List available recovery checkpoints.

        Args:
            scope: Optional filter by scope
            limit: Max results (default 20)

        Returns:
            List of checkpoint metadata (without full data)
        """
        limit = max(1, min(limit, 100))
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                if scope and scope in VALID_SCOPES:
                    cur.execute(
                        "SELECT id, scope, created_at, size_bytes, metadata "
                        "FROM recovery_checkpoints WHERE scope=? "
                        "ORDER BY created_at DESC LIMIT ?",
                        (scope, limit)
                    )
                else:
                    cur.execute(
                        "SELECT id, scope, created_at, size_bytes, metadata "
                        "FROM recovery_checkpoints "
                        "ORDER BY created_at DESC LIMIT ?",
                        (limit,)
                    )
                return [dict(r) for r in cur.fetchall()]
        except Exception:
            return []

    # ── Get Checkpoint (full data) ──

    def get_checkpoint(self, checkpoint_id: int) -> Optional[Dict]:
        """Get a single checkpoint with full data."""
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute(
                    "SELECT * FROM recovery_checkpoints WHERE id=?",
                    (checkpoint_id,)
                )
                row = cur.fetchone()
                if row:
                    result = dict(row)
                    # Parse the JSON data
                    try:
                        result["checkpoint_data"] = json.loads(result["checkpoint_data"])
                    except (json.JSONDecodeError, TypeError):
                        pass
                    try:
                        result["metadata"] = json.loads(result["metadata"])
                    except (json.JSONDecodeError, TypeError):
                        pass
                    return result
                return None
        except Exception:
            return None

    # ── Restore Checkpoint ──

    def restore_checkpoint(self, checkpoint_id: int) -> Dict:
        """Restore state from a checkpoint via deterministic reconstruction.

        This applies the checkpoint's captured state back to the live system.
        Only workspaces and plans are restored; context and actions are read-only
        (they serve as audit trail, not restorable state).

        Args:
            checkpoint_id: ID of the checkpoint to restore

        Returns:
            {ok, checkpoint_id, scope, items_restored} or {ok: False, error}
        """
        checkpoint = self.get_checkpoint(checkpoint_id)
        if not checkpoint:
            return {"ok": False, "error": f"Checkpoint {checkpoint_id} not found"}

        scope = checkpoint["scope"]
        data = checkpoint.get("checkpoint_data", {})

        if not isinstance(data, dict):
            try:
                data = json.loads(data)
            except Exception:
                return {"ok": False, "error": "Checkpoint data is corrupt"}

        try:
            if scope == "workspace":
                result = self._restore_workspace_state(data)
            elif scope == "plan":
                result = self._restore_plan_state(data)
            elif scope == "context":
                # Context checkpoints are read-only audit trails
                result = {"items_restored": 0, "note": "Context checkpoints are read-only audit trails"}
            elif scope == "action":
                # Action checkpoints are read-only audit trails
                result = {"items_restored": 0, "note": "Action checkpoints are read-only audit trails"}
            else:
                return {"ok": False, "error": f"Unknown scope: {scope}"}

            self.logger.log_event("system", "recovery.restored", {
                "checkpoint_id": checkpoint_id,
                "scope": scope,
                "items_restored": result.get("items_restored", 0),
            })

            return {
                "ok": True,
                "checkpoint_id": checkpoint_id,
                "scope": scope,
                **result,
            }

        except Exception as e:
            return {"ok": False, "error": f"Restore failed: {e}"}

    def _restore_workspace_state(self, data: Dict) -> Dict:
        """Restore workspace state from checkpoint data."""
        items_restored = 0
        workspaces = data.get("workspaces", [])
        active_ws_id = data.get("active_workspace_id")

        with self._lock:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                now = _iso_now()

                for ws in workspaces:
                    ws_id = ws.get("id")
                    if not ws_id:
                        continue

                    # Check if workspace still exists
                    cur.execute("SELECT id FROM workspaces WHERE id=?", (ws_id,))
                    existing = cur.fetchone()

                    if existing:
                        # Restore metadata
                        cur.execute(
                            "UPDATE workspaces SET name=?, is_pinned=?, active_score=?, "
                            "status='active', updated_at=? WHERE id=?",
                            (ws.get("name", "Restored"), ws.get("is_pinned", 0),
                             ws.get("active_score", 1.0), now, ws_id)
                        )
                    else:
                        # Re-create workspace
                        cur.execute(
                            "INSERT INTO workspaces(id, name, created_at, updated_at, "
                            "last_active_ts, is_active, metadata, active_score, is_pinned, status, origin) "
                            "VALUES (?,?,?,?,?,0,'{}',?,?,?,'auto')",
                            (ws_id, ws.get("name", "Restored"), now, now, now,
                             ws.get("active_score", 1.0), ws.get("is_pinned", 0),
                             ws.get("status", "active"))
                        )

                    # Restore entities
                    for ent in ws.get("entities", []):
                        eid = ent.get("entity_id", "")
                        etype = ent.get("entity_type", "file")
                        score = ent.get("score", 1.0)
                        role = ent.get("role", "support_file")
                        if eid:
                            cur.execute(
                                """INSERT OR REPLACE INTO workspace_entities
                                   (workspace_id, entity_id, entity_type, added_at, score, role, last_seen_ts)
                                   VALUES (?,?,?,?,?,?,?)""",
                                (ws_id, eid, etype, now, score, role, now)
                            )

                    items_restored += 1

                # Restore active workspace
                if active_ws_id:
                    cur.execute("UPDATE workspaces SET is_active=0")
                    cur.execute("UPDATE workspaces SET is_active=1 WHERE id=?", (active_ws_id,))

                self.logger._conn.commit()

        return {"items_restored": items_restored, "active_workspace_id": active_ws_id}

    def _restore_plan_state(self, data: Dict) -> Dict:
        """Restore plan/goal state from checkpoint data."""
        items_restored = 0
        goals = data.get("goals", [])

        with self._lock:
            with self.logger._lock:
                cur = self.logger._conn.cursor()

                for goal in goals:
                    goal_id = goal.get("id")
                    if not goal_id:
                        continue

                    # Only restore non-completed goals
                    status = goal.get("status", "")
                    if status in ("done", "cancelled"):
                        continue

                    cur.execute("SELECT id FROM goals WHERE id=?", (goal_id,))
                    if cur.fetchone():
                        cur.execute(
                            "UPDATE goals SET status=? WHERE id=?",
                            (goal.get("status", "active"), goal_id)
                        )
                        items_restored += 1

                self.logger._conn.commit()

        return {"items_restored": items_restored}

    # ── Cleanup ──

    def cleanup_old(self, max_age_hours: int = DEFAULT_MAX_AGE_HOURS,
                    max_per_scope: int = MAX_CHECKPOINTS_PER_SCOPE) -> Dict:
        """Remove old checkpoints beyond retention limits.

        Args:
            max_age_hours: Delete checkpoints older than this
            max_per_scope: Keep at most this many per scope

        Returns:
            {deleted_by_age, deleted_by_count, total_deleted}
        """
        deleted_age = 0
        deleted_count = 0

        try:
            cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=max_age_hours)).strftime("%Y-%m-%dT%H:%M:%SZ")

            with self._lock:
                with self.logger._lock:
                    cur = self.logger._conn.cursor()

                    # Delete by age
                    cur.execute(
                        "DELETE FROM recovery_checkpoints WHERE created_at < ?",
                        (cutoff,)
                    )
                    deleted_age = cur.rowcount

                    # Delete by count per scope
                    for scope in VALID_SCOPES:
                        cur.execute(
                            "SELECT id FROM recovery_checkpoints WHERE scope=? "
                            "ORDER BY created_at DESC",
                            (scope,)
                        )
                        rows = cur.fetchall()
                        if len(rows) > max_per_scope:
                            excess_ids = [r["id"] for r in rows[max_per_scope:]]
                            if excess_ids:
                                placeholders = ",".join(["?"] * len(excess_ids))
                                cur.execute(
                                    f"DELETE FROM recovery_checkpoints WHERE id IN ({placeholders})",
                                    tuple(excess_ids)
                                )
                                deleted_count += cur.rowcount

                    self.logger._conn.commit()

            total = deleted_age + deleted_count
            if total > 0:
                self.logger.log_event("system", "recovery.cleanup", {
                    "deleted_by_age": deleted_age,
                    "deleted_by_count": deleted_count,
                    "total_deleted": total,
                })

            return {
                "deleted_by_age": deleted_age,
                "deleted_by_count": deleted_count,
                "total_deleted": total,
            }

        except Exception as e:
            return {"deleted_by_age": 0, "deleted_by_count": 0, "total_deleted": 0, "error": str(e)}

    def _prune_scope(self, scope: str):
        """Auto-prune a scope to MAX_CHECKPOINTS_PER_SCOPE."""
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute(
                    "SELECT id FROM recovery_checkpoints WHERE scope=? "
                    "ORDER BY created_at DESC",
                    (scope,)
                )
                rows = cur.fetchall()
                if len(rows) > MAX_CHECKPOINTS_PER_SCOPE:
                    excess_ids = [r["id"] for r in rows[MAX_CHECKPOINTS_PER_SCOPE:]]
                    if excess_ids:
                        placeholders = ",".join(["?"] * len(excess_ids))
                        cur.execute(
                            f"DELETE FROM recovery_checkpoints WHERE id IN ({placeholders})",
                            tuple(excess_ids)
                        )
                        self.logger._conn.commit()
        except Exception:
            pass

    # ── Status ──

    def get_status(self) -> Dict:
        """Return recovery system status."""
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute(
                    "SELECT scope, COUNT(*) as count, SUM(size_bytes) as total_bytes "
                    "FROM recovery_checkpoints GROUP BY scope"
                )
                scope_stats = {row["scope"]: {"count": row["count"], "total_bytes": row["total_bytes"]}
                               for row in cur.fetchall()}

                cur.execute("SELECT COUNT(*) FROM recovery_checkpoints")
                total = cur.fetchone()[0]

            return {
                "total_checkpoints": total,
                "max_per_scope": MAX_CHECKPOINTS_PER_SCOPE,
                "max_age_hours": DEFAULT_MAX_AGE_HOURS,
                "scopes": scope_stats,
            }
        except Exception:
            return {"total_checkpoints": 0, "scopes": {}}
