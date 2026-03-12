#!/usr/bin/env python3
import os
import sys
import time
import json
import sqlite3

from anion_ct import EventLogger, Embedder

CACHE_DIR = os.path.expanduser("~/.anion/extract_cache")
CHUNK_SIZE = 500
CHUNK_OVERLAP = 100

class EmbedService:
    def __init__(self, logger: EventLogger):
        self.logger = logger
        self.last_event_id = 0
        self.embedder = Embedder()

    def chunk_text(self, text: str) -> list[str]:
        words = text.split()
        chunks = []
        for i in range(0, len(words), CHUNK_SIZE - CHUNK_OVERLAP):
            chunk = " ".join(words[i:i + CHUNK_SIZE])
            if chunk:
                chunks.append(chunk)
        return chunks

    def process_event(self, ev_id: int, file_id: int, text_length: int, mime: str):
        cache_path = os.path.join(CACHE_DIR, f"{file_id}.txt")
        if not os.path.exists(cache_path):
            print(f"[anion-embed] Cache miss for {file_id}.txt")
            return
            
        with open(cache_path, "r", encoding="utf-8") as f:
            text = f.read()

        chunks = self.chunk_text(text)
        
        # Clean up old chunks
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("DELETE FROM chunks WHERE file_id = ?", (file_id,))
            self.logger._conn.commit()

        # Insert new chunks and embeddings
        chunk_count = 0
        for i, snippet in enumerate(chunks):
            vector = self.embedder.embed(snippet)
            if not vector:
                continue
            v_str = json.dumps(vector)
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute("INSERT INTO chunks (file_id, start, end, snippet) VALUES (?,?,?,?)",
                            (file_id, i * CHUNK_SIZE, min((i+1)*CHUNK_SIZE, len(text)), snippet))
                chunk_id = cur.lastrowid
                cur.execute("INSERT INTO embeddings (chunk_id, vector) VALUES (?,?)",
                            (chunk_id, v_str))
                self.logger._conn.commit()
            chunk_count += 1
            
        # Clean up cache text if we don't want it permanently
        # os.remove(cache_path)

        self.logger.log_event("system", "fs.indexed", {
            "subsystem": "embed",
            "file_id": file_id,
            "chunks_indexed": chunk_count
        })

    def run(self):
        print("[anion-embed] Listening for fs.extracted events...", flush=True)
        # Initialize to current max ID to avoid scanning entire history on fresh start
        # unless it's a cold start we want to replay? For Anion, we usually want to catch up.
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT MAX(id) FROM events")
            row = cur.fetchone()
            if row and row[0]:
                self.last_event_id = row[0]
                print(f"[anion-embed] Resuming from event ID {self.last_event_id}", flush=True)

        while True:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                # Find both target events AND the max ID in this range to advance pointer
                cur.execute("SELECT id, event, metadata FROM events WHERE id > ? AND source = 'system' AND event = 'fs.extracted' ORDER BY id ASC LIMIT 100", (self.last_event_id,))
                rows = cur.fetchall()
                
                # Also get the max ID in the next 500 events to jump the pointer if no extracted events found
                cur.execute("SELECT MAX(id) FROM (SELECT id FROM events WHERE id > ? ORDER BY id ASC LIMIT 500)", (self.last_event_id,))
                max_id_row = cur.fetchone()
                current_max_in_history = max_id_row[0] if max_id_row and max_id_row[0] else self.last_event_id

            for r in rows:
                try:
                    meta = json.loads(r["metadata"])
                    file_id = meta.get("file_id")
                    text_length = meta.get("text_length")
                    mime = meta.get("mime")
                    if file_id is not None:
                        self.process_event(r["id"], file_id, text_length, mime)
                except Exception as e:
                    print(f"Error processing event {r['id']}: {e}", flush=True)

            # Advance pointer to the highest ID scanned in this cycle
            self.last_event_id = current_max_in_history
            time.sleep(1)

if __name__ == "__main__":
    logger = EventLogger()
    EmbedService(logger).run()
