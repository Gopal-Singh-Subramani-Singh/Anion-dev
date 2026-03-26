#!/usr/bin/env python3
import json
import time
from pydbus import SessionBus
from gi.repository import GLib

from anion_ct import EventLogger, Embedder
from anion_vector_db import VectorDBLayer

class AnionSearchService:
    """
    <node>
      <interface name='org.anion.v1.Search'>
        <method name='Search'>
          <arg type='s' name='query' direction='in'/>
          <arg type='i' name='limit' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='Similar'>
          <arg type='s' name='file_path' direction='in'/>
          <arg type='i' name='limit' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
      </interface>
    </node>
    """
    def __init__(self):
        self.logger = EventLogger()
        self.vdb = VectorDBLayer(self.logger)
        self.embedder = Embedder()
        
        # Cache: keyed by (op, query, limit) -> (timestamp, result_str)
        self.cache = {}
        self.cache_ttl = 60 # 60 seconds
        self.last_invalidation_check = 0
        self.last_max_event_id = self._get_max_event_id()

    def _get_max_event_id(self) -> int:
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute("SELECT MAX(id) FROM events WHERE source='system' AND event IN ('fs.indexed', 'fs.unindexed')")
                row = cur.fetchone()
                return row[0] or 0
        except Exception:
            return 0

    def _check_invalidation(self):
        now = time.time()
        if now - self.last_invalidation_check < 2: # Check every 2 seconds max
            return
        
        current_max = self._get_max_event_id()
        if current_max > self.last_max_event_id:
            print(f"[anion-search] Cache invalidated due to indexing activity (Event {current_max})")
            self.cache = {}
            self.last_max_event_id = current_max
        self.last_invalidation_check = now

    def Search(self, query: str, limit: int) -> str:
        t0 = time.time()
        self._check_invalidation()
        
        cache_key = ("search", query, limit)
        if cache_key in self.cache:
            ts, res = self.cache[cache_key]
            if t0 - ts < self.cache_ttl:
                return res

        vector = self.embedder.embed(query)
        if not vector:
            return "[]"
            
        hits = self.vdb.search(vector, query_text=query, limit=limit)

        # Phase 5.1: Boost primary/high-score files in active workspace
        try:
            ws_srv = SessionBus().get("org.anion.v1.Workspace")
            ws_json = ws_srv.GetActiveWorkspace()
            ws = json.loads(ws_json) if ws_json else {}
            if ws and ws.get("entities"):
                # Only boost primary files or files with a good score
                ws_files = {e["entity_id"] for e in ws["entities"] if e.get("entity_type") == "file" and (e.get("role") == "primary_file" or e.get("score", 0) >= 1.0)}
                for h in hits:
                    if h.get("path") in ws_files:
                        h["score"] = h.get("score", 0) * 1.3
                        h["workspace_boosted"] = True
                # Re-sort by score
                hits.sort(key=lambda x: x.get("score", 0), reverse=True)
        except Exception:
            pass  # Workspace service not available, skip boost

        res_str = json.dumps(hits)
        
        # Cache result
        self.cache[cache_key] = (time.time(), res_str)
        
        latency = int((time.time() - t0) * 1000)
        self.logger.log_event("system", "search_executed", {
            "subsystem": "dbus_search", 
            "query": query,
            "latency_ms": latency,
            "result_count": len(hits)
        })
        return res_str

    def Similar(self, file_path: str, limit: int) -> str:
        t0 = time.time()
        self._check_invalidation()
        
        cache_key = ("similar", file_path, limit)
        if cache_key in self.cache:
            ts, res = self.cache[cache_key]
            if t0 - ts < self.cache_ttl:
                return res

        hits = self.vdb.similar(file_path, limit)
        res_str = json.dumps(hits)
        
        # Cache result
        self.cache[cache_key] = (time.time(), res_str)
        
        latency = int((time.time() - t0) * 1000)
        self.logger.log_event("system", "search.similar_executed", {
            "subsystem": "dbus_similar", 
            "file_path": file_path,
            "latency_ms": latency,
            "result_count": len(hits)
        })
        return res_str

def main():
    bus = SessionBus()
    service = AnionSearchService()
    bus.publish("org.anion.v1.Search", service)
    
    print("[anion-search] D-Bus service org.anion.v1.Search started on Session Bus.")
    loop = GLib.MainLoop()
    try:
        loop.run()
    except KeyboardInterrupt:
        print("Stopping D-Bus service...")

if __name__ == "__main__":
    main()
