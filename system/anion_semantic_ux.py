#!/usr/bin/env python3
"""
Anion Phase 10: Semantic UX Integration Layer

Exposes the existing SemanticSystem (Phase 6) as a visible, usable, trusted UI feature layer.
Provides caching, deterministic ordering, timeout enforcement, and observability events.
"""

import json
import logging
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

import gi
gi.require_version('GLib', '2.0')
from gi.repository import GLib

from pydbus import SessionBus
from pydbus.generic import signal

from anion_semantic import SemanticSystem, QUERY_TIMEOUT_SEC, FileIdentity
from anion_ct import EventLogger
from anion_dbus_bridge import DBusBridge

logger = logging.getLogger("anion-semantic-ux")

CACHE_TTL_SEC = 30.0


class SemanticUXEngine:
    """Orchestrates semantic UX APIs, adding caching, determinism, and observability."""

    def __init__(self, semantic_system: SemanticSystem, event_logger: EventLogger, dbus_bridge: DBusBridge):
        self._system = semantic_system
        self._logger = event_logger
        self._dbus = dbus_bridge
        
        # Caches
        self._related_files_cache: Dict[Tuple[str, int], Tuple[float, List[Dict[str, Any]]]] = {}
        self._context_view_cache: Dict[int, Tuple[float, Dict[str, Any], str]] = {}
        self._workspace_suggestions_cache: Dict[int, Tuple[float, List[Dict[str, Any]]]] = {}
        self._cache_lock = threading.Lock()

    def _get_from_cache(self, cache_dict: Dict, key: Any) -> Optional[Any]:
        with self._cache_lock:
            if key in cache_dict:
                timestamp, data, *rest = cache_dict[key]
                if time.time() - timestamp < CACHE_TTL_SEC:
                    return data
            return None

    def _put_to_cache(self, cache_dict: Dict, key: Any, data: Any, *args):
        with self._cache_lock:
            cache_dict[key] = (time.time(), data, *args)

    def invalidate_cache(self, context_path: str = None, workspace_id: int = None):
        """Invalidate specific cache entries or all if no args provided."""
        with self._cache_lock:
            if context_path is None and workspace_id is None:
                self._related_files_cache.clear()
                self._context_view_cache.clear()
                self._workspace_suggestions_cache.clear()
            else:
                if context_path is not None:
                    keys_to_remove = [k for k in self._related_files_cache.keys() if k[0] == context_path]
                    for k in keys_to_remove:
                        self._related_files_cache.pop(k, None)
                if workspace_id is not None:
                    keys_to_remove = [k for k in self._related_files_cache.keys() if k[1] == workspace_id]
                    for k in keys_to_remove:
                        self._related_files_cache.pop(k, None)
                    self._context_view_cache.pop(workspace_id, None)
                    self._workspace_suggestions_cache.pop(workspace_id, None)

    # ─── 1. Related Files Panel ───

    def get_related_files(self, context_path: str, workspace_id: int, k: int = 10) -> Dict[str, Any]:
        """Fetch top-K related files for the Related Files Panel."""
        t0 = time.time()
        cache_key = (context_path, workspace_id)
        
        cached = self._get_from_cache(self._related_files_cache, cache_key)
        if cached is not None:
            return {"files": cached[:k], "status": "ok", "cached": True}

        try:
            results = []
            
            # Combine pivot search (similar to current file) and contextual search (related to workspace)
            if context_path:
                try:
                    pivot_results = self._system.query_engine.pivot_search(context_path, k=k*2)
                    results.extend(pivot_results)
                except Exception as e:
                    logger.error(f"Pivot search failed for {context_path}: {e}")
                    return {"files": [], "status": "error", "message": f"Pivot search failed: {e}"}
                    
            if workspace_id > 0:
                try:
                    context_results = self._system.query_engine.contextual_search(workspace_id, k=k*2)
                    results.extend(context_results)
                except Exception as e:
                    logger.error(f"Contextual search failed for workspace {workspace_id}: {e}")
                    return {"files": [], "status": "error", "message": f"Contextual search failed: {e}"}

            # Deduplicate by file_id, keeping highest score
            seen = {}
            for r in results:
                fid = r["file_id"]
                if fid not in seen or r["score"] > seen[fid]["score"]:
                    seen[fid] = r

            # Deterministic sorting
            final_results = sorted(
                list(seen.values()),
                key=lambda x: (-x["score"], -x.get("last_modified", 0), x["file_id"])
            )[:k]

            self._put_to_cache(self._related_files_cache, cache_key, final_results)
            
            latency_ms = int((time.time() - t0) * 1000)
            self._logger.log_event("system", "semantic.ui_related_loaded", {
                "context_path": context_path,
                "workspace_id": workspace_id,
                "result_count": len(final_results),
                "latency_ms": latency_ms
            })

            if not final_results:
                return {"files": [], "status": "empty", "message": "No related files found"}
                
            return {"files": final_results, "status": "ok", "cached": False}
            
        except Exception as e:
            logger.error(f"Error getting related files: {e}")
            return {"files": [], "status": "error", "message": str(e)}

    # ─── 2. Context View ───

    def get_context_view(self, workspace_id: int) -> Dict[str, Any]:
        """Fetch data for the 'What You're Working On' view."""
        if workspace_id <= 0:
            return {"status": "empty", "message": "No active workspace"}

        t0 = time.time()
        
        # Check cache and calculate hash for stability
        with self._cache_lock:
            if workspace_id in self._context_view_cache:
                timestamp, data, last_hash = self._context_view_cache[workspace_id]
                if time.time() - timestamp < CACHE_TTL_SEC:
                    return data

        try:
            ws_data = self._dbus.get_workspace(workspace_id)
            if not ws_data:
                return {"status": "error", "message": "Workspace not found"}

            recent_events = self._dbus.get_workspace_history(workspace_id, limit=10)
            related_res = self.get_related_files("", workspace_id, k=5)
            if related_res.get("status") == "error":
                return related_res
            related_files = related_res.get("files", [])

            view_data = {
                "workspace": {
                    "id": ws_data.get("id"),
                    "name": ws_data.get("name"),
                    "entities": ws_data.get("entities", [])[:10],
                    "active_score": ws_data.get("active_score", 0)
                },
                "recent_events": recent_events,
                "related_files": related_files,
                "status": "ok"
            }

            # Generate hash for stability
            data_str = json.dumps(view_data, sort_keys=True)
            current_hash = str(hash(data_str))

            with self._cache_lock:
                self._context_view_cache[workspace_id] = (time.time(), view_data, current_hash)

            self._logger.log_event("system", "semantic.ui_context_updated", {
                "workspace_id": workspace_id,
                "latency_ms": int((time.time() - t0) * 1000)
            })

            return view_data

        except Exception as e:
            logger.error(f"Error getting context view: {e}")
            return {"status": "error", "message": str(e)}

    # ─── 3. Semantic Navigation Actions ───

    def semantic_query(self, action: str, target: str, k: int = 10) -> Dict[str, Any]:
        """Execute semantic navigation actions from UI."""
        t0 = time.time()
        try:
            results = []
            
            if action == "show_related" or action == "find_similar":
                if target:
                    results = self._system.query_engine.pivot_search(target, k=k)
            elif action == "explore_context":
                if target.startswith("ws_"):
                    try:
                        ws_id = int(target[3:])
                        results = self._system.query_engine.contextual_search(ws_id, k=k)
                    except ValueError:
                        pass
            else:
                return {"status": "error", "message": f"Unknown action: {action}"}

            latency_ms = int((time.time() - t0) * 1000)
            self._logger.log_event("system", "semantic.ui_query_executed", {
                "action": action,
                "target": target,
                "result_count": len(results),
                "latency_ms": latency_ms
            })

            if not results:
                return {"files": [], "status": "empty", "message": "No results found"}
                
            return {"files": results, "status": "ok"}
            
        except Exception as e:
            logger.error(f"Semantic query error ({action}): {e}")
            return {"files": [], "status": "error", "message": str(e)}

    # ─── 4. Assistant Integration ───

    def assistant_query(self, command: str, args: Dict[str, Any]) -> Dict[str, Any]:
        """Execute semantic commands from the assistant."""
        t0 = time.time()
        try:
            result = {}
            if command == "show_related":
                target = args.get("path", "")
                result = self.semantic_query("show_related", target)
            elif command == "find_similar":
                target = args.get("path", "")
                result = self.semantic_query("find_similar", target)
            elif command == "show_context":
                ws_id = args.get("workspace_id", 0)
                result = self.get_context_view(ws_id)
            elif command == "related_to_current":
                ws_id = args.get("workspace_id", 0)
                path = args.get("path", "")
                result = self.get_related_files(path, ws_id)
            else:
                result = {"status": "error", "message": f"Unknown command: {command}"}

            latency_ms = int((time.time() - t0) * 1000)
            self._logger.log_event("system", "semantic.assistant_query_executed", {
                "command": command,
                "status": result.get("status", "error"),
                "latency_ms": latency_ms
            })

            return result
        except Exception as e:
            logger.error(f"Assistant query error ({command}): {e}")
            return {"status": "error", "message": str(e)}

    # ─── 5. Workspace Enhancement ───

    def get_workspace_suggestions(self, workspace_id: int, k: int = 5) -> Dict[str, Any]:
        """Suggest files to add to workspace based on semantic relations."""
        t0 = time.time()
        
        cached = self._get_from_cache(self._workspace_suggestions_cache, workspace_id)
        if cached is not None:
            return {"suggestions": cached[:k], "status": "ok", "cached": True}

        try:
            ws_data = self._dbus.get_workspace(workspace_id)
            if not ws_data:
                return {"suggestions": [], "status": "error", "message": "Workspace not found"}
                
            current_files = {e.get("entity_id") for e in ws_data.get("entities", []) if e.get("entity_type") == "file"}
            
            # Find related files that aren't already in the workspace
            context_results = self._system.query_engine.contextual_search(workspace_id, k=k*3)
            
            suggestions = []
            for r in context_results:
                if r.get("canonical_path") not in current_files and len(suggestions) < k:
                    suggestions.append(r)
            
            self._put_to_cache(self._workspace_suggestions_cache, workspace_id, suggestions)
            
            if not suggestions:
                 return {"suggestions": [], "status": "empty", "message": "No suggestions found"}
                 
            return {"suggestions": suggestions, "status": "ok", "cached": False}
            
        except Exception as e:
            logger.error(f"Workspace suggestions error: {e}")
            return {"suggestions": [], "status": "error", "message": str(e)}


