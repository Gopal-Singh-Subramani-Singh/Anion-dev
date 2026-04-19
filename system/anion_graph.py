#!/usr/bin/env python3
"""
Anion Phase 5: Graph Intelligence Service

Maintains a lightweight relationship graph between files, contexts, queries,
plans, and apps. Subscribes to the event bus and creates/updates edges
automatically. Exposes D-Bus API for querying relationships.
"""

import datetime as dt
import json
import os
import sys
import time
import threading
from typing import Any, Dict, List, Optional

import gi
gi.require_version('GLib', '2.0')
from gi.repository import GLib

from pydbus import SessionBus
from pydbus.generic import signal

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from anion_ct import EventLogger


def _iso_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class GraphEngine:
    """Core graph operations on the shared SQLite database."""

    def __init__(self, logger: EventLogger):
        self.logger = logger

    def add_edge(self, src_id: str, src_type: str, dst_id: str, dst_type: str,
                 relation_type: str, weight: float = 1.0) -> int:
        """Insert or increment an edge. Returns edge id."""
        now = _iso_now()
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            # Check for existing edge
            cur.execute(
                """SELECT id, weight FROM graph_edges
                   WHERE src_id=? AND src_type=? AND dst_id=? AND dst_type=? AND relation_type=?""",
                (src_id, src_type, dst_id, dst_type, relation_type)
            )
            row = cur.fetchone()
            if row:
                new_weight = row[1] + weight
                cur.execute(
                    "UPDATE graph_edges SET weight=?, updated_at=?, ts=? WHERE id=?",
                    (new_weight, now, now, row[0])
                )
                self.logger._conn.commit()
                return row[0]
            else:
                cur.execute(
                    """INSERT INTO graph_edges(src_id, src_type, dst_id, dst_type,
                       relation_type, weight, ts, updated_at) VALUES (?,?,?,?,?,?,?,?)""",
                    (src_id, src_type, dst_id, dst_type, relation_type, weight, now, now)
                )
                edge_id = cur.lastrowid
                self.logger._conn.commit()
                return edge_id

    def get_related(self, entity_id: str, entity_type: str = "",
                    relation_type: str = "", limit: int = 50) -> List[Dict]:
        """Get entities related to a given entity (either direction)."""
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            params = []
            where_parts = ["(src_id=? OR dst_id=?)"]
            params.extend([entity_id, entity_id])

            if entity_type:
                where_parts.append("(src_type=? OR dst_type=?)")
                params.extend([entity_type, entity_type])
            if relation_type:
                where_parts.append("relation_type=?")
                params.append(relation_type)

            where = " AND ".join(where_parts)
            cur.execute(
                f"SELECT * FROM graph_edges WHERE {where} ORDER BY weight DESC, ts DESC LIMIT ?",
                (*params, limit)
            )
            return [dict(r) for r in cur.fetchall()]

    def get_edges(self, since_ts: str = "", relation_type: str = "",
                  limit: int = 100) -> List[Dict]:
        """Get recent edges, optionally filtered."""
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            where_parts = []
            params = []
            if since_ts:
                where_parts.append("ts >= ?")
                params.append(since_ts)
            if relation_type:
                where_parts.append("relation_type = ?")
                params.append(relation_type)

            where = ("WHERE " + " AND ".join(where_parts)) if where_parts else ""
            cur.execute(
                f"SELECT * FROM graph_edges {where} ORDER BY ts DESC LIMIT ?",
                (*params, limit)
            )
            return [dict(r) for r in cur.fetchall()]

    def remove_edge(self, edge_id: int) -> bool:
        """Remove a specific edge by ID. Returns True if removed."""
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("DELETE FROM graph_edges WHERE id = ?", (edge_id,))
            ok = cur.rowcount > 0
            self.logger._conn.commit()
        return ok

    def remove_edges_for(self, entity_id: str, entity_type: str = "") -> int:
        """Remove all edges involving an entity. Returns count removed."""
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            if entity_type:
                cur.execute(
                    """DELETE FROM graph_edges
                       WHERE (src_id = ? AND src_type = ?)
                       OR (dst_id = ? AND dst_type = ?)""",
                    (entity_id, entity_type, entity_id, entity_type)
                )
            else:
                cur.execute(
                    "DELETE FROM graph_edges WHERE src_id = ? OR dst_id = ?",
                    (entity_id, entity_id)
                )
            count = cur.rowcount
            self.logger._conn.commit()
        return count

    def decay_edges(self, factor: float = 0.95, min_weight: float = 0.01) -> int:
        """Decay all edge weights by factor. Remove edges below min_weight.
        Returns total count of affected + removed edges."""
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                "UPDATE graph_edges SET weight = weight * ?",
                (factor,)
            )
            affected = cur.rowcount
            cur.execute(
                "DELETE FROM graph_edges WHERE weight < ?",
                (min_weight,)
            )
            removed = cur.rowcount
            self.logger._conn.commit()
        return affected + removed

    def count_edges(self) -> int:
        """Get total number of graph edges."""
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT COUNT(*) FROM graph_edges")
            return cur.fetchone()[0]

    def get_connected_entities(self, since_ts: str = "", min_weight: float = 0.0) -> Dict[str, set]:
        """Get all entity connections within a time window and weight threshold.
        Returns adjacency dict: {entity_key: {related_entity_key, ...}}"""
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            where_parts = ["weight >= ?"]
            params: list = [min_weight]
            if since_ts:
                where_parts.append("ts >= ?")
                params.append(since_ts)

            where = "WHERE " + " AND ".join(where_parts)
            cur.execute(
                f"SELECT src_id, src_type, dst_id, dst_type, weight FROM graph_edges {where}",
                tuple(params)
            )
            adj: Dict[str, set] = {}
            for row in cur.fetchall():
                src_key = f"{row[1]}:{row[0]}"
                dst_key = f"{row[3]}:{row[2]}"
                adj.setdefault(src_key, set()).add(dst_key)
                adj.setdefault(dst_key, set()).add(src_key)
            return adj


