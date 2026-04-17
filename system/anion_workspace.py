#!/usr/bin/env python3
"""
Anion Phase 5.1: Workspace Intelligence Refinement Service

Adds stability logic (confidence, cooldowns, pinning) and 
entity scoring (roles, decay) to the auto-clustering engine.
"""

import collections
import datetime as dt
import json
import os
import sqlite3
import subprocess
import sys
import time
import threading
from typing import Dict, List, Optional

import gi
gi.require_version('GLib', '2.0')
from gi.repository import GLib

from pydbus import SessionBus
from pydbus.generic import signal

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from system.anion_ct import EventLogger
from system.anion_graph import GraphEngine


def _iso_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _hours_ago(hours: int) -> str:
    ts = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours)
    return ts.strftime("%Y-%m-%dT%H:%M:%SZ")


class WorkspaceEngine:
    """Core workspace operations on the shared SQLite database."""

    # Phase 1 Hardening: Performance safeguards
    MAX_FILES_PER_CYCLE = 500
    DETECTION_TIMEOUT_SEC = 10.0

    # Phase 1 Hardening: Noise filter — ignore system/temp/hidden paths
    _NOISE_PREFIXES = ('/tmp', '/proc', '/sys', '/dev', '/run', '/snap', '/var/tmp')
    _NOISE_SEGMENTS = {'.cache', '.local', '.config', '__pycache__', 'node_modules', '.git'}

    def __init__(self, logger: EventLogger, graph: GraphEngine):
        self.logger = logger
        self.graph = graph
        self._detect_cache_ts: float = 0
        self._detect_cache_ttl: float = 30.0  # seconds
        
        # Config behavior
        self.switch_threshold = 2.0
        self.switch_cooldown_seconds = 300  # 5 minutes
        self.edge_decay_rate = 0.95

        # Phase 1 Hardening: Background detection lock
        self._detect_lock = threading.Lock()

        # Phase 1 Hardening: origin column migration
        self._migrate_origin_column()

    # ── Schema Migration ──

    def _migrate_origin_column(self):
        """Add origin column to workspaces if it doesn't exist."""
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute("ALTER TABLE workspaces ADD COLUMN origin TEXT DEFAULT 'user'")
                self.logger._conn.commit()
        except sqlite3.OperationalError:
            pass  # Column already exists

    # ── Noise Filtering ──

    def _is_noise_path(self, path: str) -> bool:
        """Return True if a file path looks like system noise (not real user work)."""
        if not path:
            return True
        for prefix in self._NOISE_PREFIXES:
            if path.startswith(prefix):
                return True
        parts = path.split('/')
        for seg in parts:
            if seg in self._NOISE_SEGMENTS:
                return True
            # Dotfiles at top level (e.g. ~/.bashrc) are noise for workspace grouping
            if seg.startswith('.') and len(seg) > 1 and '/' not in seg:
                # Allow dotfiles inside user project directories
                pass
        return False

    # ── CRUD ──

    def create_workspace(self, name: str, seed_entities: List[Dict[str, str]] = None,
                         origin: str = 'user') -> Dict:
        now = _iso_now()
        origin = origin if origin in ('user', 'auto') else 'user'
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                """INSERT INTO workspaces(name, created_at, updated_at, last_active_ts, is_active, metadata, active_score, is_pinned, status, origin)
                   VALUES (?,?,?,?,0,'{}',0.0,0,'active',?)""",
                (name, now, now, now, origin)
            )
            ws_id = cur.lastrowid
            if seed_entities:
                for ent in seed_entities:
                    eid = ent.get("entity_id", "")
                    etype = ent.get("entity_type", "file")
                    score = ent.get("score", 1.0)
                    if eid:
                        cur.execute(
                            """INSERT OR IGNORE INTO workspace_entities(workspace_id, entity_id, entity_type, added_at, score, role, last_seen_ts)
                               VALUES (?,?,?,?,?,?,?)""",
                            (ws_id, eid, etype, now, score, 'support_file', now)
                        )
            self.logger._conn.commit()

        event_name = "workspace.auto_created" if origin == 'auto' else "workspace.created"
        self.logger.log_event("system", event_name, {
            "workspace_id": ws_id,
            "name": name,
            "origin": origin,
            "entity_count": len(seed_entities or []),
            "reasoning": f"Auto-detected cluster of {len(seed_entities or [])} co-occurring entities" if origin == 'auto' else "User-created workspace",
        })
        return {"id": ws_id, "name": name, "created_at": now, "origin": origin, "entities": seed_entities or []}

    def list_workspaces(self) -> List[Dict]:
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT * FROM workspaces WHERE status='active' ORDER BY last_active_ts DESC")
            return [dict(r) for r in cur.fetchall()]

    def get_workspace(self, ws_id: int) -> Dict:
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT * FROM workspaces WHERE id=?", (ws_id,))
            row = cur.fetchone()
            if not row:
                return {}
            ws = dict(row)
            cur.execute("SELECT entity_id, entity_type, score, role, last_seen_ts FROM workspace_entities WHERE workspace_id=? ORDER BY score DESC", (ws_id,))
            ws["entities"] = [dict(r) for r in cur.fetchall()]
            return ws

    def get_active_workspace(self) -> Dict:
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT * FROM workspaces WHERE is_active=1 LIMIT 1")
            row = cur.fetchone()
            if not row:
                return {}
            ws = dict(row)
            cur.execute("SELECT entity_id, entity_type, score, role, last_seen_ts FROM workspace_entities WHERE workspace_id=? ORDER BY score DESC", (ws["id"],))
            ws["entities"] = [dict(r) for r in cur.fetchall()]
            return ws

    def rename_workspace(self, ws_id: int, name: str) -> bool:
        now = _iso_now()
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("UPDATE workspaces SET name=?, updated_at=? WHERE id=?", (name, now, ws_id))
            ok = cur.rowcount > 0
            self.logger._conn.commit()
        if ok:
            self.logger.log_event("system", "workspace.updated", {"workspace_id": ws_id, "name": name})
        return ok

    def add_to_workspace(self, ws_id: int, entity_id: str, entity_type: str, score: float = 1.0) -> bool:
        now = _iso_now()
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            try:
                cur.execute(
                    """INSERT INTO workspace_entities(workspace_id, entity_id, entity_type, added_at, score, role, last_seen_ts)
                       VALUES (?,?,?,?,?,?,?)
                       ON CONFLICT(workspace_id, entity_id, entity_type) DO UPDATE SET
                       score=score+?, last_seen_ts=?""",
                    (ws_id, entity_id, entity_type, now, score, 'support_file', now, score, now)
                )
                self._update_roles(cur, ws_id)
                cur.execute("UPDATE workspaces SET updated_at=? WHERE id=?", (now, ws_id))
                self.logger._conn.commit()
                return True
            except Exception as e:
                print(f"[anion-workspace] AddToWorkspace error: {e}")
                return False

    def remove_from_workspace(self, ws_id: int, entity_id: str, entity_type: str) -> bool:
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("DELETE FROM workspace_entities WHERE workspace_id=? AND entity_id=? AND entity_type=?", (ws_id, entity_id, entity_type))
            ok = cur.rowcount > 0
            self._update_roles(cur, ws_id)
            self.logger._conn.commit()
            return ok

    def pin_workspace(self, ws_id: int) -> bool:
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("UPDATE workspaces SET is_pinned=0")  # Only one pinned at a time
            cur.execute("UPDATE workspaces SET is_pinned=1 WHERE id=?", (ws_id,))
            ok = cur.rowcount > 0
            self.logger._conn.commit()
        if ok:
            self.logger.log_event("system", "workspace.pinned", {"workspace_id": ws_id})
            # Pinning implies activating
            self.activate_workspace(ws_id, force=True)
        return ok

    def unpin_workspace(self) -> bool:
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("UPDATE workspaces SET is_pinned=0")
            ok = cur.rowcount > 0
            self.logger._conn.commit()
        return ok

    def merge_workspaces(self, ws1: int, ws2: int) -> Dict:
        """Merge ws2 into ws1."""
        now = _iso_now()
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            
            # Transfer all entities from ws2 -> ws1
            cur.execute("SELECT entity_id, entity_type, score, last_seen_ts FROM workspace_entities WHERE workspace_id=?", (ws2,))
            entities = cur.fetchall()
            
            for row in entities:
                eid, etype, score, ts = row
                cur.execute(
                    """INSERT INTO workspace_entities(workspace_id, entity_id, entity_type, added_at, score, role, last_seen_ts)
                       VALUES (?,?,?,?,?,?,?)
                       ON CONFLICT(workspace_id, entity_id, entity_type) DO UPDATE SET
                       score=score+?, last_seen_ts=?""",
                    (ws1, eid, etype, now, score, 'support_file', ts, score, ts)
                )
                
            # Transfer activity history
            cur.execute("UPDATE workspace_activity SET workspace_id=? WHERE workspace_id=?", (ws1, ws2))
            
            # Archive ws2
            cur.execute("UPDATE workspaces SET status='archived', is_active=0, updated_at=? WHERE id=?", (now, ws2))
            
            self._update_roles(cur, ws1)
            self.logger._conn.commit()
        
        self.logger.log_event("system", "workspace.merged", {"target_id": ws1, "source_id": ws2})
        return self.get_workspace(ws1)

    def log_activity(self, ws_id: int, event_type: str, entity_id: str):
        now = _iso_now()
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("INSERT INTO workspace_activity(workspace_id, event_type, entity_id, ts) VALUES (?,?,?,?)",
                        (ws_id, event_type, entity_id, now))
            self.logger._conn.commit()

    def get_workspace_history(self, ws_id: int, limit: int = 50) -> List[Dict]:
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT event_type, entity_id, ts FROM workspace_activity WHERE workspace_id=? ORDER BY ts DESC LIMIT ?", (ws_id, limit))
            return [dict(r) for r in cur.fetchall()]

    # ── Internal Logic ──

    def _update_roles(self, cur, ws_id: int):
        """Top 5 scoring files are primary_file, others are support_file."""
        cur.execute("UPDATE workspace_entities SET role='support_file' WHERE workspace_id=?", (ws_id,))
        cur.execute("SELECT id FROM workspace_entities WHERE workspace_id=? AND entity_type='file' ORDER BY score DESC LIMIT 5", (ws_id,))
        top_ids = [r[0] for r in cur.fetchall()]
        if top_ids:
            qs = ",".join(["?"] * len(top_ids))
            cur.execute(f"UPDATE workspace_entities SET role='primary_file' WHERE id IN ({qs})", tuple(top_ids))

    def activate_workspace(self, ws_id: int, force: bool = False) -> bool:
        now = _iso_now()
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            
            # Check pinned state
            cur.execute("SELECT id FROM workspaces WHERE is_pinned=1 AND is_active=1")
            pinned = cur.fetchone()
            if not force and pinned and pinned[0] != ws_id:
                # Cannot automatically activate over a pinned workspace
                return False

            # Check cooldown unless forced
            cur.execute("SELECT last_active_ts FROM workspaces WHERE is_active=1")
            active_row = cur.fetchone()
            if not force and active_row:
                last_active = active_row[0]
                try:
                    last_ts = dt.datetime.strptime(last_active, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc).timestamp()
                    if time.time() - last_ts < self.switch_cooldown_seconds:
                        return False # Cooldown active
                except Exception:
                    pass

            cur.execute("UPDATE workspaces SET is_active=0")
            cur.execute("UPDATE workspaces SET is_active=1, last_active_ts=?, updated_at=? WHERE id=?",
                       (now, now, ws_id))
            ok = cur.rowcount > 0
            self.logger._conn.commit()
            
        if ok:
            self.logger.log_event("system", "workspace.activated", {"workspace_id": ws_id})
        return ok

    def get_workspace_files(self, ws_id: int) -> List[str]:
        """Get file paths belonging to a workspace ordered by score."""
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                "SELECT entity_id FROM workspace_entities WHERE workspace_id=? AND entity_type='file' ORDER BY score DESC, last_seen_ts DESC",
                (ws_id,)
            )
            return [r[0] for r in cur.fetchall()]

    # ── Resume ──

    def preview_workspace(self, ws_id: int, max_files: int = 10) -> Dict:
        """Dry-run of resume."""
        files = self.get_workspace_files(ws_id)
        existing = [f for f in files if os.path.isfile(f)][:max_files]
        summary = f"Ready to open {len(existing)} primary files."
        return {"workspace_id": ws_id, "files": existing, "summary": summary}

    def resume_workspace(self, ws_id: int, max_files: int = 10) -> Dict:
        """Resume a workspace by opening its top files."""
        self.activate_workspace(ws_id, force=True)

        preview = self.preview_workspace(ws_id, max_files)
        existing = preview["files"]

        opened = []
        for fp in existing:
            try:
                subprocess.Popen(
                    ["xdg-open", fp],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL
                )
                opened.append(fp)
            except Exception as e:
                print(f"[anion-workspace] Failed to open {fp}: {e}")

        self.logger.log_event("system", "workspace.resumed", {
            "workspace_id": ws_id,
            "files_opened": len(opened),
        })
        self.log_activity(ws_id, "resume", "workspace")
        return {"workspace_id": ws_id, "opened": opened}

    # ── Auto-naming ──

    @staticmethod
    def auto_name(entity_ids: List[str]) -> str:
        """Generate a workspace name from entity ids (primarily file paths)."""
        name_counts: Dict[str, int] = collections.Counter()
        ext_counts: Dict[str, int] = collections.Counter()

        for eid in entity_ids:
            if "/" in eid or "." in eid:
                base = os.path.basename(eid)
                name_no_ext = os.path.splitext(base)[0] if base else ""
                ext = os.path.splitext(base)[1] if base else ""
                if name_no_ext and len(name_no_ext) > 1:
                    name_counts[name_no_ext] += 1
                if ext:
                    ext_counts[ext] += 1

                parent = os.path.basename(os.path.dirname(eid))
                if parent and parent not in (".", "/", "~", "home"):
                    name_counts[parent] += 1

        if not name_counts:
            return "Workspace"

        top = name_counts.most_common(2)
        parts = [t[0] for t in top]

        if ext_counts:
            top_ext = ext_counts.most_common(1)[0][0]
            ext_hints = {
                ".py": "Python", ".js": "JavaScript", ".ts": "TypeScript",
                ".rs": "Rust", ".go": "Go", ".md": "Docs", ".html": "Web",
                ".css": "Styles", ".c": "C", ".cpp": "C++", ".java": "Java"
            }
            hint = ext_hints.get(top_ext, "")
            if hint and hint not in parts:
                parts.append(hint)

        name = " ".join(parts[:3])
        return name.title() if name else "Workspace"

    # ── Workspace Detection & Scoring (Clustering) ──

    def detect_workspaces(self, hours: int = 24, min_weight: float = 1.0, min_cluster_size: int = 2) -> List[Dict]:
        """Detect workspace clusters, score active status, prune inactive workspaces.
        
        Phase 1 Hardening:
          - Noise filtering (system paths excluded)
          - File existence verification (race condition safety)
          - Max files cap per cycle
          - Timeout enforcement
          - Idempotency via overlap detection + name match
        """
        now = time.time()
        if now - self._detect_cache_ts < self._detect_cache_ttl:
            return self.list_workspaces()

        # Acquire detection lock (non-blocking — skip if already running)
        if not self._detect_lock.acquire(blocking=False):
            return self.list_workspaces()

        t0 = time.monotonic()
        try:
            # 1. Decay all active scores
            self._decay_active_scores()

            # 2. Cluster new graph items
            since_ts = _hours_ago(hours)
            adj = self.graph.get_connected_entities(since_ts=since_ts, min_weight=min_weight)

            # Performance safeguard: cap graph nodes
            if adj and len(adj) > self.MAX_FILES_PER_CYCLE:
                # Keep only the most connected nodes
                sorted_nodes = sorted(adj.keys(), key=lambda k: len(adj[k]), reverse=True)
                truncated = set(sorted_nodes[:self.MAX_FILES_PER_CYCLE])
                adj = {k: v & truncated for k, v in adj.items() if k in truncated}

            if adj:
                visited = set()
                clusters = []
                for node in adj:
                    # Timeout check
                    if time.monotonic() - t0 > self.DETECTION_TIMEOUT_SEC:
                        print(f"[anion-workspace] Detection timeout after {self.DETECTION_TIMEOUT_SEC}s")
                        self.logger.log_event("system", "workspace.detection_timeout", {
                            "elapsed_sec": round(time.monotonic() - t0, 2),
                            "nodes_processed": len(visited),
                        })
                        break

                    if node in visited:
                        continue
                    component = set()
                    queue = collections.deque([node])
                    while queue:
                        current = queue.popleft()
                        if current in visited:
                            continue
                        visited.add(current)
                        component.add(current)
                        for neighbor in adj.get(current, set()):
                            if neighbor not in visited:
                                queue.append(neighbor)
                    if len(component) >= min_cluster_size:
                        clusters.append(component)

                for cluster in clusters:
                    entity_ids = []
                    seed_entities = []
                    for key in cluster:
                        parts = key.split(":", 1)
                        if len(parts) == 2:
                            etype, eid = parts
                            # Phase 1 Hardening: Noise filtering
                            if etype == 'file' and self._is_noise_path(eid):
                                continue
                            # Phase 1 Hardening: Race condition — verify file still exists
                            if etype == 'file' and not os.path.exists(eid):
                                continue
                            entity_ids.append(eid)
                            seed_entities.append({"entity_id": eid, "entity_type": etype, "score": 1.0})

                    # Skip clusters that became too small after filtering
                    if len(seed_entities) < min_cluster_size:
                        continue

                    overlap_id = self._get_overlapping_workspace(seed_entities)
                    if overlap_id:
                        # Increment active score for overlapped workspace instead of recreating
                        self._increment_workspace_score(overlap_id, 1.0)
                        # Add unmapped entities (handle IntegrityError gracefully)
                        for ent in seed_entities:
                            try:
                                self.add_to_workspace(overlap_id, ent['entity_id'], ent['entity_type'], 0.1)
                            except (sqlite3.IntegrityError, Exception):
                                pass
                    else:
                        # Phase 1 Hardening: Also check name-based idempotency
                        proposed_name = self.auto_name(entity_ids)
                        existing_id = self.workspace_exists_locally(proposed_name, entity_ids)
                        if existing_id:
                            self._increment_workspace_score(existing_id, 1.0)
                        else:
                            ws = self.create_workspace(proposed_name, seed_entities, origin='auto')
                            self._increment_workspace_score(ws['id'], 5.0)  # Initial boost

            # 3. Attempt to strictly set active workspace based on max active_score
            self._evaluate_active_switch()

            # 4. Final Archival
            self._archive_inactive()

            self._detect_cache_ts = now
        finally:
            self._detect_lock.release()

        return self.list_workspaces()

    def _decay_active_scores(self):
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("UPDATE workspaces SET active_score = active_score * ? WHERE status='active'", (self.edge_decay_rate,))
            # Entity decay
            cur.execute("UPDATE workspace_entities SET score = score * ?", (self.edge_decay_rate,))
            self.logger._conn.commit()

    def _archive_inactive(self):
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            # If active score drops below 0.1 and not pinned
            cur.execute("UPDATE workspaces SET status='archived', is_active=0 WHERE active_score < 0.1 AND is_pinned=0 AND is_active=0 AND status='active'")
            self.logger._conn.commit()

    def _increment_workspace_score(self, ws_id: int, boost: float):
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("UPDATE workspaces SET active_score = active_score + ? WHERE id=?", (boost, ws_id))
            self.logger._conn.commit()

    def _evaluate_active_switch(self):
        """Find the workspace with the highest active_score. Switch to it only if it overcomes threshold + cooldown."""
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT id, active_score FROM workspaces WHERE status='active' AND is_pinned=0 ORDER BY active_score DESC LIMIT 1")
            top = cur.fetchone()
            
            cur.execute("SELECT id, active_score FROM workspaces WHERE is_active=1")
            curr = cur.fetchone()
            
            if top:
                top_ws_id, top_score = top
                curr_score = curr[1] if curr else 0.0
                curr_id = curr[0] if curr else 0
                
                if top_ws_id != curr_id:
                    if top_score > curr_score + self.switch_threshold:
                        # Attempt to activate via logic wrapper (which checks cooldown)
                        self.activate_workspace(top_ws_id, force=False)

    def _get_overlapping_workspace(self, seed_entities: List[Dict], threshold: float = 0.5) -> int:
        if not seed_entities:
            return 0
        new_ids = {e["entity_id"] for e in seed_entities}
        workspaces = self.list_workspaces()
        for ws in workspaces:
            ws_full = self.get_workspace(ws["id"])
            existing_ids = {e["entity_id"] for e in ws_full.get("entities", [])}
            if not existing_ids:
                continue
            overlap = len(new_ids & existing_ids)
            if overlap / max(len(new_ids), len(existing_ids)) > threshold:
                return ws["id"]
        return 0

    # ── Phase 1 Hardening: Undo Safety ──

    def revert_auto_workspace(self, ws_id: int) -> Dict:
        """
        Revert (fully delete) an auto-created workspace.
        Only works on workspaces with origin='auto'.
        User-created workspaces are protected.
        
        Returns: {"reverted": True/False, "reason": str}
        """
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT id, name, origin FROM workspaces WHERE id = ?", (ws_id,))
            row = cur.fetchone()

        if not row:
            return {"reverted": False, "reason": "Workspace not found"}

        ws_name = row[1] if hasattr(row, '__getitem__') else row['name']
        ws_origin = row[2] if hasattr(row, '__getitem__') else row['origin']

        # Safely handle missing origin column (pre-migration workspaces)
        if ws_origin is None:
            ws_origin = 'user'

        if ws_origin != 'auto':
            return {"reverted": False, "reason": f"Cannot revert user-created workspace (origin={ws_origin})"}

        # Collect entity info for the event before deleting
        entities = []
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT entity_id, entity_type FROM workspace_entities WHERE workspace_id = ?", (ws_id,))
            entities = [(r[0], r[1]) for r in cur.fetchall()]

            # Delete entities, activity, then workspace
            cur.execute("DELETE FROM workspace_entities WHERE workspace_id = ?", (ws_id,))
            cur.execute("DELETE FROM workspace_activity WHERE workspace_id = ?", (ws_id,))
            cur.execute("DELETE FROM workspaces WHERE id = ?", (ws_id,))
            self.logger._conn.commit()

        # Emit observability event
        self.logger.log_event("system", "workspace.auto_reverted", {
            "workspace_id": ws_id,
            "name": ws_name,
            "entities_removed": len(entities),
            "reasoning": f"User reverted auto-created workspace '{ws_name}' with {len(entities)} entities",
        })

        return {"reverted": True, "workspace_id": ws_id, "name": ws_name, "entities_removed": len(entities)}

    # ── Phase 9: Enhanced Remote Workspace Methods ──

    def list_remote_workspaces(self) -> List[Dict]:
        """List workspaces from trusted remote devices via sync_state.
        Includes device metadata: role, last_seen, last_active_ts.
        """
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                """SELECT s.device_id, s.data_json, s.ts,
                          d.device_name, d.device_role, d.last_seen, d.trust_level
                   FROM sync_state s
                   LEFT JOIN devices d ON s.device_id = d.device_id
                   WHERE s.category='workspace_metadata' AND s.direction='incoming' AND s.status='completed'
                   ORDER BY s.ts DESC LIMIT 50"""
            )
            results = []
            seen = set()
            for row in cur.fetchall():
                try:
                    raw = row["data_json"]
                    if isinstance(raw, str):
                        parsed = json.loads(raw)
                        # Handle enriched format from Phase 9 sync
                        if isinstance(parsed, dict) and "_original" in parsed:
                            data = json.loads(parsed["_original"])
                        else:
                            data = parsed
                    else:
                        data = raw

                    if isinstance(data, list):
                        for ws in data:
                            key = (row["device_id"], ws.get("id"))
                            if key not in seen:
                                seen.add(key)
                                ws["device_id"] = row["device_id"]
                                ws["device_name"] = row["device_name"] or row["device_id"]
                                ws["device_role"] = row["device_role"] or "desktop"
                                ws["device_last_seen"] = row["last_seen"] or ""
                                ws["sync_ts"] = row["ts"]
                                ws["trust_level"] = row["trust_level"] or 0
                                results.append(ws)
                except Exception:
                    continue
            return results

    def get_remote_workspace(self, device_id: str, workspace_id: int) -> Dict:
        """Get specific remote workspace info with device metadata."""
        remotes = self.list_remote_workspaces()
        for ws in remotes:
            if ws.get("device_id") == device_id and ws.get("id") == workspace_id:
                return ws
        return {}

    def resume_remote_workspace(self, device_id: str, workspace_id: int, max_files: int = 10) -> Dict:
        """Resume a remote workspace with structured summary.
        Returns: files_available, files_missing, total_files, unresolved reasons.
        """
        remote_ws = self.get_remote_workspace(device_id, workspace_id)
        if not remote_ws:
            return {"error": "Remote workspace not found"}

        ws_name = remote_ws.get("name", "Remote Workspace")

        # Get file entities from remote workspace sync data
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                """SELECT data_json FROM sync_state
                   WHERE device_id=? AND category='workspace_metadata' AND direction='incoming'
                   ORDER BY ts DESC LIMIT 1""",
                (device_id,)
            )
            row = cur.fetchone()

        entity_ids = []
        if row:
            try:
                raw = row["data_json"]
                if isinstance(raw, str):
                    parsed = json.loads(raw)
                    if isinstance(parsed, dict) and "_original" in parsed:
                        data = json.loads(parsed["_original"])
                    else:
                        data = parsed
                else:
                    data = raw
                if isinstance(data, list):
                    for ws in data:
                        if ws.get("id") == workspace_id:
                            entity_ids = ws.get("entity_ids", [])
            except Exception:
                pass

        # Build structured summary
        opened = []
        unresolved = []
        unresolved_reasons = {}
        for fp in entity_ids[:max_files]:
            if os.path.isfile(fp):
                if os.access(fp, os.R_OK):
                    try:
                        subprocess.Popen(
                            ["xdg-open", fp],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL
                        )
                        opened.append(fp)
                    except Exception:
                        unresolved.append(fp)
                        unresolved_reasons[fp] = "permission_denied"
                else:
                    unresolved.append(fp)
                    unresolved_reasons[fp] = "permission_denied"
            else:
                unresolved.append(fp)
                unresolved_reasons[fp] = "not_found"

        self.logger.log_event("system", "workspace.remote_resumed", {
            "device_id": device_id, "workspace_id": workspace_id,
            "opened": len(opened), "unresolved": len(unresolved),
        })

        return {
            "device_id": device_id,
            "workspace_id": workspace_id,
            "name": ws_name,
            "opened": opened,
            "unresolved": unresolved,
            "unresolved_reasons": unresolved_reasons,
            "summary": {
                "files_available": len(opened),
                "files_missing": len(unresolved),
                "total_files": len(entity_ids),
            },
        }

    # ── Phase 9: Workspace Identity Stability ──

    def workspace_exists_locally(self, name: str, entity_ids: List[str] = None) -> int:
        """Check if a workspace with the same name or overlapping entities already exists.
        Returns workspace ID if found, 0 otherwise.
        """
        # Check by name first
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                "SELECT id FROM workspaces WHERE name=? AND status='active' LIMIT 1",
                (name,)
            )
            row = cur.fetchone()
            if row:
                return row["id"]

        # Check by entity overlap
        if entity_ids:
            seed = [{"entity_id": eid, "entity_type": "file"} for eid in entity_ids]
            overlap_id = self._get_overlapping_workspace(seed, threshold=0.5)
            if overlap_id:
                return overlap_id

        return 0


