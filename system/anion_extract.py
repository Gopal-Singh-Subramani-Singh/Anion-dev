#!/usr/bin/env python3
import os
import sys
import time
import json
import hashlib
import sqlite3
import subprocess
from pathlib import Path
import mimetypes

from anion_ct import EventLogger, _iso_now

CACHE_DIR = os.path.expanduser("~/.anion/extract_cache")
os.makedirs(CACHE_DIR, exist_ok=True)

MAX_FILE_SIZE = int(os.environ.get("ANION_MAX_FILE_SIZE", 5 * 1024 * 1024)) # 5MB default

class ExtractionService:
    def __init__(self, logger: EventLogger):
        self.logger = logger
        self.last_event_id = 0

    def _get_sha256(self, path: str) -> str:
        h = hashlib.sha256()
        try:
            with open(path, "rb") as f:
                for chunk in iter(lambda: f.read(1024 * 1024), b""):
                    h.update(chunk)
        except Exception:
            return ""
        return h.hexdigest()

    def _extract_text(self, path: str, mime: str) -> str:
        ext = os.path.splitext(path)[1].lower()
        if ext == ".pdf":
            try:
                proc = subprocess.run(["pdftotext", path, "-"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                return proc.stdout
            except Exception as e:
                print(f"Error extracting PDF {path}: {e}")
                return ""
        # Assume text for others in this basic version
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                return f.read()
        except Exception:
            return ""

    def process_event(self, ev_id: int, event_type: str, path: str):
        path = os.path.realpath(os.path.expanduser(path))
        if not os.path.exists(path):
            return
        
        stat = os.stat(path)
        mtime = stat.st_mtime
        size = stat.st_size
        
        # Check files table
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT id, mtime, sha256 FROM files WHERE path = ?", (path,))
            row = cur.fetchone()

        sha256 = self._get_sha256(path)
        if not sha256:
            return # Empty or unreadable
            
        file_id = None
        if row:
            if row["mtime"] == mtime and row["sha256"] == sha256:
                return # Unchanged
            file_id = row["id"]
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute("UPDATE files SET sha256=?, mtime=?, size=?, last_indexed=? WHERE id=?", 
                            (sha256, mtime, size, _iso_now(), file_id))
                self.logger._conn.commit()
        else:
            mime = mimetypes.guess_type(path)[0] or "application/octet-stream"
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute("INSERT INTO files (path, sha256, mtime, size, mime, last_indexed) VALUES (?,?,?,?,?,?)",
                            (path, sha256, mtime, size, mime, _iso_now()))
                file_id = cur.lastrowid
                self.logger._conn.commit()

        mime = mimetypes.guess_type(path)[0] or "application/octet-stream"
        text = self._extract_text(path, mime)
        if not text.strip():
            return
            
        text_length = len(text)
        
        # Save to cache for embedder
        cache_path = os.path.join(CACHE_DIR, f"{file_id}.txt")
        with open(cache_path, "w", encoding="utf-8") as f:
            f.write(text)
            
        self.logger.log_event("system", "fs.extracted", {
            "subsystem": "extract",
            "file_id": file_id,
            "text_length": text_length,
            "mime": mime
        })

    def process_deletion(self, path: str):
        path = os.path.realpath(os.path.expanduser(path))
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT id FROM files WHERE path = ?", (path,))
            row = cur.fetchone()
            if not row:
                return
            file_id = row["id"]
            
            # Cascading cleanup
            cur.execute("DELETE FROM embeddings WHERE chunk_id IN (SELECT id FROM chunks WHERE file_id = ?)", (file_id,))
            cur.execute("DELETE FROM chunks WHERE file_id = ?", (file_id,))
            cur.execute("DELETE FROM files WHERE id = ?", (file_id,))
            self.logger._conn.commit()
            
        # Clean up cache
        cache_path = os.path.join(CACHE_DIR, f"{file_id}.txt")
        if os.path.exists(cache_path):
            try:
                os.remove(cache_path)
            except OSError:
                pass
                
        self.logger.log_event("system", "fs.unindexed", {
            "subsystem": "extract",
            "path": path,
            "file_id": file_id
        })

    def run(self):
        print("[anion-extract] Listening for fs events...", flush=True)
        # Initialize to current max ID
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT MAX(id) FROM events")
            row = cur.fetchone()
            if row and row[0]:
                self.last_event_id = row[0]
                print(f"[anion-extract] Resuming from event ID {self.last_event_id}", flush=True)

        while True:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute("SELECT id, event, metadata FROM events WHERE id > ? AND source = 'system' AND event IN ('fs.created', 'fs.modified', 'fs.deleted') ORDER BY id ASC LIMIT 100", (self.last_event_id,))
                rows = cur.fetchall()
                
                cur.execute("SELECT MAX(id) FROM (SELECT id FROM events WHERE id > ? ORDER BY id ASC LIMIT 500)", (self.last_event_id,))
                max_id_row = cur.fetchone()
                current_max_in_history = max_id_row[0] if max_id_row and max_id_row[0] else self.last_event_id

            for r in rows:
                try:
                    meta = json.loads(r["metadata"])
                    path = meta.get("path")
                    if not path:
                        continue
                        
                    event_type = r["event"]
                    if event_type == "fs.deleted":
                        self.process_deletion(path)
                    else:
                        # created or modified
                        if not os.path.exists(path):
                            continue
                        
                        stat = os.stat(path)
                        if stat.st_size > MAX_FILE_SIZE:
                            self.logger.log_event("system", "indexing_skipped", {
                                "subsystem": "extract",
                                "path": path,
                                "reason": "oversize",
                                "size": stat.st_size
                            })
                            continue
                            
                        self.process_event(r["id"], event_type, path)
                except Exception as e:
                    print(f"Error processing event {r['id']}: {e}", flush=True)

            self.last_event_id = current_max_in_history
            time.sleep(1)

if __name__ == "__main__":
    logger = EventLogger()
    ExtractionService(logger).run()