class EventIngester:
    """Polls the event bus and creates graph edges from relevant events."""

    # Event types we care about
    TRACKED_EVENTS = {
        "ctx.snapshot_created",
        "ctx.focus_changed",
        "search_executed",
        "search.result_opened",
        "intent.plan_created",
        "exec.completed",
        "exec.finished",
        # Phase 6 Hardening: semantic and filesystem events
        "semantic.file_tracked",
        "semantic.file_updated",
        "semantic.file_removed",
        "fs.modified",
        "fs.deleted",
        "fs.created",
    }

    def __init__(self, graph: GraphEngine, logger: EventLogger):
        self.graph = graph
        self.logger = logger
        self._last_event_id = self._get_max_event_id()
        # Track recently focused files for co-opened edges
        self._recent_files: List[str] = []
        self._recent_files_max = 10

    def _get_max_event_id(self) -> int:
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute("SELECT MAX(id) FROM events")
                row = cur.fetchone()
                return row[0] or 0
        except Exception:
            return 0

    def poll_and_ingest(self) -> int:
        """Poll for new events and create edges. Returns count of edges created."""
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute(
                    "SELECT id, timestamp, source, event, metadata FROM events WHERE id > ? ORDER BY id ASC LIMIT 100",
                    (self._last_event_id,)
                )
                rows = [dict(r) for r in cur.fetchall()]
        except Exception:
            return 0

        count = 0
        for row in rows:
            self._last_event_id = max(self._last_event_id, row["id"])
            event = row.get("event", "")
            if event not in self.TRACKED_EVENTS:
                continue

            try:
                meta = row.get("metadata", "{}")
                if isinstance(meta, str):
                    meta = json.loads(meta)
            except Exception:
                meta = {}

            try:
                count += self._process_event(event, meta, row.get("timestamp", ""))
            except Exception as e:
                print(f"[anion-graph] Error processing event {row['id']}: {e}")

        return count

    def _process_event(self, event: str, meta: dict, ts: str) -> int:
        """Process a single event and create appropriate edges. Returns edge count."""
        edges_created = 0

        if event == "ctx.snapshot_created":
            snapshot_id = str(meta.get("snapshot_id", ""))
            active_app = meta.get("active_app", "")
            linked_file_id = meta.get("linked_file_id")

            if snapshot_id and active_app:
                self.graph.add_edge(snapshot_id, "context", active_app, "app", "app_context")
                edges_created += 1

            if snapshot_id and linked_file_id:
                self.graph.add_edge(str(linked_file_id), "file", snapshot_id, "context", "visible_in")
                edges_created += 1

        elif event == "ctx.focus_changed":
            new_title = meta.get("new_title", "")
            new_app = meta.get("new_app", "")
            # Try to extract file path from title for co-opened tracking
            if new_title and "/" in new_title:
                # Simple heuristic: extract first path-like segment
                for part in new_title.split(" "):
                    part = part.strip()
                    if part.startswith("/") or part.startswith("~"):
                        expanded = os.path.expanduser(part)
                        if os.path.isfile(expanded):
                            abs_path = os.path.abspath(expanded)
                            # Create co-opened edges with recent files
                            for recent in self._recent_files:
                                if recent != abs_path:
                                    self.graph.add_edge(abs_path, "file", recent, "file", "co_opened")
                                    edges_created += 1
                            # Track this file
                            if abs_path not in self._recent_files:
                                self._recent_files.append(abs_path)
                                if len(self._recent_files) > self._recent_files_max:
                                    self._recent_files.pop(0)
                            break

            if new_app:
                self.graph.add_edge(new_app, "app", "current_session", "session", "app_context")
                edges_created += 1

        elif event == "search_executed":
            query = meta.get("query", "")
            if query:
                self.graph.add_edge(query, "query", "current_session", "session", "search_query")
                edges_created += 1

        elif event == "search.result_opened":
            query = meta.get("query", "")
            file_path = meta.get("path", meta.get("file_path", ""))
            if query and file_path:
                self.graph.add_edge(query, "query", file_path, "file", "search_result")
                edges_created += 1

        elif event == "intent.plan_created":
            plan_id = str(meta.get("plan_id", ""))
            query = meta.get("query", "")
            if plan_id and query:
                self.graph.add_edge(plan_id, "plan", query, "query", "plan_query")
                edges_created += 1

        elif event in ("exec.completed", "exec.finished"):
            plan_id = str(meta.get("plan_id", ""))
            if plan_id:
                self.graph.add_edge(plan_id, "plan", "current_session", "session", "plan_executed")
                edges_created += 1

        elif event in ("fs.modified", "fs.created", "semantic.file_tracked"):
            path = meta.get("path", "") or meta.get("file_path", "")
            if path:
                # Link to current session to mark as 'active' or 'visible'
                self.graph.add_edge(path, "file", "current_session", "session", "visible_in")
                edges_created += 1

        # Emit observability event if edges were created
        if edges_created > 0:
            self.logger.log_event("system", "graph.edge_added", {
                "trigger_event": event,
                "edges_created": edges_created,
            })

        return edges_created