class AnionWorkspaceService:
    """
    <node>
      <interface name='org.anion.v1.Workspace'>
        <method name='ListWorkspaces'>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='GetWorkspace'>
          <arg type='i' name='workspace_id' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='GetActiveWorkspace'>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='ResumeWorkspace'>
          <arg type='i' name='workspace_id' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='PinWorkspace'>
          <arg type='i' name='workspace_id' direction='in'/>
          <arg type='b' name='result' direction='out'/>
        </method>
        <method name='UnpinWorkspace'>
          <arg type='b' name='result' direction='out'/>
        </method>
        <method name='PreviewWorkspace'>
          <arg type='i' name='workspace_id' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='GetWorkspaceHistory'>
          <arg type='i' name='workspace_id' direction='in'/>
          <arg type='i' name='limit' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='RemoveFromWorkspace'>
          <arg type='i' name='workspace_id' direction='in'/>
          <arg type='s' name='entity_id' direction='in'/>
          <arg type='s' name='entity_type' direction='in'/>
          <arg type='b' name='result' direction='out'/>
        </method>
        <method name='MergeWorkspaces'>
          <arg type='i' name='target_id' direction='in'/>
          <arg type='i' name='source_id' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='CreateWorkspace'>
          <arg type='s' name='name' direction='in'/>
          <arg type='s' name='seed_entities_json' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='AddToWorkspace'>
          <arg type='i' name='workspace_id' direction='in'/>
          <arg type='s' name='entity_id' direction='in'/>
          <arg type='s' name='entity_type' direction='in'/>
          <arg type='b' name='result' direction='out'/>
        </method>
        <method name='RenameWorkspace'>
          <arg type='i' name='workspace_id' direction='in'/>
          <arg type='s' name='name' direction='in'/>
          <arg type='b' name='result' direction='out'/>
        </method>
        <method name='DetectWorkspaces'>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='ListRemoteWorkspaces'>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='GetRemoteWorkspace'>
          <arg type='s' name='device_id' direction='in'/>
          <arg type='i' name='workspace_id' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='ResumeRemoteWorkspace'>
          <arg type='s' name='device_id' direction='in'/>
          <arg type='i' name='workspace_id' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <signal name='WorkspaceUpdated'>
          <arg type='i' name='workspace_id'/>
        </signal>
        <signal name='WorkspaceActivated'>
          <arg type='i' name='workspace_id'/>
        </signal>
        <signal name='RemoteWorkspaceAvailable'>
          <arg type='s' name='info_json'/>
        </signal>
      </interface>
    </node>
    """
    WorkspaceUpdated = signal()
    WorkspaceActivated = signal()
    RemoteWorkspaceAvailable = signal()

    def __init__(self, engine: WorkspaceEngine):
        self.engine = engine

    def ListWorkspaces(self) -> str:
        return json.dumps(self.engine.list_workspaces())

    def GetWorkspace(self, workspace_id: int) -> str:
        return json.dumps(self.engine.get_workspace(workspace_id))

    def GetActiveWorkspace(self) -> str:
        return json.dumps(self.engine.get_active_workspace())

    def ResumeWorkspace(self, workspace_id: int) -> str:
        result = self.engine.resume_workspace(workspace_id)
        GLib.idle_add(self.WorkspaceActivated, workspace_id)
        return json.dumps(result)
        
    def PinWorkspace(self, workspace_id: int) -> bool:
        ok = self.engine.pin_workspace(workspace_id)
        if ok:
            GLib.idle_add(self.WorkspaceUpdated, workspace_id)
            GLib.idle_add(self.WorkspaceActivated, workspace_id)
        return ok

    def UnpinWorkspace(self) -> bool:
        ok = self.engine.unpin_workspace()
        if ok:
            # Need to broadcast updated so UI removes pin icon
            GLib.idle_add(self.WorkspaceUpdated, 0)
        return ok

    def PreviewWorkspace(self, workspace_id: int) -> str:
        return json.dumps(self.engine.preview_workspace(workspace_id))
        
    def GetWorkspaceHistory(self, workspace_id: int, limit: int) -> str:
        return json.dumps(self.engine.get_workspace_history(workspace_id, limit))

    def RemoveFromWorkspace(self, workspace_id: int, entity_id: str, entity_type: str) -> bool:
        ok = self.engine.remove_from_workspace(workspace_id, entity_id, entity_type)
        if ok:
            GLib.idle_add(self.WorkspaceUpdated, workspace_id)
        return ok

    def MergeWorkspaces(self, target_id: int, source_id: int) -> str:
        res = self.engine.merge_workspaces(target_id, source_id)
        GLib.idle_add(self.WorkspaceUpdated, target_id)
        return json.dumps(res)

    def CreateWorkspace(self, name: str, seed_entities_json: str) -> str:
        try:
            seeds = json.loads(seed_entities_json) if seed_entities_json else []
        except Exception:
            seeds = []
        result = self.engine.create_workspace(name, seeds)
        GLib.idle_add(self.WorkspaceUpdated, result.get("id", 0))
        return json.dumps(result)

    def AddToWorkspace(self, workspace_id: int, entity_id: str, entity_type: str) -> bool:
        ok = self.engine.add_to_workspace(workspace_id, entity_id, entity_type, score=1.0)
        if ok:
            GLib.idle_add(self.WorkspaceUpdated, workspace_id)
        return ok

    def RenameWorkspace(self, workspace_id: int, name: str) -> bool:
        ok = self.engine.rename_workspace(workspace_id, name)
        if ok:
            GLib.idle_add(self.WorkspaceUpdated, workspace_id)
        return ok

    def DetectWorkspaces(self) -> str:
        workspaces = self.engine.detect_workspaces()
        return json.dumps(workspaces)

    def ListRemoteWorkspaces(self) -> str:
        return json.dumps(self.engine.list_remote_workspaces())

    def GetRemoteWorkspace(self, device_id: str, workspace_id: int) -> str:
        return json.dumps(self.engine.get_remote_workspace(device_id, workspace_id))

    def ResumeRemoteWorkspace(self, device_id: str, workspace_id: int) -> str:
        result = self.engine.resume_remote_workspace(device_id, workspace_id)
        if result.get("opened"):
            GLib.idle_add(self.RemoteWorkspaceAvailable, json.dumps(result))
        return json.dumps(result)