class AnionSemanticUXService:
    """
    <node>
      <interface name='org.anion.v1.SemanticUX'>
        <method name='GetRelatedFiles'>
          <arg type='s' name='context_path' direction='in'/>
          <arg type='i' name='workspace_id' direction='in'/>
          <arg type='i' name='k' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='GetContextView'>
          <arg type='i' name='workspace_id' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='SemanticQuery'>
          <arg type='s' name='action' direction='in'/>
          <arg type='s' name='target' direction='in'/>
          <arg type='i' name='k' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='AssistantQuery'>
          <arg type='s' name='command' direction='in'/>
          <arg type='s' name='args_json' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='GetWorkspaceSuggestions'>
          <arg type='i' name='workspace_id' direction='in'/>
          <arg type='i' name='k' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='InvalidateCache'>
          <arg type='s' name='context_path' direction='in'/>
          <arg type='i' name='workspace_id' direction='in'/>
        </method>
        <signal name='RelatedFilesUpdated'>
          <arg type='s' name='context'/>
        </signal>
        <signal name='ContextViewUpdated'>
          <arg type='s' name='ts'/>
        </signal>
      </interface>
    </node>
    """
    RelatedFilesUpdated = signal()
    ContextViewUpdated = signal()

    def __init__(self, engine: SemanticUXEngine):
        self.engine = engine

    def GetRelatedFiles(self, context_path: str, workspace_id: int, k: int) -> str:
        res = self.engine.get_related_files(context_path, workspace_id, k)
        return json.dumps(res)

    def GetContextView(self, workspace_id: int) -> str:
        res = self.engine.get_context_view(workspace_id)
        if res.get("status") == "ok":
            GLib.idle_add(self.ContextViewUpdated, str(time.time()))
        return json.dumps(res)

    def SemanticQuery(self, action: str, target: str, k: int) -> str:
        res = self.engine.semantic_query(action, target, k)
        return json.dumps(res)

    def AssistantQuery(self, command: str, args_json: str) -> str:
        try:
            args = json.loads(args_json)
        except Exception:
            args = {}
        res = self.engine.assistant_query(command, args)
        return json.dumps(res)

    def GetWorkspaceSuggestions(self, workspace_id: int, k: int) -> str:
        res = self.engine.get_workspace_suggestions(workspace_id, k)
        return json.dumps(res)

    def InvalidateCache(self, context_path: str, workspace_id: int):
        self.engine.invalidate_cache(
            context_path if context_path else None,
            workspace_id if workspace_id > 0 else None
        )
        if context_path or workspace_id > 0:
            GLib.idle_add(self.RelatedFilesUpdated, f"{context_path}:{workspace_id}")


def main():
    logger.info("Starting anion-semantic-ux service...")
    try:
        logger_sys = EventLogger()
        conn = sqlite3.connect("/home/aniondev/anion/system/semantic.db", check_same_thread=False)
        lock = threading.RLock()
        semantic_sys = SemanticSystem(conn, lock, logger_sys)
        
        dbus_bridge = DBusBridge()
        engine = SemanticUXEngine(semantic_sys, logger_sys, dbus_bridge)
        
        bus = SessionBus()
        service = AnionSemanticUXService(engine)
        bus.publish("org.anion.v1.SemanticUX", service)
        logger.info("D-Bus service org.anion.v1.SemanticUX started.")
        
        loop = GLib.MainLoop()
        try:
            loop.run()
        except KeyboardInterrupt:
            logger.info("Exiting...")
    except Exception as e:
        logger.error(f"Failed to start semantic ux service: {e}")

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