class AnionGraphService:
    """
    <node>
      <interface name='org.anion.v1.Graph'>
        <method name='QueryRelated'>
          <arg type='s' name='entity_id' direction='in'/>
          <arg type='s' name='entity_type' direction='in'/>
          <arg type='i' name='limit' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='GetEdges'>
          <arg type='s' name='since_ts' direction='in'/>
          <arg type='s' name='relation_type' direction='in'/>
          <arg type='i' name='limit' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='AddEdge'>
          <arg type='s' name='src_id' direction='in'/>
          <arg type='s' name='src_type' direction='in'/>
          <arg type='s' name='dst_id' direction='in'/>
          <arg type='s' name='dst_type' direction='in'/>
          <arg type='s' name='relation_type' direction='in'/>
          <arg type='d' name='weight' direction='in'/>
          <arg type='i' name='result' direction='out'/>
        </method>
        <method name='Update'>
          <arg type='s' name='path' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <signal name='EdgeAdded'>
          <arg type='s' name='event_type'/>
          <arg type='i' name='count'/>
        </signal>
      </interface>
    </node>
    """
    EdgeAdded = signal()

    def __init__(self, graph: GraphEngine, ingester: EventIngester):
        self.graph = graph
        self.ingester = ingester

    def QueryRelated(self, entity_id: str, entity_type: str, limit: int) -> str:
        results = self.graph.get_related(entity_id, entity_type, limit=limit)
        return json.dumps(results)

    def GetEdges(self, since_ts: str, relation_type: str, limit: int) -> str:
        results = self.graph.get_edges(since_ts, relation_type, limit)
        return json.dumps(results)

    def AddEdge(self, src_id: str, src_type: str, dst_id: str, dst_type: str,
                relation_type: str, weight: float) -> int:
        return self.graph.add_edge(src_id, src_type, dst_id, dst_type, relation_type, weight)

    def Update(self, path: str) -> str:
        """Manually trigger a scan of a path to update the graph."""
        abs_path = os.path.abspath(os.path.expanduser(path))
        if not os.path.exists(abs_path):
            return json.dumps({"error": f"Path not found: {abs_path}", "ok": False})
        
        count = 0
        if os.path.isfile(abs_path):
            self.graph.logger.log_event("system", "fs.modified", {"path": abs_path, "manual_update": True})
            count = 1
        elif os.path.isdir(abs_path):
            # Walk and log events for files
            for root, dirs, files in os.walk(abs_path):
                # Basic exclusion common in Anion
                dirs[:] = [d for d in dirs if d not in (".git", "__pycache__", ".venv", "node_modules")]
                for f in files:
                    fpath = os.path.join(root, f)
                    self.graph.logger.log_event("system", "fs.modified", {"path": fpath, "manual_update": True})
                    count += 1
                    if count >= 1000: # Bounded update for safety
                        break
                if count >= 1000:
                    break
        
        # Trigger an immediate ingestion cycle
        ingested = self.ingester.poll_and_ingest()
        
        return json.dumps({
            "ok": True, 
            "path": abs_path, 
            "files_scanned": count,
            "edges_ingested": ingested
        })


