#!/usr/bin/env python3
import json
import math
import time
import os
from typing import List, Dict, Any

from anion_ct import EventLogger, _cosine

class VectorDBLayer:
    def __init__(self, logger: EventLogger):
        self.logger = logger
        
    def search(self, query_vector: list[float], query_text: str = "", limit: int = 10) -> List[Dict[str, Any]]:
        # Pin time for deterministic scoring during this query
        now = time.time()
        
        # This is a brute-force approach. For production, FAISS or HNSW is recommended.
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("""
                SELECT e.chunk_id, e.vector, c.file_id, c.snippet, f.path, f.mtime, f.size, f.mime
                FROM embeddings e
                JOIN chunks c ON e.chunk_id = c.id
                JOIN files f ON c.file_id = f.id
            """)
            rows = cur.fetchall()

        results = []
        q_norm = math.sqrt(sum(x*x for x in query_vector)) if query_vector else 0

        # Term frequency keywords
        query_terms = set(query_text.lower().split()) if query_text else set()

        # Collapse chunk-level hits to file-level ranking. Provide snippet of best chunk.
        file_scores = {}
        for r in rows:
            try:
                vec = json.loads(r["vector"])
                vector_score = 0.0
                if q_norm > 0:
                    vector_score = _cosine(query_vector, vec, a_norm=q_norm)
                
                keyword_score = 0.0
                snippet_lower = r["snippet"].lower()
                query_lower = query_text.lower()
                
                # Boost for exact verbatim query match
                if query_lower and query_lower in snippet_lower:
                    keyword_score += 2.0
                    
                for term in query_terms:
                    if len(term) > 2 and term in snippet_lower:
                        keyword_score += 1.0  # Increased boost per term
                
                # Recency boost (mtime-based scaling)
                # boost up to 1.5x for very recent files, decaying over 30 days
                mtime = r["mtime"]
                age_days = (now - mtime) / 86400
                recency_factor = 1.0 + (0.5 * math.exp(-age_days / 30))
                
                # Hybrid score
                total_score = (vector_score + keyword_score) * recency_factor
                
                fid = r["file_id"]
                if fid not in file_scores or total_score > file_scores[fid]["score"]:
                    file_scores[fid] = {
                        "file_id": fid,
                        "path": r["path"],
                        "score": round(total_score, 4),
                        "vector_score": round(vector_score, 4),
                        "keyword_score": round(keyword_score, 4),
                        "recency_factor": round(recency_factor, 4),
                        "mtime": mtime,
                        "snippet": r["snippet"]
                    }
            except Exception as e:
                # print(f"DEBUG: Search row error: {e}")
                continue

        # Sort by score DESC, then mtime DESC, then path ASC for deterministic results
        hit_list = list(file_scores.values())
        hit_list.sort(key=lambda x: (-x["score"], -x["mtime"], x["path"]))
        return hit_list[:limit]

    def similar(self, file_path: str, limit: int = 10) -> List[Dict[str, Any]]:
        file_path = ord_path = os.path.realpath(os.path.expanduser(file_path))
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("""
                SELECT e.vector 
                FROM embeddings e
                JOIN chunks c ON e.chunk_id = c.id
                JOIN files f ON c.file_id = f.id
                WHERE f.path = ? LIMIT 1
            """, (file_path,))
            row = cur.fetchone()
        
        if not row:
            return []
            
        vector = json.loads(row["vector"])
        return self.search(vector, limit=limit)