def _detect_tick(engine: WorkspaceEngine) -> bool:
    """Periodically run workspace detection in a background thread with timeout."""
    def _run():
        try:
            engine.detect_workspaces()
        except Exception as e:
            print(f"[anion-workspace] Detection error: {e}")

    t = threading.Thread(target=_run, daemon=True, name="anion-ws-detect")
    t.start()
    t.join(timeout=engine.DETECTION_TIMEOUT_SEC + 2)  # Allow extra margin
    if t.is_alive():
        print(f"[anion-workspace] Detection thread exceeded timeout, will be cleaned up.")
    return True


def main():
    print("[anion-workspace] Starting...")
    sys_path = os.path.dirname(os.path.abspath(__file__))
    if sys_path not in sys.path:
        sys.path.insert(0, sys_path)

    logger = EventLogger()
    graph = GraphEngine(logger)
    engine = WorkspaceEngine(logger, graph)

    bus = SessionBus()
    service = AnionWorkspaceService(engine)
    bus.publish("org.anion.v1.Workspace", service)

    logger.log_event("system", "workspace.started", {})
    print("[anion-workspace] D-Bus service org.anion.v1.Workspace started.")

    # Run detection every 60 seconds internally (in background thread)
    GLib.timeout_add(60_000, _detect_tick, engine)

    loop = GLib.MainLoop()
    try:
        loop.run()
    except KeyboardInterrupt:
        print("[anion-workspace] Stopping...")


if __name__ == "__main__":
    main()