def _poll_tick(ingester: EventIngester, service: AnionGraphService) -> bool:
    """GLib timer callback to poll events and ingest into graph."""
    try:
        count = ingester.poll_and_ingest()
        if count > 0:
            print(f"[anion-graph] Ingested {count} edge(s) from events.")
            GLib.idle_add(service.EdgeAdded, "batch", count)
    except Exception as e:
        print(f"[anion-graph] Poll error: {e}")
    return True  # keep timer running


def main():
    print("[anion-graph] Starting...")
    sys_path = os.path.dirname(os.path.abspath(__file__))
    if sys_path not in sys.path:
        sys.path.insert(0, sys_path)

    logger = EventLogger()
    graph = GraphEngine(logger)
    ingester = EventIngester(graph, logger)

    bus = SessionBus()
    service = AnionGraphService(graph, ingester)
    bus.publish("org.anion.v1.Graph", service)

    logger.log_event("system", "graph.started", {})
    print("[anion-graph] D-Bus service org.anion.v1.Graph started.")

    # Poll every 3 seconds for new events
    GLib.timeout_add(3000, _poll_tick, ingester, service)

    loop = GLib.MainLoop()
    try:
        loop.run()
    except KeyboardInterrupt:
        print("[anion-graph] Stopping...")


if __name__ == "__main__":
    main()
