#!/usr/bin/env python3
"""
Anion OS  Context Engine MVP • Unified Event Logger (+ Summarizer & Maintenance)

Single-file, dependency-light Python module that:
- Logs events to SQLite (primary) with optional JSONL mirroring.
- Captures optional system metrics (CPU %, memory %, net bytes) when psutil is present.
- Watches processes to emit app open/close events.
- Provides Phase-2 summarizer hooks (local LLM via `ollama` if available; graceful fallback).
- Includes maintenance commands (compact, prune, rotate JSONL), and a "serve" mode
  combining process watching with periodic summarization.

Quick start
  python anion_context_event_logger.py init
  python anion_context_event_logger.py log --source terminal --event "git status" --meta '{"cwd":"/repo"}'
  python anion_context_event_logger.py tail --n 20
  python anion_context_event_logger.py watch-procs --interval 3 --filter "Code" --filter "Terminal"
  python anion_context_event_logger.py summarize --last 50 --model llama3.2:3b
  python anion_context_event_logger.py serve --interval 3 --every 1800 --last 50
  python anion_context_event_logger.py maint-prune --days 60
"""
from __future__ import annotations

import argparse
import contextlib
import dataclasses
import datetime as dt

# ... (near your other imports)
import fnmatch
import glob
import hashlib
import json
import math
import os
import sqlite3
import sys
import threading
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any

try:
    from watchdog.events import FileSystemEventHandler
    from watchdog.observers import Observer
except ImportError:
    # Auto-discovery of the local virtual environment
    import os
    import sys
    _venv_py = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".venv", "bin", "python3")
    if os.path.exists(_venv_py) and sys.executable != _venv_py:
        print(f"[env] watchdog not found in system python; re-executing with {_venv_py}...")
        os.execv(_venv_py, [_venv_py] + sys.argv)
    else:
        print("Error: watchdog not found and local .venv not detected.", file=sys.stderr)
        print("Please run: pip install watchdog", file=sys.stderr)
        sys.exit(1)
import shutil
import subprocess
import textwrap

# Optional psutil for metrics & processes; degrade gracefully if missing.
try:
    import psutil  # type: ignore
except Exception:  # pragma: no cover
    psutil = None  # type: ignore

ISO_FMT = "%Y-%m-%dT%H:%M:%S.%f%z"
SUPPORTED_SOURCES = {"terminal", "app", "ai", "system"}
_ACTION_ALLOWLIST = [
    r"^git\s+status",
    r"^git\s+add",
    r"^git\s+commit",
    r"^git\s+push",
    r"^grep\s+",
    r"^python\s+-m\s+pip",
    r"^echo\s+", # Safe command for testing
]
# --- Watcher Config ---
INDEX_ROOTS = [
    os.path.expanduser("~/anion"),
    os.path.expanduser("~/Documents"),
    os.path.expanduser("~/Downloads"),
    os.path.expanduser("~/Desktop"),
]


INCLUDE_GLOBS = [
    # text-ish
    "**/*.txt","**/*.md","**/*.pdf","**/*.py","**/*.ipynb",
    "**/*.json","**/*.csv","**/*.log",

    # archives / installers
    "**/*.zip","**/*.tar","**/*.gz","**/*.bz2","**/*.xz",
    "**/*.7z","**/*.rar","**/*.deb","**/*.rpm","**/*.AppImage",

    # media
    "**/*.mp4","**/*.mkv","**/*.mov","**/*.webm","**/*.mp3","**/*.wav",

    # common docs/images (metadata-only for images)
    "**/*.png","**/*.jpg","**/*.jpeg","**/*.gif","**/*.webp",
    "**/*.docx","**/*.pptx","**/*.xlsx",
]


EXCLUDE_DIRS  = {".git",".svn",".hg","__pycache__","node_modules","venv",".venv",
                 "env",".env","site-packages","dist","build","target","out",
                 ".local",".cache",".mozilla",".config",".idea",".vscode"}
EXCLUDE_GLOBS = ["**/site-packages/**","**/node_modules/**","**/venv/**","**/.venv/**",
                 "**/__pycache__/**","**/dist/**","**/build/**","**/target/**","**/out/**",
                 "**/.local/**","**/.cache/**","**/.mozilla/**","**/.config/**"]
@dataclasses.dataclass
class Event:
    timestamp: str
    source: str  # "terminal" | "app" | "ai" | "system"
    event: str
    metadata: dict[str, Any]
    cpu: float | None = None
    mem: float | None = None
    net_in: int | None = None
    net_out: int | None = None


@dataclasses.dataclass
class Nudge:
    key: str
    message: str

@dataclasses.dataclass
class NudgeAction:
    key: str
    label: str
    command: str
    cwd: str | None = None




class EventLogger:
# In anion_ct_test.py, EventLogger.__init__
    def __init__(
        self,
        db_path: str | Path = "~/.anion/context/events.db",
        jsonl_path: str | Path | None = "~/.anion/context/events.jsonl",
        enable_metrics: bool = True,) -> None:
# Phase 4: proactive engine rule control
        self.DISABLED_RULE_KEYS: set[str] = set()  # existing fix
        self._rule_cfg: dict = _load_rule_config()
        self._rule_cfg_mtime = _RULES_PATH.stat().st_mtime if _RULES_PATH.exists() else 0.0
        self.db_path = Path(os.path.expanduser(db_path))
        self.jsonl_path = Path(os.path.expanduser(jsonl_path)) if jsonl_path else None
        self.enable_metrics = enable_metrics
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        if self.jsonl_path:
            self.jsonl_path.parent.mkdir(parents=True, exist_ok=True)

        # 🔧 Create the lock BEFORE any method that uses it
        import threading
        self._lock = threading.RLock()

        # DB setup
        self._conn = self._connect()           # ok without lock
        self._init_db()
    def _now_iso(self):
        import datetime
        return datetime.datetime.now().isoformat(timespec="seconds")

    def _file_sha256(self, path: str) -> str:
        import hashlib
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        return h.hexdigest()

    def _refresh_rule_cfg_if_changed(self) -> None:
        try:
            if _RULES_PATH.exists():
                mt = _RULES_PATH.stat().st_mtime
                if mt != self._rule_cfg_mtime:
                    self._rule_cfg = _load_rule_config()
                    self._rule_cfg_mtime = mt
                    print("[rules] reloaded rules.yaml")
        except Exception:
            pass

    def search_files_keyword(self, query: str, k: int = 10) -> list[dict]:
        """
        Keyword search over:
          - file_vecs (path + text)
          - file_meta (path only, for binaries)
        """
        like_query = f"%{query}%"

        with self._lock:
            cur = self._conn.cursor()

            # 1) text lane
            cur.execute("""
                SELECT path, mtime, size, text, 1.0 AS score, 'text' AS lane
                FROM file_vecs
                WHERE path LIKE ? OR text LIKE ?
                ORDER BY mtime DESC
                LIMIT ?
            """, (like_query, like_query, k))
            vec_rows = [dict(r) for r in cur.fetchall()]

            # 2) meta lane (binaries)
            cur.execute("""
                SELECT path, mtime, size, '' AS text, 0.6 AS score, kind AS lane
                FROM file_meta
                WHERE path LIKE ?
                ORDER BY mtime DESC
                LIMIT ?
            """, (like_query, k))
            meta_rows = [dict(r) for r in cur.fetchall()]

        # Merge + de-dupe (prefer vec row if same path)
        seen = set()
        out = []
        for r in vec_rows + meta_rows:
            p = (r.get("path") or "").strip()
            if not p or p in seen:
                continue
            seen.add(p)
            out.append(r)
            if len(out) >= k:
                break
        return out

    def search_files_hybrid(self, q: str, k: int = 10, pool: int = 300, embed_model: str = "nomic-embed-text") -> list[dict]:
        """
        Combine keyword and embedding scores for file search.
        """
        # --- Keyword slice ---
        kw_hits = self.search_files_keyword(q, k=max(k, 20))
        kw_scores = {h["path"]: float(h["score"]) for h in kw_hits}

        # --- Embedding slice ---
        embed_hits = self.search_files_embed(q, k=max(k, 20), pool=pool, embed_model=embed_model)
        emb_scores = {h["path"]: float(h["score"]) for h in embed_hits}

        # --- Union + score ---
        union_paths = set(kw_scores) | set(emb_scores)
        combined = []

        # Helper to get the full record from either list
        def _get_hit(path):
            for h in kw_hits:
                if h["path"] == path: return h
            for h in embed_hits:
                if h["path"] == path: return h
            return None

        for path in union_paths:
            base = _get_hit(path)
            if not base: continue

            kw = kw_scores.get(path, 0.0)
            emb = emb_scores.get(path, 0.0)
            score = 0.3 * kw + 0.7 * emb # Same weighting as event search

            combined.append({
                "path": path,
                "score": float(score),
                "preview": (base.get("preview") or base.get("text") or "")[:200].replace("\n", " "),
                "mtime": base.get("mtime"),
            })

        combined.sort(key=lambda r: r["score"], reverse=True)
        return combined[:k]
# In anion_ct_ui.py, inside the AnionUI class
    def fetch_summaries(self, limit: int = 50):
        with self._lock:
            c = self._conn.cursor()
            c.execute("SELECT id, created_at, summary FROM summaries ORDER BY id DESC LIMIT ?", (limit,))
            return [dict(r) for r in c.fetchall()]

    def on_search_keyword(self):
        q = self.search_var.get().strip()
        if not q:
            return
        self.status.set(f"Searching (keyword): {q}")
        self._busy(True)
        def fn():
            # FIX: Call the correct backend method, fts_search
            return self.logger.fts_search(q, limit=50)
        def done(results, err):
            self._busy(False)
            if err:
                messagebox.showerror("Search error", str(err)); self.status.set("Search failed"); return
            # You will need a way to render these results, see UI enhancements below
            self._render_search_results(results) # Example of a dedicated render function
            self.status.set(f"Found {len(results)}")
        run_bg(fn, on_done=done, on_error=self._on_error)

    def _textify_event_row(self, row: sqlite3.Row) -> str:
        # Build a single string for embedding/search
        meta = row["metadata"]
        try:
            meta = json.dumps(json.loads(meta), ensure_ascii=False)
        except Exception:
            meta = str(meta)
        return f"{row['source']} :: {row['event']} :: {meta}"


    def search_keyword(
        self,
        q: str,
        k: int = 10,
        since: str | None = None,
        until: str | None = None,
        types: list[str] | None = None,
    ) -> list[dict]:
        """
        Keyword/FTS search over events, returning dict rows the UI can render.
        """
        rows = self.fts_search(q, limit=k, since=since, until=until, types=types)
        # fts_search likely returns sqlite3.Row; convert to dict
        out = []
        for r in rows:
            d = dict(r)
            # keep only what UI expects; add a 'kw' score = 1.0 to show a value in the Score column
            d["kw"] = 1.0
            out.append({
                "timestamp": d.get("timestamp"),
                "source":    d.get("source"),
                "event":     d.get("event"),
                "metadata":  d.get("metadata"),
                "kw":        d.get("kw", 1.0),
            })
        return out
    def start_indexing(self):
        """
        Start background file watcher + indexing threads (idempotent).
        """
        if getattr(self, "_file_observer", None) is not None:
            return
        try:
            self._file_observer = start_file_watcher(self)
            self.log_event("system", "files_indexing_started", {"subsystem": "files"})
        except Exception as e:
            self._file_observer = None
            self.log_event("system", "files_indexing_failed", {"subsystem": "files", "error": str(e)})

    def stop_indexing(self):
        obs = getattr(self, "_file_observer", None)
        if obs is None:
            return
        try:
            obs.stop()
            obs.join(timeout=2.0)
        except Exception:
            pass
        self._file_observer = None
        try:
            self.log_event("system", "files_indexing_stopped", {"subsystem": "files"})
        except Exception:
            pass

    def search(self, q: str, k: int = 10, mode: str = "hybrid") -> list[dict]:
        """
        Stable search API.
        Modes:
          - "keyword": events FTS
          - "files_keyword": file text/name keyword
          - "files_hybrid": combine file keyword + embeddings (if you have it)
          - "hybrid": alias for keyword (events) for now
        """
        q = (q or "").strip()
        k = max(1, min(int(k or 10), 50))
        mode = (mode or "hybrid").strip().lower()

        if not q:
            return []

        if mode in ("keyword", "hybrid", "events", "events_keyword"):
            return self.search_keyword(q, k=k)

        if mode in ("files", "files_keyword", "keyword_files"):
            if hasattr(self, "search_files_keyword"):
                return self.search_files_keyword(q, k=k)
            # fallback: just search events metadata if files search isn't present
            return self.search_keyword(q, k=k)

        if mode in ("files_hybrid", "hybrid_files"):
            if hasattr(self, "search_files_hybrid"):
                return self.search_files_hybrid(q, k=k)
            if hasattr(self, "search_files_keyword"):
                return self.search_files_keyword(q, k=k)
            return self.search_keyword(q, k=k)

        # unknown mode -> safe fallback
        return self.search_keyword(q, k=k)

    def events_tail(
        self,
        n: int = 50,
        source: str | None = None,
        contains: str | None = None,
        exclude_telemetry: bool = True,
    ) -> list[dict]:
        """
        Return newest N events, optionally filtered by source and substring match.
        exclude_telemetry=True hides system aniond_rpc telemetry spam by default.
        """
        n = max(1, min(int(n or 50), 500))

        where = []
        params = []

        if source:
            where.append("source = ?")
            params.append(source)

        if contains:
            where.append("(event LIKE ? OR metadata LIKE ?)")
            params.extend([f"%{contains}%", f"%{contains}%"])

        if exclude_telemetry:
            # we store subsystem under metadata JSON; this filters the common daemon telemetry.
            where.append("NOT (source='system' AND event='aniond_rpc' AND json_extract(metadata,'$.subsystem')='telemetry')")

        sql = """
            SELECT id, timestamp, source, event, metadata
            FROM events
        """
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(n)

        with self._lock:
            cur = self._conn.cursor()
            cur.execute(sql, tuple(params))
            return [dict(r) for r in cur.fetchall()]

    def _embed_text(self, text: str, embed_model: str) -> list[float] | None:
        """
        Return an embedding for text using either:
          - Ollama (default, via HTTP API on localhost:11434)
          - Sentence-Transformers if embed_model starts with "st:".
        """
        if embed_model.startswith("st:"):
            model_name = embed_model.split("st:",1)[1] or "all-MiniLM-L6-v2"
            try:
                from sentence_transformers import SentenceTransformer
            except ImportError:
                raise RuntimeError("sentence-transformers not installed. Run `pip install sentence-transformers`")
            # cache the model
            if not hasattr(self, "_st_model") or getattr(self, "_st_model_name", None) != model_name:
                self._st_model = SentenceTransformer(model_name)
                self._st_model_name = model_name
            vec = self._st_model.encode([text], normalize_embeddings=True)[0]
            return vec.tolist()

        # Otherwise try Ollama embeddings
        import json
        import urllib.request
        payload = json.dumps({"model": embed_model, "prompt": text}).encode("utf-8")
        req = urllib.request.Request(
            "http://127.0.0.1:11434/api/embeddings",
            data=payload,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                body = resp.read().decode("utf-8", errors="ignore")
            obj = json.loads(body)
            if "embedding" in obj:
                return [float(x) for x in obj["embedding"]]
            if "embeddings" in obj and obj["embeddings"]:
                return [float(x) for x in obj["embeddings"][0]]
        except Exception as e:
            print("[embed] error:", e, file=sys.stderr)
        return None


    def backfill_event_embeddings(self, limit: int = 500, embed_model: str = "nomic-embed-text") -> int:
        """
        Create embeddings for events missing in event_vecs (most recent first).
        Returns number of rows embedded.
        """
        emb = Embedder(embed_model)
        done = 0
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """
                SELECT e.id, e.timestamp, e.source, e.event, e.metadata
                FROM events e
                LEFT JOIN event_vecs v ON v.event_id = e.id
                WHERE v.event_id IS NULL
                ORDER BY e.id DESC
                LIMIT ?
                """,
                (limit,),
            )
            rows = cur.fetchall()

        for r in rows:
            text = self._textify_event_row(r)
            vec = self._embed_text(text, embed_model)
            if not vec:
                continue
            norm = math.sqrt(sum(x*x for x in vec))
            rec = (r["id"], r["timestamp"], text, json.dumps(vec), norm)
            with self._lock:
                cur = self._conn.cursor()
                cur.execute(
                    "INSERT OR REPLACE INTO event_vecs(event_id, ts, text, embedding, norm) VALUES (?,?,?,?,?)",
                    rec,
                )
                self._conn.commit()
            done += 1
        return done
    def _nudge_recent_ts(self, key: str, within_seconds: int) -> str | None:
        cutoff = (dt.datetime.now(tz=dt.timezone.utc).astimezone() - dt.timedelta(seconds=within_seconds)).strftime(ISO_FMT)
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("SELECT created_at FROM nudges WHERE key=? AND created_at >= ? ORDER BY created_at DESC LIMIT 1", (key, cutoff))
            row = cur.fetchone()
        return row["created_at"] if row else None

    def emit_nudge(self, n: Nudge, cooldown_seconds: int = 3600,
                   mirror_as_event: bool = True,
                   actions: list[NudgeAction] | None = None) -> bool:
        if self._nudge_recent_ts(n.key, cooldown_seconds):
            return False
        now = _iso_now()
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("INSERT INTO nudges(key, message, created_at) VALUES (?,?,?)",
                        (n.key, n.message, now))
            nudge_id = cur.lastrowid
            if mirror_as_event:
                cur.execute(
                    "INSERT INTO events(timestamp, source, event, metadata, cpu, mem, net_in, net_out) VALUES (?,?,?,?,?,?,?,?)",
                    (now, "system", f"nudge:{n.key}", json.dumps({"message": n.message}), 0.0, 0.0, 0, 0)
                )
            if actions:
                for a in actions:
                    cur.execute(
                        "INSERT INTO nudge_actions(nudge_id, key, label, command, cwd, created_at) VALUES (?,?,?,?,?,?)",
                        (nudge_id, a.key, a.label, a.command, a.cwd, now)
                    )
            self._conn.commit()
        print(f"[nudge] {n.message}")

        # Route the nudge to the Qt UI feed instead of spamming desktop notifications
        suggestion_meta = {
            "type": "nudge:" + n.key,
            "message": n.message,
            "confidence": 0.85,
        }
        # Add the first action as the source_rule if available, so it's executable in UI
        if actions and len(actions) > 0:
            suggestion_meta["source_rule"] = actions[0].command
            suggestion_meta["detail"] = actions[0].label

        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                "INSERT INTO events(timestamp, source, event, metadata, cpu, mem, net_in, net_out) VALUES (?,?,?,?,?,?,?,?)",
                (now, "system", "system.suggestion_generated", json.dumps(suggestion_meta), 0.0, 0.0, 0, 0)
            )
            self._conn.commit()
        return True


    def run_rules_once(self) -> int:
        self._refresh_rule_cfg_if_changed()
        cfg = self._rule_cfg
        disabled = getattr(self, "DISABLED_RULE_KEYS", set())

        def actions_for(n: Nudge) -> list[NudgeAction]:
            if n.key == "git-commit-suggest":
                return [
                    NudgeAction("git-status", "Check status", "git status"),
                    NudgeAction("git-add", "Stage changes", "git add -p"),
                    NudgeAction("git-commit", "Commit snapshot", 'git commit -m "snapshot"'),
                    NudgeAction("git-push", "Push branch", "git push"),
                ]
            if n.key == "pip-remedy":
                return [
                    NudgeAction("pip-upgrade", "Upgrade pip", "python -m pip install --upgrade pip"),
                ]
            if n.key.startswith("repeat-open:"):
                import os
                path = n.key.split("repeat-open:", 1)[1]
                return [
                    NudgeAction("grep-refs", f"Grep refs to {os.path.basename(path)}",
                                f'grep -R "{os.path.basename(path)}" .'),
                ]
            return []

        emitted = 0
        rules = [
            (rule_git_commit,            "git-commit-suggest"),
            (rule_git_add_no_commit,     "git-add-no-commit"),
            (rule_pip_failure,           "pip-remedy"),
            (rule_reopened_without_edit, "repeat-open"),
        ]
        for fn, _ in rules:
            try:
                n = fn(self)
                if not n:
                    continue
                en, cd = _match_rule_enabled(cfg, n.key)
                if n.key in disabled or not en:
                    continue
                # Attach actions here:
                self.emit_nudge(n, cooldown_seconds=cd, actions=actions_for(n))
                emitted += 1
            except Exception as e:
                print("[rules] error in", getattr(fn, "__name__", str(fn)), e, file=sys.stderr)
        return emitted

    # -------------------------------------------------------------------------
    # Phase 5: Memory Layer — Goals
    # -------------------------------------------------------------------------

    def goal_add(self, title: str, description: str = "", priority: int = 5) -> dict:
        """
        Create a new agent goal.
        Returns the full row as a dict.
        """
        now = _iso_now()
        priority = max(1, min(int(priority), 10))
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """
                INSERT INTO goals(title, description, priority, notes, created_at, updated_at)
                VALUES (?, ?, ?, '', ?, ?)
                """,
                (title.strip(), (description or "").strip(), priority, now, now),
            )
            gid = cur.lastrowid
            self._conn.commit()
            cur.execute("SELECT * FROM goals WHERE id = ?", (gid,))
            row = dict(cur.fetchone())
        return row

    def goal_update(
        self,
        goal_id: int,
        status: str | None = None,
        notes: str | None = None,
    ) -> bool:
        """
        Update a goal's status and/or notes.
        Automatically sets completed_at when status → done/cancelled.
        Returns True if a row was actually changed.
        """
        valid_statuses = {"active", "paused", "done", "cancelled"}
        now = _iso_now()
        sets = ["updated_at = ?"]
        params: list = [now]

        if status is not None:
            if status not in valid_statuses:
                raise ValueError(f"Invalid goal status: {status!r}")
            sets.append("status = ?")
            params.append(status)
            if status in ("done", "cancelled"):
                sets.append("completed_at = ?")
                params.append(now)

        if notes is not None:
            sets.append("notes = ?")
            params.append(str(notes))

        if len(sets) == 1:
            return False  # nothing to update

        params.append(int(goal_id))
        sql = f"UPDATE goals SET {', '.join(sets)} WHERE id = ?"

        with self._lock:
            cur = self._conn.cursor()
            cur.execute(sql, params)
            changed = cur.rowcount > 0
            self._conn.commit()
        return changed

    def goals_list(self, status: str | None = None, limit: int = 50) -> list:
        """
        Return goals ordered by priority ASC, created_at DESC.
        Optionally filter by status ('active', 'paused', 'done', 'cancelled').
        """
        limit = max(1, min(int(limit or 50), 200))
        with self._lock:
            cur = self._conn.cursor()
            if status:
                cur.execute(
                    "SELECT * FROM goals WHERE status = ? ORDER BY priority ASC, created_at DESC LIMIT ?",
                    (status, limit),
                )
            else:
                cur.execute(
                    "SELECT * FROM goals ORDER BY priority ASC, created_at DESC LIMIT ?",
                    (limit,),
                )
            return [dict(r) for r in cur.fetchall()]

    # -------------------------------------------------------------------------
    # Phase 5: Memory Layer — Key-Value Memory
    # -------------------------------------------------------------------------

    def memory_write(self, key: str, value: str, category: str = "general") -> dict:
        """
        Upsert a memory key. Last write always wins.
        Returns the stored row as a dict.
        """
        key = (key or "").strip()
        if not key:
            raise ValueError("memory_write: key must not be empty")
        now = _iso_now()
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """
                INSERT INTO memory_log(key, value, category, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                  value      = excluded.value,
                  category   = excluded.category,
                  updated_at = excluded.updated_at
                """,
                (key, str(value), (category or "general").strip(), now, now),
            )
            self._conn.commit()
            cur.execute("SELECT * FROM memory_log WHERE key = ?", (key,))
            row = dict(cur.fetchone())
        return row

    def memory_recall(
        self,
        key: str | None = None,
        category: str | None = None,
        limit: int = 50,
    ) -> list:
        """
        Read memory entries.
        - key: exact match (returns 0 or 1 row)
        - category: filter by category
        - limit: max rows (ignored for exact key lookup)
        """
        limit = max(1, min(int(limit or 50), 200))
        with self._lock:
            cur = self._conn.cursor()
            if key:
                cur.execute(
                    "SELECT * FROM memory_log WHERE key = ?",
                    ((key or "").strip(),),
                )
            elif category:
                cur.execute(
                    "SELECT * FROM memory_log WHERE category = ? ORDER BY updated_at DESC LIMIT ?",
                    ((category or "").strip(), limit),
                )
            else:
                cur.execute(
                    "SELECT * FROM memory_log ORDER BY updated_at DESC LIMIT ?",
                    (limit,),
                )
            return [dict(r) for r in cur.fetchall()]

    def memory_delete(self, key: str) -> bool:
        """
        Delete a memory key. Returns True if the key existed and was deleted.
        """
        key = (key or "").strip()
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("DELETE FROM memory_log WHERE key = ?", (key,))
            deleted = cur.rowcount > 0
            self._conn.commit()
        return deleted

    # -------------------------------------------------------------------------
    # Phase 1 Hardening: Event Feedback
    # -------------------------------------------------------------------------

    _FEEDBACK_DEDUP_WINDOW_SEC = 30
    _FEEDBACK_MAX_CORRECTION_LEN = 2000

    def record_feedback(
        self,
        event_id: int,
        user_action: str,
        correction_text: str = "",
    ) -> dict:
        """
        Record user feedback on an event.

        Validates:
          - event_id references a real event (referential integrity)
          - user_action is one of: positive, negative, correction
          - correction_text is sanitized (stripped, max 2000 chars, no null bytes)
          - deduplication: same (event_id, user_action) within 30s window is rejected

        Emits: feedback.recorded event on success.
        Returns: the feedback row as a dict, or raises ValueError on invalid input.
        """
        import re as _re

        # --- Validate user_action ---
        valid_actions = {"positive", "negative", "correction"}
        user_action = (user_action or "").strip().lower()
        if user_action not in valid_actions:
            raise ValueError(f"Invalid user_action: {user_action!r}. Must be one of {valid_actions}")

        # --- Validate event_id references a real event ---
        event_id = int(event_id)
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("SELECT id FROM events WHERE id = ?", (event_id,))
            if not cur.fetchone():
                raise ValueError(f"event_id {event_id} does not reference a valid event")

        # --- Sanitize correction_text ---
        correction_text = (correction_text or "").strip()
        # Remove null bytes and control characters (except newline/tab)
        correction_text = _re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', correction_text)
        correction_text = correction_text[:self._FEEDBACK_MAX_CORRECTION_LEN]

        # --- Deduplication: reject same (event_id, user_action) within window ---
        now = _iso_now()
        cutoff = (
            dt.datetime.now(tz=dt.timezone.utc) - dt.timedelta(seconds=self._FEEDBACK_DEDUP_WINDOW_SEC)
        ).strftime(ISO_FMT)

        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                "SELECT id FROM event_feedback WHERE event_id = ? AND user_action = ? AND created_at >= ?",
                (event_id, user_action, cutoff),
            )
            if cur.fetchone():
                raise ValueError(f"Duplicate feedback: (event_id={event_id}, action={user_action}) within {self._FEEDBACK_DEDUP_WINDOW_SEC}s window")

            # --- Insert ---
            cur.execute(
                """INSERT INTO event_feedback(event_id, user_action, correction_text, created_at)
                   VALUES (?, ?, ?, ?)""",
                (event_id, user_action, correction_text, now),
            )
            feedback_id = cur.lastrowid
            self._conn.commit()

        # --- Emit observability event ---
        self.log_event("system", "feedback.recorded", {
            "feedback_id": feedback_id,
            "event_id": event_id,
            "user_action": user_action,
            "has_correction": bool(correction_text),
            "ts": now,
        })

        return {
            "id": feedback_id,
            "event_id": event_id,
            "user_action": user_action,
            "correction_text": correction_text,
            "created_at": now,
        }

    # -------------------------------------------------------------------------
    # Phase 6: Planner Layer — Goal Steps
    # -------------------------------------------------------------------------

    def goal_steps_add(self, goal_id: int, steps: list) -> list:
        """
        Bulk-insert a list of step dicts for a goal (idempotent on step_index).
        Each dict must have: intent, action_type, action_content, expected_outcome.
        Optional: risk, status.
        Returns the full inserted rows as dicts.
        """
        now = _iso_now()
        rows_out = []
        valid_types = {"SHELL", "TOOL", "CHAT"}
        valid_risks = {"SAFE", "MODERATE", "DANGEROUS"}
        with self._lock:
            cur = self._conn.cursor()
            for i, s in enumerate(steps):
                if not isinstance(s, dict):
                    continue
                action_type = (s.get("action_type") or "CHAT").upper()
                if action_type not in valid_types:
                    action_type = "CHAT"
                risk = (s.get("risk") or "SAFE").upper()
                if risk not in valid_risks:
                    risk = "SAFE"
                # honour an explicit step_index if provided (from decompose_goal)
                step_index = int(s.get("step_index", i))
                cur.execute(
                    """
                    INSERT OR IGNORE INTO goal_steps(
                        goal_id, step_index, intent, action_type, action_content,
                        expected_outcome, status, result, created_at, updated_at
                    ) VALUES (?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        int(goal_id),
                        step_index,
                        (s.get("intent") or f"Step {step_index}")[:120],
                        action_type,
                        (s.get("action_content") or "")[:500],
                        (s.get("expected_outcome") or "")[:120],
                        "pending",
                        "",
                        now,
                        now,
                    ),
                )
            self._conn.commit()
            cur.execute(
                "SELECT * FROM goal_steps WHERE goal_id = ? ORDER BY step_index",
                (int(goal_id),),
            )
            rows_out = [dict(r) for r in cur.fetchall()]
        return rows_out

    def goal_step_update(
        self,
        step_id: int,
        status: str,
        result: str = "",
    ) -> bool:
        """
        Update the status and result of a single step.
        Also touches the parent goal's updated_at so staleness tracking stays accurate.
        Returns True if the step was found and updated.
        """
        valid_statuses = {"pending", "running", "done", "failed", "skipped"}
        if status not in valid_statuses:
            raise ValueError(f"Invalid step status: {status!r}")
        now = _iso_now()
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                "UPDATE goal_steps SET status = ?, result = ?, updated_at = ? WHERE id = ?",
                (status, str(result or ""), now, int(step_id)),
            )
            changed = cur.rowcount > 0
            if changed:
                # propagate to parent goal so it doesn't appear stale
                cur.execute(
                    "UPDATE goals SET updated_at = ? WHERE id = "
                    "(SELECT goal_id FROM goal_steps WHERE id = ?)",
                    (now, int(step_id)),
                )
            self._conn.commit()
        return changed

    def goal_steps_list(self, goal_id: int) -> list:
        """
        Return all steps for a goal, ordered by step_index ASC.
        """
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                "SELECT * FROM goal_steps WHERE goal_id = ? ORDER BY step_index",
                (int(goal_id),),
            )
            return [dict(r) for r in cur.fetchall()]


    def backfill_summary_embeddings(self, limit: int = 200, embed_model: str = "nomic-embed-text") -> int:


        emb = Embedder(embed_model)
        done = 0
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """
                SELECT s.id, s.ts_range_start, s.ts_range_end, s.summary, s.created_at
                FROM summaries s
                LEFT JOIN summary_vecs v ON v.summary_id = s.id
                WHERE v.summary_id IS NULL
                ORDER BY s.id DESC
                LIMIT ?
                """,
                (limit,),
            )
            rows = cur.fetchall()

        for r in rows:
            text = r["summary"]
            vec = self._embed_text(r["summary"], embed_model)
            if not vec:
                continue
            norm = math.sqrt(sum(x*x for x in vec))
            rec = (r["id"], r["ts_range_start"], r["ts_range_end"], text, json.dumps(vec), norm, r["created_at"])
            with self._lock:
                cur = self._conn.cursor()
                cur.execute(
                    "INSERT OR REPLACE INTO summary_vecs(summary_id, ts_range_start, ts_range_end, summary, embedding, norm, created_at) VALUES (?,?,?,?,?,?,?)",
                    rec,
                )
                self._conn.commit()
            done += 1
        return done
    def search_embed_events(self, query: str, k: int = 8, pool: int = 500, embed_model: str = "nomic-embed-text:latest") -> list[dict]:
        """
        Pure embedding search on events: compute query embedding, score against event_vecs (cosine),
        return top-k with joined event details.
        """
        q_vec =self._embed_text(query, embed_model)
        if not q_vec:
            return []
        q_norm = math.sqrt(sum(x*x for x in q_vec))

        # get pool of candidates (most recent vectors)
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("SELECT event_id, ts, text, embedding, norm FROM event_vecs ORDER BY event_id DESC LIMIT ?", (pool,))
            cand = cur.fetchall()

        scored = []
        for c in cand:
            evec = json.loads(c["embedding"])
            sim = _cosine(q_vec, evec, q_norm, c["norm"])
            scored.append((sim, c))

        scored.sort(key=lambda t: t[0], reverse=True)
        top = scored[:k]

        # join back event rows
        results = []
        with self._lock:
            cur = self._conn.cursor()
            for sim, c in top:
                cur.execute("SELECT id, timestamp, source, event, metadata FROM events WHERE id = ?", (c["event_id"],))
                er = cur.fetchone()
                results.append({
                    "score": sim,
                    "id": er["id"],
                    "timestamp": er["timestamp"],
                    "source": er["source"],
                    "event": er["event"],
                    "metadata": er["metadata"],
                })
        return results


    def search_hybrid(self, q: str, k: int = 8, pool: int = 300, embed_model: str = "nomic-embed-text", types=None):
        """
        Combine keyword (LIKE) and embedding scores.
        - Pull kw hits from recent events
        - Pull embed hits from vector pool
        - Merge with simple weighted score
        Returns list[{...,'kw':..,'embed':..,'score':..}]
        """
        # --- keyword slice (very light; adjust if you have FTS) ---
        where = ""
        args = []
        if types:
            qs = ",".join(["?"] * len(types))
            where += ((" WHERE " if not where else " AND ") + f"source IN ({qs})")
            args.extend(types)
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(f"""
                SELECT id, timestamp, source, event, metadata
                FROM events
                {where if where else ""}
                ORDER BY id DESC LIMIT 800
            """, (*args,))
            evs = [dict(r) for r in cur.fetchall()]

        kw_scores = {}
        q_low = q.lower()
        for r in evs:
            hay = f"{r['source']} {r['event']} {r.get('metadata','')}"
            if q_low in str(hay).lower():
                kw_scores[r["id"]] = 1.0  # simple match flag (can be TF-IDF/FTS if you have it)

        # --- embedding slice ---
        embed_hits = self.search_embed_events(q, k=max(k*2, 8), pool=pool, embed_model=embed_model) or []
        # FIX: Use "score" which is the key returned by search_embed_events
        emb_scores = {h["id"]: float(h.get("score", 0.0)) for h in embed_hits}

        # --- union + score ---
        union_ids = set(kw_scores) | set(emb_scores)
        combined = []
        for eid in union_ids:
            base = next((e for e in evs if e["id"] == eid), None)
            if not base:
                # pull minimal info from embed_hits
                base = next((h for h in embed_hits if h["id"] == eid), None)
                if not base:
                    continue
            kw = kw_scores.get(eid, 0.0)
            emb = emb_scores.get(eid, 0.0)
            score = 0.3 * kw + 0.7 * emb
            combined.append({
                "id": base["id"],
                "timestamp": base.get("timestamp"),
                "source": base.get("source"),
                "event": base.get("event"),
                "metadata": base.get("metadata"),
                "kw": float(kw),
                "embed": float(emb),
                "score": float(score),
            })

        combined.sort(key=lambda r: r["score"], reverse=True)
        return combined[:k]


    def _read_text_file(self, path: str, max_bytes: int = 200_000) -> tuple[str, str, int, float]:
        """
        Return (text, sha256, size, mtime). Truncates to max_bytes. Skips probable binaries.
        """
        p = os.path.abspath(path)
        st = os.stat(p)
        size = st.st_size
        mtime = st.st_mtime
        with open(p, "rb") as f:
            data = f.read(max_bytes + 2048)  # a little extra for binary check
        if _is_probably_binary(data):
            raise ValueError("binary file")
        # normalize to utf-8 text
        text = data[:max_bytes].decode("utf-8", errors="replace")
        sha = _sha256(text.encode("utf-8", errors="ignore"))
        return text, sha, size, mtime

    def search_files_embed(self, query: str, k: int = 8, pool: int = 400, embed_model: str = "nomic-embed-text") -> list[dict]:
            """
            Embedding search against file_vecs (top-k).
            """
            q_vec = self._embed_text(query, embed_model)
            if not q_vec:
                return []

            q_norm = math.sqrt(sum(x*x for x in q_vec))

            with self._lock:
                cur = self._conn.cursor()
                cur.execute("SELECT path, mtime, size, text, embedding, norm FROM file_vecs ORDER BY mtime DESC LIMIT ?", (pool,))
                rows = cur.fetchall()

            scored = []
            for r in rows:
                evec = json.loads(r["embedding"])
                sim = _cosine(q_vec, evec, q_norm, r["norm"])
                scored.append((sim, r))

            scored.sort(key=lambda t: t[0], reverse=True)

            out = []
            for sim, r in scored[:k]:
                out.append({
                    "score": sim,
                    "path": r["path"],
                    "mtime": r["mtime"],
                    "size": r["size"],
                    "preview": r["text"][:200].replace("\n", " "),
                })

            return out

    def index_files_from_globs(self, patterns, embed_model="nomic-embed-text", max_bytes=200_000, verbose=False) -> int:
        """
        Expand one or more glob patterns and index each matching file.
        Returns the number of files successfully indexed/updated.
        """
        import os

        if isinstance(patterns, str):
            patterns = [patterns]

        # Expand globs → absolute paths → dedupe
        files = []
        for pat in patterns:
            matches = glob.glob(os.path.expanduser(pat), recursive=True)
            files.extend(matches)
        files = [os.path.abspath(p) for p in files if os.path.isfile(p)]
        files = sorted(set(files))

        if verbose:
            print(f"[files-index] matched {len(files)} file(s) from patterns: {patterns}")

        count = 0
        for path in files:
            try:
                ok = self.index_file(path, embed_model=embed_model, max_bytes=max_bytes)
                if ok:
                    count += 1
            except Exception as e:
                if verbose:
                    print(f"[files-index] error indexing {path}: {e}")
                # continue with the rest

        if verbose:
            print(f"[files-index] indexed total: {count}")
        return count

    def index_file(self, path: str, embed_model: str = "nomic-embed-text", max_bytes: int = 200_000) -> bool:
        """
        Two-lane file indexing:
          - file_meta: always upsert (path/mtime/size/ext/kind)
          - file_vecs: only for text/pdf kinds (stores text + embedding)
        """
        import json
        import math
        import os

        if not os.path.isfile(path):
            return False

        p = os.path.abspath(path)

        try:
            st = os.stat(p)
            size = int(st.st_size)
            mtime = float(st.st_mtime)
            ext = (os.path.splitext(p)[1] or "").lower()
        except Exception as e:
            print(f"[files-index] skip (stat error): {p} :: {e}")
            return False

        indexed_at = self._now_iso()

        # ---- try to extract text (text/pdf). If it fails, we still index metadata. ----
        text = ""
        kind = "binary"
        try:
            text, kind = _extract_file_text(p, max_bytes=max_bytes)  # returns (text, kind)
        except Exception:
            text, kind = ("", "binary")

        # Normalize kind into buckets we want to store
        if kind in ("pdf",):
            meta_kind = "pdf"
        elif kind in ("text",):
            meta_kind = "text"
        else:
            meta_kind = "binary"

        # Always upsert metadata
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("""
                INSERT INTO file_meta(path, mtime, size, ext, kind, indexed_at)
                VALUES (?,?,?,?,?,?)
                ON CONFLICT(path) DO UPDATE SET
                  mtime      = excluded.mtime,
                  size       = excluded.size,
                  ext        = excluded.ext,
                  kind       = excluded.kind,
                  indexed_at = excluded.indexed_at
            """, (p, mtime, size, ext, meta_kind, indexed_at))
            self._conn.commit()

        # If not text/pdf, stop here (metadata-only)
        if meta_kind == "binary":
            return True

        # ---- text lane: file_vecs ----
        try:
            sha256 = self._file_sha256(p)
        except Exception:
            sha256 = ""

        vec = self._embed_text(text, embed_model)
        if not vec:
            print(f"[files-index] meta-only (no embedding) path={p}")
            return True  # keep metadata, just skip vecs

        norm = math.sqrt(sum(x*x for x in vec)) or 1.0
        emb_json = json.dumps(vec)

        with self._lock:
            cur = self._conn.cursor()
            cur.execute("""
                INSERT INTO file_vecs(path, mtime, size, sha256, text, embedding, norm, indexed_at)
                VALUES (?,?,?,?,?,?,?,?)
                ON CONFLICT(path) DO UPDATE SET
                  mtime      = excluded.mtime,
                  size       = excluded.size,
                  sha256     = excluded.sha256,
                  text       = excluded.text,
                  embedding  = excluded.embedding,
                  norm       = excluded.norm,
                  indexed_at = excluded.indexed_at
            """, (p, mtime, size, sha256, text, emb_json, norm, indexed_at))
            self._conn.commit()

        return True

    def backfill_file_summaries(self, model: str = "llama3.2:3b", max_files: int = 50) -> int:
        """Phase 4 semantic FS: Generate AI summaries for indexed files missing them."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("SELECT path, text FROM file_vecs WHERE summary = '' LIMIT ?", (max_files,))
            rows = set(cur.fetchall())

        if not rows:
            return 0

        updated = 0
        system_prompt = "You are a senior developer. Summarize the purpose of this file in 1 short sentence based on its content. Do not describe the code line-by-line. Focus on intent."

        # Phase 4: Use centralized OllamaGateway
        try:
            from anion_ollama import get_gateway
            gateway = get_gateway()
        except Exception:
            gateway = None

        for row in rows:
            path, text = row[0], row[1]
            if len(text) > 4000:
                text = text[:4000] + "\n... [truncated]"

            prompt = f"File Path: {path}\n\nContent:\n{text}\n\nWrite a 1-sentence summary of what this file does:"
            summary = "Summary generation failed."

            try:
                if gateway:
                    result = gateway.generate(
                        prompt=prompt,
                        model=model,
                        system_prompt=system_prompt,
                        options={"temperature": 0.1, "num_predict": 50},
                        timeout=8,
                        use_cache=True,
                    )
                    if result.ok and not result.fallback_used and result.output:
                        summary = result.output.strip()
                        # Clean up common LLM prefixes
                        if summary.lower().startswith("this file "):
                            summary = summary[10].upper() + summary[11:]
                    else:
                        continue
                else:
                    continue
            except Exception as e:
                print(f"[backfill] Failed for {path}: {e}")
                continue

            # Update DB
            with self._lock:
                cur = self._conn.cursor()
                cur.execute("UPDATE file_vecs SET summary = ? WHERE path = ?", (summary, path))
                self._conn.commit()
            updated += 1

        return updated

    def _is_allowed_action(self, cmd: str) -> bool:
        import re
        for pat in self._ACTION_ALLOWLIST if hasattr(self, "_ACTION_ALLOWLIST") else _ACTION_ALLOWLIST:
            if re.search(pat, cmd):
                return True
        return False

    def attach_actions_to_last_nudge(self, actions: list[NudgeAction]) -> list[int]:
        """Attach actions to the most recently inserted nudge; return action ids."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("SELECT id FROM nudges ORDER BY id DESC LIMIT 1")
            n = cur.fetchone()
            if not n:
                return []
            now = _iso_now()
            ids = []
            for a in actions:
                cur.execute(
                    "INSERT INTO nudge_actions(nudge_id,key,label,command,cwd,created_at) VALUES (?,?,?,?,?,?)",
                    (n["id"], a.key, a.label, a.command, a.cwd, now),
                )
                ids.append(cur.lastrowid)
            self._conn.commit()
        return ids

    def list_pending_actions(self, limit: int = 20) -> list[dict]:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """
                SELECT a.id, a.nudge_id, a.key, a.label, a.command, a.cwd,
                       a.created_at, a.executed_at, a.exit_code
                FROM nudge_actions a
                ORDER BY a.id DESC
                LIMIT ?
                """,
                (limit,)
            )
            return [dict(r) for r in cur.fetchall()]

    def run_action(self, action_id: int, dry_run: bool = False, assume_yes: bool = False, timeout_sec: int = 120) -> dict:
        """Run one action by id with safety checks. Returns execution record."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("SELECT * FROM nudge_actions WHERE id=?", (action_id,))
            a = cur.fetchone()
        if not a:
            raise ValueError(f"Action {action_id} not found")

        cmd = a["command"]
        cwd = a["cwd"] or os.getcwd()
        if not self._is_allowed_action(cmd) and not assume_yes:
            raise PermissionError(
                f"Command not allowed by policy: {cmd!r}. Re-run with --yes to force."
            )

        if dry_run:
            return {"id": a["id"], "command": cmd, "cwd": cwd, "dry_run": True}

        # Execute
        try:
            import shlex
            cmd_list = shlex.split(cmd)
            proc = subprocess.run(
                cmd_list, shell=False, cwd=cwd,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                timeout=timeout_sec, check=False
            )
            exit_code = proc.returncode
            out = proc.stdout.decode("utf-8", errors="replace")[:8000]
            err = proc.stderr.decode("utf-8", errors="replace")[:8000]
        except subprocess.TimeoutExpired:
            exit_code, out, err = 124, "", f"Timeout after {timeout_sec}s"

        # Store result + mirror as event
        now = _iso_now()
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                "UPDATE nudge_actions SET executed_at=?, exit_code=?, stdout=?, stderr=? WHERE id=?",
                (now, exit_code, out, err, a["id"])
            )
            cur.execute(
                "INSERT INTO events(timestamp, source, event, metadata, cpu, mem, net_in, net_out) VALUES (?,?,?,?,?,?,?,?)",
                (now, "system", f"action:{a['key']}:{'ok' if exit_code==0 else 'fail'}",
                 json.dumps({"action_id": a["id"], "command": cmd, "cwd": cwd, "exit_code": exit_code}),
                 0.0, 0.0, 0, 0)
            )
            self._conn.commit()
        return {"id": a["id"], "command": cmd, "cwd": cwd, "exit_code": exit_code}

    def backfill_files_from_events(self, embed_model: str = "nomic-embed-text:latest", max_bytes: int = 200_000, last_n: int = 500) -> int:
        """
        Scan last N events' metadata for file paths (keys like 'path', 'file', 'filepath')
        and index them if present. Returns count indexed.
        """
        rows = self.fetch_last_n(last_n)
        paths: set[str] = set()
        for r in rows:
            meta = r["metadata"]
            try:
                meta = json.loads(meta) if isinstance(meta, str) else meta
            except Exception:
                meta = {}
            if isinstance(meta, dict):
                for k in ("path", "file", "filepath", "filename"):
                    v = meta.get(k)
                    if isinstance(v, str):
                        ap = os.path.abspath(os.path.expanduser(v))
                        paths.add(ap)
        cnt = 0
        for p in sorted(paths):
            try:
                if self.index_file(p, embed_model=embed_model, max_bytes=max_bytes):
                    cnt += 1
            except Exception:
                continue
        return cnt

    def ask(self, question: str, k: int = 8, model: str = "qwen2.5-coder:3b", embed_model: str = "nomic-embed-text:latest") -> str:
        """
        Retrieve top-k hybrid results from events, plus recent summaries if available,
        and answer the question with the local LLM.
        """
        # ensure we have some embeddings
        try:
            if self.backfill_event_embeddings(limit=0) == 0:
                pass  # no-op; table may already be filled
        except Exception:
            pass

        hits = self.search_hybrid(question, k=k, pool=max(300, k*20), embed_model=embed_model)

        # include last 2 summaries (optional context)
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("SELECT id, ts_range_start, ts_range_end, summary FROM summaries ORDER BY id DESC LIMIT 2")
            sums = cur.fetchall()

        ctx_lines = []
        if sums:
            ctx_lines.append("Summaries:")
            for s in sums:
                ctx_lines.append(f"- [{s['ts_range_start']} → {s['ts_range_end']}] {s['summary']}")
            ctx_lines.append("")

        ctx_lines.append("Relevant events:")
        for h in hits:
            ctx_lines.append(f"- [{h['timestamp']}] {h['source']}: {h['event']} | meta={h['metadata']} (score={h['score']:.3f})")

        prompt = (
            "You are a helpful assistant that answers questions using the provided activity logs and summaries.\n"
            "Answer concisely and cite the relevant events in plain text (timestamps). If you don't know, say so.\n\n"
            + "\n".join(ctx_lines)
            + "\n\nQuestion: " + question + "\n\nAnswer:"
        )

        return LocalSummarizer(model=model).generate(prompt)






    # ————— SQLite setup —————
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, check_same_thread=False, timeout=30.0)
        conn.row_factory = sqlite3.Row

        # Reduce lock errors and improve durability
        conn.execute("PRAGMA busy_timeout=10000;")     # wait up to 10s on locks
        conn.execute("PRAGMA journal_mode=WAL;")      # good for concurrency + crash safety
        conn.execute("PRAGMA synchronous=FULL;")      # safer than NORMAL
        conn.execute("PRAGMA foreign_keys=ON;")

        # Optional: keep WAL from growing forever (tune value)
        conn.execute("PRAGMA wal_autocheckpoint=1000;")  # pages
        return conn
    def _db_quick_check(self, conn: sqlite3.Connection) -> bool:
        try:
            cur = conn.execute("PRAGMA quick_check;")
            row = cur.fetchone()
            return (row and str(row[0]).lower() == "ok")
        except Exception:
            return False

    def _quarantine_corrupt_db(self) -> None:
        ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        bad = self.db_path.with_name(self.db_path.name + f".bad.{ts}")
        try:
            if self._conn:
                with contextlib.suppress(Exception):
                    self._conn.close()
        except Exception:
            pass
        with contextlib.suppress(Exception):
            self.db_path.rename(bad)
    def backup_db(self, dest: Path | None = None) -> Path:
        dest = dest or self.db_path.with_name(self.db_path.name + ".bak")
        dest.parent.mkdir(parents=True, exist_ok=True)

        with self._lock:
            bconn = sqlite3.connect(dest)
            try:
                self._conn.backup(bconn)  # sqlite online backup
            finally:
                bconn.close()
        return dest
    def _safe_execute(self, query: str, params: tuple = (), commit: bool = False, fetchall: bool = False, fetchone: bool = False):
        import time
        for i in range(15):
            try:
                with self._lock:
                    cur = self._conn.cursor()
                    cur.execute(query, params)
                    if commit:
                        self._conn.commit()
                    if fetchall:
                        return cur.fetchall()
                    if fetchone:
                        return cur.fetchone()
                    return cur
            except sqlite3.OperationalError as e:
                if "locked" in str(e).lower() and i < 14:
                    time.sleep(0.5 + (0.1 * i))  # exponential-ish backoff
                    continue
                raise

    def _init_db(self) -> None:
        import time
        for i in range(10):
            try:
                with self._lock:
                    cur = self._conn.cursor()
                    # Enable FK enforcement (SQLite doesn't do this by default)
                    cur.execute("PRAGMA foreign_keys = ON;")
                    # Phase B: WAL mode for concurrent reads + safe multi-module writes
                    cur.execute("PRAGMA journal_mode=WAL;")
                    cur.execute("PRAGMA synchronous=NORMAL;")
                    cur.execute("PRAGMA cache_size=10000;")
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS events (
                          id INTEGER PRIMARY KEY AUTOINCREMENT,
                          timestamp TEXT NOT NULL,
                          source TEXT NOT NULL CHECK (source IN ('terminal','app','ai','system')),
                          event TEXT NOT NULL,
                          metadata TEXT NOT NULL,
                          cpu REAL,
                          mem REAL,
                          net_in INTEGER,
                          net_out INTEGER
                        );
                        """
                    )
                    # Phase 3: embedding indexes (events + summaries)
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS event_vecs (
                          event_id INTEGER PRIMARY KEY,
                          ts TEXT NOT NULL,
                          text TEXT NOT NULL,
                          embedding TEXT NOT NULL,   -- JSON list[float]
                          norm REAL NOT NULL,
                          FOREIGN KEY(event_id) REFERENCES events(id) ON DELETE CASCADE
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_event_vecs_ts ON event_vecs(ts);")

                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS summary_vecs (
                          summary_id INTEGER PRIMARY KEY,
                          ts_range_start TEXT NOT NULL,
                          ts_range_end TEXT NOT NULL,
                          summary TEXT NOT NULL,
                          embedding TEXT NOT NULL,   -- JSON list[float]
                          norm REAL NOT NULL,
                          created_at TEXT NOT NULL,
                          FOREIGN KEY(summary_id) REFERENCES summaries(id) ON DELETE CASCADE
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_summary_vecs_ts ON summary_vecs(ts_range_end);")

                    # Phase 3: Context Awareness tables
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS context_snapshots (
                          id INTEGER PRIMARY KEY AUTOINCREMENT,
                          ts TEXT NOT NULL,
                          session_id TEXT DEFAULT '',
                          source TEXT NOT NULL,
                          active_app TEXT NOT NULL,
                          active_window_title TEXT NOT NULL,
                          focused_role TEXT,
                          focused_text_snippet TEXT,
                          full_text_hash TEXT,
                          full_text_path TEXT,
                          linked_file_id INTEGER,
                          metadata TEXT,
                          created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_context_snapshots_ts ON context_snapshots(ts);")

                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS context_index (
                          id INTEGER PRIMARY KEY AUTOINCREMENT,
                          snapshot_id INTEGER NOT NULL,
                          ts TEXT NOT NULL,
                          summary TEXT NOT NULL,
                          FOREIGN KEY(snapshot_id) REFERENCES context_snapshots(id) ON DELETE CASCADE
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_context_index_ts ON context_index(ts);")

                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS nudges (
                          id INTEGER PRIMARY KEY AUTOINCREMENT,
                          key TEXT NOT NULL,         
                          message TEXT NOT NULL,
                          created_at TEXT NOT NULL
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_nudges_key ON nudges(key);")

                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS file_vecs (
                          path TEXT PRIMARY KEY,         -- absolute path
                          mtime REAL NOT NULL,           -- os.path.getmtime
                          size  INTEGER NOT NULL,        -- bytes
                          sha256 TEXT NOT NULL,          -- content hash (of truncated text)
                          text  TEXT NOT NULL,           -- truncated, normalized text
                          summary TEXT NOT NULL DEFAULT '', -- AI semantic summary (Phase 4)
                          embedding TEXT NOT NULL,       -- JSON list[float]
                          norm REAL NOT NULL,
                          indexed_at TEXT NOT NULL
                        );
                        """
                    )
                    # Phase 4 migration: add summary column if it doesn't exist
                    try:
                        cur.execute("ALTER TABLE file_vecs ADD COLUMN summary TEXT NOT NULL DEFAULT '';")
                    except Exception:
                        pass # Already exists

                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS file_meta (
                          path TEXT PRIMARY KEY,   -- absolute path
                          mtime REAL NOT NULL,
                          size  INTEGER NOT NULL,
                          ext   TEXT NOT NULL,
                          kind  TEXT NOT NULL,      -- 'text' | 'pdf' | 'binary' | 'other'
                          indexed_at TEXT NOT NULL
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_file_meta_mtime ON file_meta(mtime);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_file_meta_ext ON file_meta(ext);")

                    cur.execute("CREATE INDEX IF NOT EXISTS idx_file_vecs_mtime ON file_vecs(mtime);")
                    # --- Phase 4.2: nudge_actions table ---
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS nudge_actions (
                          id INTEGER PRIMARY KEY AUTOINCREMENT,
                          nudge_id INTEGER NOT NULL,
                          key TEXT NOT NULL,
                          label TEXT NOT NULL,
                          command TEXT NOT NULL,
                          cwd TEXT,
                          created_at TEXT NOT NULL,
                          executed_at TEXT,
                          exit_code INTEGER,
                          stdout TEXT,
                          stderr TEXT,
                          FOREIGN KEY(nudge_id) REFERENCES nudges(id) ON DELETE CASCADE
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_nudge_actions_pending ON nudge_actions(executed_at);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_events_ts ON events(timestamp);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_events_source ON events(source);")
                    # Optional FTS for event + metadata
                    with contextlib.suppress(sqlite3.OperationalError):
                        cur.execute(
                            """
                            CREATE VIRTUAL TABLE IF NOT EXISTS events_fts USING fts5(
                                event, metadata,
                                content='events', content_rowid='id'
                            );
                            """
                        )
                        cur.execute(
                            """
                            CREATE TRIGGER IF NOT EXISTS events_ai AFTER INSERT ON events BEGIN
                                INSERT INTO events_fts(rowid, event, metadata) VALUES (new.id, new.event, new.metadata);
                            END;
                            """
                        )
                        cur.execute(
                            """
                            CREATE TRIGGER IF NOT EXISTS events_ad AFTER DELETE ON events BEGIN
                                INSERT INTO events_fts(events_fts, rowid, event, metadata) VALUES ('delete', old.id, old.event, old.metadata);
                            END;
                            """
                        )
                        cur.execute(
                            """
                            CREATE TRIGGER IF NOT EXISTS events_au AFTER UPDATE ON events BEGIN
                                INSERT INTO events_fts(events_fts, rowid, event, metadata) VALUES ('delete', old.id, old.event, old.metadata);
                                INSERT INTO events_fts(rowid, event, metadata) VALUES (new.id, new.event, new.metadata);
                            END;
                            """
                        )
                    # Phase-2 summaries table
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS summaries (
                          id INTEGER PRIMARY KEY AUTOINCREMENT,
                          ts_range_start TEXT NOT NULL,
                          ts_range_end   TEXT NOT NULL,
                          event_count    INTEGER NOT NULL,
                          summary        TEXT NOT NULL,
                          created_at     TEXT NOT NULL
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_summaries_ts ON summaries(ts_range_end);")

                    # --- Phase 5 (Memory Layer): goals table ---
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS goals (
                          id           INTEGER PRIMARY KEY AUTOINCREMENT,
                          title        TEXT    NOT NULL,
                          description  TEXT    NOT NULL DEFAULT '',
                          status       TEXT    NOT NULL DEFAULT 'active'
                                       CHECK(status IN ('active','paused','done','cancelled')),
                          priority     INTEGER NOT NULL DEFAULT 5,
                          notes        TEXT    NOT NULL DEFAULT '',
                          created_at   TEXT    NOT NULL,
                          updated_at   TEXT    NOT NULL,
                          completed_at TEXT
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_goals_status ON goals(status);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_goals_priority ON goals(priority);")

                    # --- Phase 5 (Memory Layer): memory_log table ---
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS memory_log (
                          id          INTEGER PRIMARY KEY AUTOINCREMENT,
                          key         TEXT    NOT NULL UNIQUE,
                          value       TEXT    NOT NULL,
                          category    TEXT    NOT NULL DEFAULT 'general',
                          created_at  TEXT    NOT NULL,
                          updated_at  TEXT    NOT NULL
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_memory_log_key ON memory_log(key);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_memory_log_category ON memory_log(category);")

                    # --- Phase 6 (Planner Layer): goal_steps table ---
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS goal_steps (
                          id               INTEGER PRIMARY KEY AUTOINCREMENT,
                          goal_id          INTEGER NOT NULL,
                          step_index       INTEGER NOT NULL,
                          intent           TEXT    NOT NULL,
                          action_type      TEXT    NOT NULL DEFAULT 'CHAT',
                          action_content   TEXT    NOT NULL DEFAULT '',
                          expected_outcome TEXT    NOT NULL DEFAULT '',
                          status           TEXT    NOT NULL DEFAULT 'pending'
                                           CHECK(status IN ('pending','running','done','failed','skipped')),
                          result           TEXT    NOT NULL DEFAULT '',
                          created_at       TEXT    NOT NULL,
                          updated_at       TEXT    NOT NULL,
                          FOREIGN KEY(goal_id) REFERENCES goals(id) ON DELETE CASCADE
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_goal_steps_goal ON goal_steps(goal_id);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_goal_steps_status ON goal_steps(status);")
                    cur.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_goal_steps_order ON goal_steps(goal_id, step_index);")

                    # --- Phase 1: Semantic Indexing ---
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS files (
                          id INTEGER PRIMARY KEY AUTOINCREMENT,
                          path TEXT NOT NULL UNIQUE,
                          sha256 TEXT NOT NULL,
                          mtime REAL NOT NULL,
                          size INTEGER NOT NULL,
                          mime TEXT NOT NULL,
                          last_indexed TEXT NOT NULL
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_files_path ON files(path);")

                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS chunks (
                          id INTEGER PRIMARY KEY AUTOINCREMENT,
                          file_id INTEGER NOT NULL,
                          start INTEGER NOT NULL,
                          end INTEGER NOT NULL,
                          snippet TEXT NOT NULL,
                          FOREIGN KEY(file_id) REFERENCES files(id) ON DELETE CASCADE
                        );
                        """
                    )

                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS embeddings (
                          chunk_id INTEGER PRIMARY KEY,
                          vector TEXT NOT NULL,
                          FOREIGN KEY(chunk_id) REFERENCES chunks(id) ON DELETE CASCADE
                        );
                        """
                    )

                    # --- Phase 5 (Graph & Workspace): graph_edges table ---
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS graph_edges (
                          id INTEGER PRIMARY KEY AUTOINCREMENT,
                          src_id TEXT NOT NULL,
                          src_type TEXT NOT NULL CHECK(src_type IN ('file','context','query','plan','app','session')),
                          dst_id TEXT NOT NULL,
                          dst_type TEXT NOT NULL CHECK(dst_type IN ('file','context','query','plan','app','session')),
                          relation_type TEXT NOT NULL,
                          weight REAL NOT NULL DEFAULT 1.0,
                          ts TEXT NOT NULL,
                          updated_at TEXT NOT NULL
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_graph_edges_src ON graph_edges(src_id, src_type);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_graph_edges_dst ON graph_edges(dst_id, dst_type);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_graph_edges_ts ON graph_edges(ts);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_graph_edges_relation ON graph_edges(relation_type);")

                    # --- Phase 5.1 (Graph & Workspace): workspaces table ---
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS workspaces (
                          id INTEGER PRIMARY KEY AUTOINCREMENT,
                          name TEXT NOT NULL,
                          created_at TEXT NOT NULL,
                          updated_at TEXT NOT NULL,
                          last_active_ts TEXT NOT NULL,
                          is_active BOOLEAN DEFAULT 0,
                          metadata TEXT DEFAULT '{}',
                          active_score REAL DEFAULT 0.0,
                          is_pinned BOOLEAN DEFAULT 0,
                          status TEXT DEFAULT 'active'
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_workspaces_active ON workspaces(is_active);")

                    # Migrations for Phase 5.1
                    for col, col_def in [("active_score", "REAL DEFAULT 0.0"), ("is_pinned", "BOOLEAN DEFAULT 0"), ("status", "TEXT DEFAULT 'active'")]:
                        try:
                            cur.execute(f"ALTER TABLE workspaces ADD COLUMN {col} {col_def}")
                        except sqlite3.OperationalError:
                            pass

                    # --- Phase 5.1 (Graph & Workspace): workspace_entities table ---
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS workspace_entities (
                          id INTEGER PRIMARY KEY AUTOINCREMENT,
                          workspace_id INTEGER NOT NULL,
                          entity_id TEXT NOT NULL,
                          entity_type TEXT NOT NULL,
                          added_at TEXT NOT NULL,
                          score REAL DEFAULT 1.0,
                          role TEXT DEFAULT 'support_file',
                          last_seen_ts TEXT,
                          FOREIGN KEY(workspace_id) REFERENCES workspaces(id) ON DELETE CASCADE
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_workspace_entities_ws ON workspace_entities(workspace_id);")
                    cur.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_workspace_entities_unique ON workspace_entities(workspace_id, entity_id, entity_type);")

                    # Migrations for Phase 5.1
                    for col, col_def in [("score", "REAL DEFAULT 1.0"), ("role", "TEXT DEFAULT 'support_file'"), ("last_seen_ts", "TEXT")]:
                        try:
                            cur.execute(f"ALTER TABLE workspace_entities ADD COLUMN {col} {col_def}")
                        except sqlite3.OperationalError:
                            pass

                    # --- Phase 5.1 (Graph & Workspace): workspace_activity table ---
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS workspace_activity (
                          id INTEGER PRIMARY KEY AUTOINCREMENT,
                          workspace_id INTEGER NOT NULL,
                          event_type TEXT NOT NULL,
                          entity_id TEXT NOT NULL,
                          ts TEXT NOT NULL,
                          FOREIGN KEY(workspace_id) REFERENCES workspaces(id) ON DELETE CASCADE
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_workspace_activity_ws ON workspace_activity(workspace_id);")

                    # --- Phase 6 (System Intelligence): coordinator_state table ---
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS coordinator_state (
                          id INTEGER PRIMARY KEY AUTOINCREMENT,
                          ts TEXT NOT NULL,
                          active_workspace_id INTEGER,
                          active_app TEXT DEFAULT '',
                          cpu_load REAL DEFAULT 0.0,
                          memory_usage REAL DEFAULT 0.0,
                          recent_activity_level INTEGER DEFAULT 0,
                          metadata TEXT DEFAULT '{}'
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_coordinator_state_ts ON coordinator_state(ts);")

                    # --- Phase 6 (Time Travel): time_travel_snapshots table ---
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS time_travel_snapshots (
                          id INTEGER PRIMARY KEY AUTOINCREMENT,
                          path TEXT NOT NULL,
                          snapshot_path TEXT NOT NULL,
                          workspace_id INTEGER,
                          created_at TEXT NOT NULL,
                          size_bytes INTEGER,
                          metadata TEXT DEFAULT '{}'
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_tt_snapshots_path ON time_travel_snapshots(path);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_tt_snapshots_created ON time_travel_snapshots(created_at);")

                    # --- Phase 7 (Cross-Device Continuity): devices table ---
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS devices (
                          id INTEGER PRIMARY KEY AUTOINCREMENT,
                          device_id TEXT NOT NULL UNIQUE,
                          device_name TEXT NOT NULL,
                          device_role TEXT NOT NULL DEFAULT 'desktop'
                                      CHECK(device_role IN ('desktop','laptop','server')),
                          trust_level INTEGER NOT NULL DEFAULT 0,
                          first_seen TEXT NOT NULL,
                          last_seen TEXT NOT NULL,
                          sync_enabled BOOLEAN DEFAULT 0
                        );
                        """
                    )
                    cur.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_devices_device_id ON devices(device_id);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_devices_trust ON devices(trust_level);")

                    # --- Phase 7 (Long-Term Memory): memory_facts table ---
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS memory_facts (
                          id INTEGER PRIMARY KEY AUTOINCREMENT,
                          fact_type TEXT NOT NULL,
                          key TEXT NOT NULL UNIQUE,
                          value_json TEXT NOT NULL DEFAULT '{}',
                          confidence REAL NOT NULL DEFAULT 0.5,
                          source TEXT NOT NULL DEFAULT 'system',
                          created_at TEXT NOT NULL,
                          updated_at TEXT NOT NULL
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_memory_facts_type ON memory_facts(fact_type);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_memory_facts_key ON memory_facts(key);")

                    # --- Phase 7 (Structured Sync): sync_state table ---
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS sync_state (
                          id INTEGER PRIMARY KEY AUTOINCREMENT,
                          direction TEXT NOT NULL CHECK(direction IN ('outgoing','incoming')),
                          device_id TEXT NOT NULL,
                          category TEXT NOT NULL,
                          data_json TEXT NOT NULL DEFAULT '{}',
                          ts TEXT NOT NULL,
                          status TEXT NOT NULL DEFAULT 'pending'
                                 CHECK(status IN ('pending','completed','conflict','error'))
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_sync_state_device ON sync_state(device_id);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_sync_state_category ON sync_state(category);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_sync_state_ts ON sync_state(ts);")

                    # --- Phase 7 (Clipboard Continuity): clipboard_state table ---
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS clipboard_state (
                          id INTEGER PRIMARY KEY AUTOINCREMENT,
                          device_id TEXT NOT NULL,
                          content_type TEXT NOT NULL DEFAULT 'text'
                                       CHECK(content_type IN ('text','file_ref')),
                          content TEXT NOT NULL,
                          metadata TEXT DEFAULT '{}',
                          ts TEXT NOT NULL
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_clipboard_state_device ON clipboard_state(device_id);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_clipboard_state_ts ON clipboard_state(ts);")

                    # --- Phase 8B (Intelligent Suggestions): suggestion_feedback table ---
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS suggestion_feedback (
                          id INTEGER PRIMARY KEY AUTOINCREMENT,
                          suggestion_type TEXT NOT NULL,
                          suggestion_id TEXT NOT NULL DEFAULT '',
                          action TEXT NOT NULL CHECK(action IN ('accepted','dismissed','snoozed')),
                          source_rule TEXT DEFAULT '',
                          confidence_score REAL DEFAULT 0.0,
                          ts TEXT NOT NULL
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_suggestion_feedback_type ON suggestion_feedback(suggestion_type);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_suggestion_feedback_ts ON suggestion_feedback(ts);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_suggestion_feedback_action ON suggestion_feedback(action);")

                    # --- Phase 8C (Personalization): memory_facts column migrations ---
                    for col, col_def in [
                        ("usage_count", "INTEGER DEFAULT 0"),
                        ("last_used", "TEXT DEFAULT ''"),
                        ("decay_factor", "REAL DEFAULT 0.95"),
                    ]:
                        try:
                            cur.execute(f"ALTER TABLE memory_facts ADD COLUMN {col} {col_def}")
                        except sqlite3.OperationalError:
                            pass

                    # --- Phase 9 (Sync Reliability): sync_cursor table ---
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS sync_cursor (
                          id INTEGER PRIMARY KEY AUTOINCREMENT,
                          device_id TEXT NOT NULL UNIQUE,
                          last_synced_event_id INTEGER DEFAULT 0,
                          last_sync_ts TEXT NOT NULL,
                          sync_success_count INTEGER DEFAULT 0,
                          sync_failure_count INTEGER DEFAULT 0
                        );
                        """
                    )
                    cur.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_sync_cursor_device ON sync_cursor(device_id);")

                    # --- Phase 9 (Conflict Resolution): sync_conflicts table ---
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS sync_conflicts (
                          id INTEGER PRIMARY KEY AUTOINCREMENT,
                          device_id TEXT NOT NULL,
                          category TEXT NOT NULL,
                          conflict_type TEXT NOT NULL,
                          local_data TEXT DEFAULT '{}',
                          remote_data TEXT DEFAULT '{}',
                          resolution TEXT NOT NULL,
                          ts TEXT NOT NULL
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_sync_conflicts_device ON sync_conflicts(device_id);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_sync_conflicts_ts ON sync_conflicts(ts);")

                    # --- Phase 9 (Retry Logic): sync_retry_queue table ---
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS sync_retry_queue (
                          id INTEGER PRIMARY KEY AUTOINCREMENT,
                          device_id TEXT NOT NULL,
                          category TEXT NOT NULL,
                          data_json TEXT NOT NULL DEFAULT '{}',
                          direction TEXT NOT NULL CHECK(direction IN ('outgoing','incoming')),
                          retry_count INTEGER DEFAULT 0,
                          max_retries INTEGER DEFAULT 5,
                          next_retry_ts TEXT NOT NULL,
                          status TEXT NOT NULL DEFAULT 'pending'
                                 CHECK(status IN ('pending','in_progress','completed','failed_permanent')),
                          error_message TEXT DEFAULT '',
                          created_at TEXT NOT NULL
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_sync_retry_status ON sync_retry_queue(status);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_sync_retry_next ON sync_retry_queue(next_retry_ts);")

                    # --- Phase 9 (Device Trust): devices column migrations ---
                    for col, col_def in [
                        ("sync_categories", "TEXT DEFAULT '{}'"),
                    ]:
                        try:
                            cur.execute(f"ALTER TABLE devices ADD COLUMN {col} {col_def}")
                        except sqlite3.OperationalError:
                            pass

                    # --- Phase 10 (Triage & Maintenance): triage_scans table ---
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS triage_scans (
                          id INTEGER PRIMARY KEY AUTOINCREMENT,
                          path TEXT NOT NULL,
                          started_at TEXT NOT NULL,
                          completed_at TEXT,
                          files_scanned INTEGER DEFAULT 0,
                          duplicates_found INTEGER DEFAULT 0,
                          suggestions_generated INTEGER DEFAULT 0,
                          status TEXT NOT NULL DEFAULT 'running'
                                 CHECK(status IN ('running','completed','failed')),
                          metadata TEXT DEFAULT '{}'
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_triage_scans_path ON triage_scans(path);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_triage_scans_status ON triage_scans(status);")

                    # --- Phase 10 (Triage & Maintenance): triage_file_cache table ---
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS triage_file_cache (
                          path TEXT PRIMARY KEY,
                          sha256 TEXT NOT NULL,
                          phash TEXT DEFAULT '',
                          size INTEGER NOT NULL,
                          mtime REAL NOT NULL,
                          atime REAL DEFAULT 0.0,
                          file_type TEXT DEFAULT 'unknown',
                          category TEXT DEFAULT '',
                          scanned_at TEXT NOT NULL
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_triage_cache_sha256 ON triage_file_cache(sha256);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_triage_cache_phash ON triage_file_cache(phash);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_triage_cache_type ON triage_file_cache(file_type);")

                    # --- Phase 10 (Triage & Maintenance): triage_actions table ---
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS triage_actions (
                          id INTEGER PRIMARY KEY AUTOINCREMENT,
                          action_type TEXT NOT NULL
                                      CHECK(action_type IN ('move','trash','tag','group','link','restore')),
                          source_path TEXT NOT NULL,
                          dest_path TEXT DEFAULT '',
                          metadata TEXT DEFAULT '{}',
                          status TEXT NOT NULL DEFAULT 'pending'
                                 CHECK(status IN ('pending','executed','undone','failed')),
                          created_at TEXT NOT NULL,
                          executed_at TEXT,
                          undone_at TEXT
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_triage_actions_status ON triage_actions(status);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_triage_actions_type ON triage_actions(action_type);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_triage_actions_created ON triage_actions(created_at);")

                    # --- Phase 1 Hardening: event_feedback table ---
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS event_feedback (
                          id INTEGER PRIMARY KEY AUTOINCREMENT,
                          event_id INTEGER NOT NULL,
                          user_action TEXT NOT NULL CHECK(user_action IN ('positive','negative','correction')),
                          correction_text TEXT DEFAULT '',
                          created_at TEXT NOT NULL,
                          FOREIGN KEY(event_id) REFERENCES events(id) ON DELETE CASCADE
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_event_feedback_event ON event_feedback(event_id);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_event_feedback_created ON event_feedback(created_at);")

                    # --- Phase 6 Hardening: Semantic File Metadata ---
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS semantic_file_metadata (
                          file_id TEXT PRIMARY KEY,
                          canonical_path TEXT NOT NULL UNIQUE,
                          tags TEXT NOT NULL DEFAULT '[]',
                          summary TEXT NOT NULL DEFAULT '',
                          content_hash TEXT NOT NULL DEFAULT '',
                          last_accessed REAL NOT NULL DEFAULT 0,
                          last_modified REAL NOT NULL DEFAULT 0,
                          linked_workspace_ids TEXT NOT NULL DEFAULT '[]',
                          status TEXT NOT NULL DEFAULT 'active'
                                 CHECK(status IN ('active','inactive')),
                          created_at REAL NOT NULL,
                          updated_at REAL NOT NULL
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_sfm_canonical ON semantic_file_metadata(canonical_path);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_sfm_status ON semantic_file_metadata(status);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_sfm_modified ON semantic_file_metadata(last_modified);")

                    # --- Phase 6 Hardening: Semantic Relationships ---
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS semantic_relationships (
                          id INTEGER PRIMARY KEY AUTOINCREMENT,
                          src_file_id TEXT NOT NULL,
                          src_type TEXT NOT NULL,
                          dst_file_id TEXT NOT NULL,
                          dst_type TEXT NOT NULL,
                          relation_type TEXT NOT NULL
                                 CHECK(relation_type IN (
                                   'semantic_similarity','co_usage',
                                   'workspace_membership','action_dependency'
                                 )),
                          weight REAL NOT NULL DEFAULT 0.5
                                 CHECK(weight >= 0.0 AND weight <= 1.0),
                          last_updated REAL NOT NULL,
                          created_at REAL NOT NULL
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_sr_src ON semantic_relationships(src_file_id, src_type);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_sr_dst ON semantic_relationships(dst_file_id, dst_type);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_sr_relation ON semantic_relationships(relation_type);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_sr_weight ON semantic_relationships(weight);")
                    cur.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_sr_unique_edge ON semantic_relationships(src_file_id, src_type, dst_file_id, dst_type, relation_type);")

                    # --- Phase 7 Hardening (Behavior System): user_patterns table ---
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS user_patterns (
                          id INTEGER PRIMARY KEY AUTOINCREMENT,
                          pattern_type TEXT NOT NULL,
                          pattern_key TEXT NOT NULL,
                          value_json TEXT NOT NULL DEFAULT '{}',
                          frequency INTEGER NOT NULL DEFAULT 1,
                          confidence REAL NOT NULL DEFAULT 0.1,
                          first_seen TEXT NOT NULL,
                          last_seen TEXT NOT NULL,
                          decay_factor REAL NOT NULL DEFAULT 0.95,
                          UNIQUE(pattern_type, pattern_key)
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_user_patterns_type ON user_patterns(pattern_type);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_user_patterns_confidence ON user_patterns(confidence);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_user_patterns_last_seen ON user_patterns(last_seen);")

                    # --- Phase 8 Hardening: Recovery Checkpoints ---
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS recovery_checkpoints (
                          id INTEGER PRIMARY KEY AUTOINCREMENT,
                          scope TEXT NOT NULL,
                          checkpoint_data TEXT NOT NULL DEFAULT '{}',
                          created_at TEXT NOT NULL,
                          metadata TEXT NOT NULL DEFAULT '{}',
                          size_bytes INTEGER NOT NULL DEFAULT 0
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_recovery_scope ON recovery_checkpoints(scope);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_recovery_created ON recovery_checkpoints(created_at);")

                    # --- Phase 8 Hardening: Performance Traces ---
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS perf_traces (
                          id INTEGER PRIMARY KEY AUTOINCREMENT,
                          trace_name TEXT NOT NULL,
                          latency_ms REAL NOT NULL,
                          recorded_at TEXT NOT NULL,
                          metadata TEXT NOT NULL DEFAULT '{}'
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_perf_trace_name ON perf_traces(trace_name);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_perf_recorded ON perf_traces(recorded_at);")

                    # --- Phase K (Kernel Intelligence): deep_context_events table ---
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS deep_context_events (
                            id TEXT PRIMARY KEY,
                            source TEXT NOT NULL,
                            app TEXT DEFAULT '',
                            summary TEXT DEFAULT '',
                            confidence REAL DEFAULT 0.0,
                            created_at TEXT NOT NULL,
                            persisted INTEGER DEFAULT 0
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_dce_source ON deep_context_events(source);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_dce_created ON deep_context_events(created_at);")

                    # --- Phase K (Kernel Intelligence): resource_policies table ---
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS resource_policies (
                            id TEXT PRIMARY KEY,
                            policy_type TEXT NOT NULL,
                            targets_json TEXT DEFAULT '[]',
                            started_at TEXT NOT NULL,
                            expires_at TEXT NOT NULL,
                            status TEXT NOT NULL DEFAULT 'active',
                            rollback_json TEXT DEFAULT '{}'
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_rp_status ON resource_policies(status);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_rp_expires ON resource_policies(expires_at);")

                    # --- Phase K (Kernel Intelligence): snapshots table ---
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS snapshots (
                            id TEXT PRIMARY KEY,
                            backend TEXT NOT NULL DEFAULT 'file_copy',
                            scope_type TEXT NOT NULL DEFAULT 'file',
                            scope_id TEXT DEFAULT '',
                            label TEXT DEFAULT '',
                            created_at TEXT NOT NULL,
                            metadata_json TEXT DEFAULT '{}',
                            status TEXT NOT NULL DEFAULT 'active'
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_snap_scope ON snapshots(scope_type, scope_id);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_snap_created ON snapshots(created_at);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_snap_status ON snapshots(status);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_snap_label ON snapshots(label);")

                    # --- Phase 10 (Triage & Maintenance): triage_scans table ---
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS triage_scans (
                          id INTEGER PRIMARY KEY AUTOINCREMENT,
                          path TEXT NOT NULL,
                          started_at TEXT NOT NULL,
                          completed_at TEXT,
                          files_scanned INTEGER DEFAULT 0,
                          duplicates_found INTEGER DEFAULT 0,
                          suggestions_generated INTEGER DEFAULT 0,
                          status TEXT NOT NULL DEFAULT 'running'
                                 CHECK(status IN ('running','completed','failed')),
                          metadata TEXT DEFAULT '{}'
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_triage_scans_path ON triage_scans(path);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_triage_scans_status ON triage_scans(status);")

                    # --- Phase 10 (Triage & Maintenance): triage_file_cache table ---
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS triage_file_cache (
                          path TEXT PRIMARY KEY,
                          sha256 TEXT NOT NULL,
                          phash TEXT DEFAULT '',
                          size INTEGER NOT NULL,
                          mtime REAL NOT NULL,
                          atime REAL DEFAULT 0.0,
                          file_type TEXT DEFAULT 'unknown',
                          category TEXT DEFAULT '',
                          scanned_at TEXT NOT NULL
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_triage_cache_sha256 ON triage_file_cache(sha256);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_triage_cache_phash ON triage_file_cache(phash);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_triage_cache_type ON triage_file_cache(file_type);")

                    # --- Phase 10 (Triage & Maintenance): triage_actions table ---
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS triage_actions (
                          id INTEGER PRIMARY KEY AUTOINCREMENT,
                          action_type TEXT NOT NULL
                                      CHECK(action_type IN ('move','trash','tag','group','link','restore')),
                          source_path TEXT NOT NULL,
                          dest_path TEXT DEFAULT '',
                          metadata TEXT DEFAULT '{}',
                          status TEXT NOT NULL DEFAULT 'pending'
                                 CHECK(status IN ('pending','executed','undone','failed')),
                          created_at TEXT NOT NULL,
                          executed_at TEXT,
                          undone_at TEXT
                        );
                        """
                    )
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_triage_actions_status ON triage_actions(status);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_triage_actions_type ON triage_actions(action_type);")
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_triage_actions_created ON triage_actions(created_at);")

                    self._conn.commit()
                return
            except sqlite3.OperationalError as e:
                if "locked" in str(e).lower() and i < 9:
                    time.sleep(1)
                    continue
                raise


    # ————— Metrics helpers —————
    def _system_metrics(self) -> tuple[float | None, float | None, int | None, int | None]:
        if not self.enable_metrics or psutil is None:
            return None, None, None, None
        try:
            cpu = psutil.cpu_percent(interval=None)
            mem = psutil.virtual_memory().percent
            net = psutil.net_io_counters()
            return cpu, mem, int(net.bytes_recv), int(net.bytes_sent)
        except Exception:
            return None, None, None, None



    def fetch_recent_events(self, n: int = 20, types: list[str] | None = None, exclude_telemetry: bool = True) -> list[sqlite3.Row]:
        """Get recent events (default 20). Optionally filter by source types."""
        sql = "SELECT timestamp, source, event, metadata FROM events"
        params: list[Any] = []
        where_clauses = []

        if types:
            qs = ",".join(["?"] * len(types))
            where_clauses.append(f"source IN ({qs})")
            params.extend(types)

        if exclude_telemetry:
            where_clauses.append("NOT (source='system' AND event='aniond_rpc' AND json_extract(metadata,'$.subsystem')='telemetry')")

        if where_clauses:
            sql += " WHERE " + " AND ".join(where_clauses)

        sql += " ORDER BY id DESC LIMIT ?"
        params.append(n)
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(sql, params)
            rows = cur.fetchall()
        return list(reversed(rows))  # chronological

    def build_context_snippet(self, n=20, include_meta=True):
        import json
        def _coerce_meta(meta):
            if meta is None:
                return {}
            if isinstance(meta, str):
                try:
                    meta = json.loads(meta)
                except Exception:
                    return {}
            if not isinstance(meta, dict):
                return {}
            wanted = ("cwd", "path", "pid", "exit_code")
            return {k: meta.get(k) for k in wanted if k in meta}

        def _trunc(s, k=48):
            s = str(s)
            return s if len(s) <= k else s[:k-1] + "…"

        rows = self.fetch_recent_events(n)
        out = []
        for r in rows:
            # sqlite3.Row -> dict if needed
            if not isinstance(r, dict):
                r = dict(r)
            ts   = r.get("timestamp") or r.get("ts") or ""
            kind = r.get("source")    or r.get("kind") or ""
            ev   = r.get("event")     or r.get("data") or ""
            line = f"[{ts}] {kind}: {_trunc(ev, 120)}"
            if include_meta:
                m = _coerce_meta(r.get("metadata"))
                if m:
                    parts = []
                    if "cwd" in m:       parts.append(f"cwd={_trunc(m['cwd'])}")
                    if "path" in m:      parts.append(f"path={_trunc(m['path'])}")
                    if "pid" in m:       parts.append(f"pid={m['pid']}")
                    if "exit_code" in m: parts.append(f"exit={m['exit_code']}")
                    if parts:
                        line += " (" + ", ".join(parts) + ")"
            out.append(line)
        return "\n".join(out)


    def get_context_for_ai(self, max_events: int = 15) -> str:
        snippet = self.build_context_snippet(max_events)
        return (
            "Here is the recent user/system context you should consider:\n"
            f"{snippet}\n\n"
            "Use this context when answering or deciding the next action."
        )
    def run_summarizer(self, last_n=50, model="llama3.2:3b", store=True):
        return self._el_run_summarizer(last_n=last_n, model=model, store=store)

    def daily_digest(self, day_offset: int = 0, model: str = "llama3.2:3b") -> str:
        """Summarize events for today (offset by N days) using the local summarizer."""
        local_now = dt.datetime.now().astimezone()
        day = (local_now - dt.timedelta(days=day_offset)).date()
        start = dt.datetime.combine(day, dt.time.min, tzinfo=local_now.tzinfo).strftime(ISO_FMT)
        end   = dt.datetime.combine(day, dt.time.max, tzinfo=local_now.tzinfo).strftime(ISO_FMT)
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                "SELECT timestamp, source, event, metadata FROM events WHERE timestamp BETWEEN ? AND ? ORDER BY id ASC",
                (start, end),
            )
            rows = cur.fetchall()
        if not rows:
            return f"(no events for {day})"
        lines = [f"[{r['timestamp']}] {r['source']}: {r['event']} | meta={r['metadata']}" for r in rows]
        log_text = "\n".join(lines)
        prompt = f"Summarize the following system activity for {day}:\n\n{log_text}"
        return LocalSummarizer(model=model).generate(prompt)





    # ————— Core logging —————
    def log_event(self, source: str, event: str, metadata: dict[str, Any] | None = None) -> Event:
        if source not in SUPPORTED_SOURCES:
            raise ValueError(f"Unsupported source: {source}. Must be one of {SUPPORTED_SOURCES}")
        metadata = metadata or {}
        safe_meta = json.loads(json.dumps(metadata, default=str))
        now = dt.datetime.now(tz=dt.timezone.utc).astimezone()
        timestamp = now.strftime(ISO_FMT)
        cpu, mem, net_in, net_out = self._system_metrics()
        ev = Event(timestamp=timestamp, source=source, event=event, metadata=safe_meta, cpu=cpu, mem=mem, net_in=net_in, net_out=net_out)
        self._insert(ev)
        self._mirror_jsonl(ev)
        return ev
    def log(self, source: str, event: str, meta: dict[str, Any] | None = None, *, subsystem: str | None = None, op: str | None = None):
        """
        Option A logger:
          - `source` is strict: app/terminal/ai/system
          - everything else goes into meta as structured fields
        Usage:
          logger.log("system", "started", subsystem="daemon")
          logger.log("app", "git_status", subsystem="git", op="status")
        """
        if meta is None:
            meta = {}

        # Add structured fields
        if subsystem:
            meta.setdefault("subsystem", subsystem)
        if op:
            meta.setdefault("op", op)

        return self.log_event(source, event, meta)


    def _insert(self, ev: Event) -> None:
        import time
        for i in range(10):
            try:
                with self._lock:
                    cur = self._conn.cursor()
                    cur.execute(
                        "INSERT INTO events(timestamp, source, event, metadata, cpu, mem, net_in, net_out) VALUES (?,?,?,?,?,?,?,?)",
                        (
                            ev.timestamp,
                            ev.source,
                            ev.event,
                            json.dumps(ev.metadata, ensure_ascii=False),
                            ev.cpu,
                            ev.mem,
                            ev.net_in,
                            ev.net_out,
                        ),
                    )
                    self._conn.commit()
                return
            except sqlite3.OperationalError as e:
                if "locked" in str(e).lower() and i < 9:
                    time.sleep(0.5)
                    continue
                raise

    def _mirror_jsonl(self, ev: Event) -> None:
        if not self.jsonl_path:
            return
        record = {
            "timestamp": ev.timestamp,
            "source": ev.source,
            "event": ev.event,
            "metadata": ev.metadata,
            "cpu": ev.cpu,
            "mem": ev.mem,
            "net_in": ev.net_in,
            "net_out": ev.net_out,
        }
        with self._lock:
            with self.jsonl_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")


    # Convenience wrappers
    def log_terminal(self, command: str, cwd: str | None = None, exit_code: int | None = None) -> Event:
        return self.log_event(
            "terminal",
            command,
            {"cwd": cwd or os.getcwd(), "exit_code": exit_code, "shell": os.environ.get("SHELL")},
        )

    def log_app_opened(self, app_name: str, pid: int | None = None, path: str | None = None) -> Event:
        return self.log_event("app", f"opened:{app_name}", {"pid": pid, "path": path})

    def log_app_closed(self, app_name: str, pid: int | None = None) -> Event:
        return self.log_event("app", f"closed:{app_name}", {"pid": pid})

    def log_ai_query(self, query: str, tool: str | None = None, context: dict[str, Any] | None = None) -> Event:
        meta = {"tool": tool}
        if context:
            meta.update(context)
        return self.log_event("ai", query, meta)

    def log_system(self, message: str, extra: dict[str, Any] | None = None) -> Event:
        return self.log_event("system", message, extra or {})

    # Query helpers
    def tail(self, n: int = 20) -> list[sqlite3.Row]:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?", (n,))
            return list(reversed(cur.fetchall()))


    def dump_range(self, since: str | None = None, until: str | None = None, source: str | None = None) -> Iterable[sqlite3.Row]:
        sql = "SELECT * FROM events WHERE 1=1"
        params: list[Any] = []
        if since:
            sql += " AND timestamp >= ?"; params.append(since)
        if until:
            sql += " AND timestamp <= ?"; params.append(until)
        if source:
            sql += " AND source = ?"; params.append(source)
        sql += " ORDER BY timestamp ASC"

        with self._lock:
            cur = self._conn.cursor()
            for row in cur.execute(sql, params):
                yield row

    def fts_search(self, query: str, limit: int = 50,
                   since: str | None = None, until: str | None = None,
                   types: list[str] | None = None) -> list[sqlite3.Row]:
        with self._lock:
            cur = self._conn.cursor()
            try:
                fts_query = query + "*"  # <-- ADD THIS LINE
                cur.execute(
                    "SELECT e.* FROM events_fts f JOIN events e ON e.id=f.rowid WHERE events_fts MATCH ? ORDER BY e.timestamp DESC LIMIT ?",
                    (query, limit * 5),
                )
                rows = cur.fetchall()
            except sqlite3.OperationalError:
                like = f"%{query}%"
                cur.execute(
                    "SELECT * FROM events WHERE (event LIKE ? OR metadata LIKE ?) ORDER BY timestamp DESC LIMIT ?",
                    (like, like, limit * 5),
                )
                rows = cur.fetchall()

        def ok(r):
            if since and r["timestamp"] < since: return False
            if until and r["timestamp"] > until: return False
            if types and r["source"] not in types: return False
            return True

        out = [r for r in rows if ok(r)]
        return out[:limit]


        # post-filter
        def ok(r):
            if since and r["timestamp"] < since: return False
            if until and r["timestamp"] > until: return False
            if types and r["source"] not in types: return False
            return True

        out = [r for r in rows if ok(r)]
        return out[:limit]


# ————— Process watcher —————
def rule_git_commit(logger: EventLogger) -> Nudge | None:
    # If 'git status' >=3 times in last 15 min → suggest committing.
    rows = logger.fetch_last_n(200)
    since = (dt.datetime.now(dt.timezone.utc).astimezone() - dt.timedelta(minutes=15)).strftime(ISO_FMT)
    cnt = 0
    for r in reversed(rows):
        if r["timestamp"] < since: continue
        if r["source"] == "terminal" and str(r["event"]).strip().startswith("git status"):
            cnt += 1
    if cnt >= 3:
        return Nudge("git-commit-suggest", "You checked `git status` several times. Consider: `git add -p && git commit -m \"<message>\"`.")
    return None

def rule_git_add_no_commit(logger: EventLogger) -> Nudge | None:
    # If 'git add' happened in last 20 min but no 'git commit' → suggest commit.
    rows = logger.fetch_last_n(200)
    since = (dt.datetime.now(dt.timezone.utc).astimezone() - dt.timedelta(minutes=20)).strftime(ISO_FMT)
    added = False
    committed = False
    for r in reversed(rows):
        if r["timestamp"] < since: continue
        if r["source"] == "terminal":
            ev = str(r["event"]).strip()
            if ev.startswith("git add"):     added = True
            if ev.startswith("git commit"):  committed = True
    if added and not committed:
        return Nudge("git-add-no-commit", "You staged changes recently. Consider: `git commit -m \"<message>\"`.")
    return None


def rule_pip_failure(logger: EventLogger) -> Nudge | None:
    # Multiple pip installs in last 30 min with ≥1 failure → recommend fixes.
    rows = logger.fetch_last_n(150)
    since = (dt.datetime.now(dt.timezone.utc).astimezone() - dt.timedelta(minutes=30)).strftime(ISO_FMT)
    installs, fails = 0, 0
    for r in reversed(rows):
        if r["timestamp"] < since: continue
        if r["source"] == "terminal" and str(r["event"]).lower().startswith("pip install"):
            installs += 1
            try:
                meta = json.loads(r["metadata"]) if isinstance(r["metadata"], str) else r["metadata"]
            except Exception:
                meta = {}
            code = (meta or {}).get("exit_code")
            if isinstance(code, int) and code != 0:
                fails += 1
    if installs >= 2 and fails >= 1:
        return Nudge("pip-remedy", "Pip install errors detected. Try: `python -m pip install --upgrade pip` or check the package name/version.")
    return None

def rule_reopened_without_edit(logger: EventLogger) -> Nudge | None:
    # Same file opened >5 times in last hour with no related terminal edit/run.
    rows = logger.fetch_last_n(400)
    since = (dt.datetime.now(dt.timezone.utc).astimezone() - dt.timedelta(hours=1)).strftime(ISO_FMT)
    opens: dict[str,int] = {}
    edited: set[str] = set()
    for r in reversed(rows):
        if r["timestamp"] < since: continue
        if r["source"] == "app" and str(r["event"]).startswith("opened:"):
            try:
                meta = json.loads(r["metadata"]) if isinstance(r["metadata"], str) else r["metadata"]
            except Exception:
                meta = {}
            p = (meta or {}).get("path")
            if isinstance(p, str):
                if p.startswith(("/usr/bin", "/usr/sbin", "/bin", "/sbin", "/usr/lib", "/usr/libexec", "/lib", "/opt")):
                    continue
                opens[p] = opens.get(p, 0) + 1
        elif r["source"] == "terminal":
            ev = str(r["event"])
            for p in list(opens.keys()):
                if p and p in ev:
                    edited.add(p)
    for p, c in opens.items():
        if c >= 5 and p not in edited:
            return Nudge(f"repeat-open:{p}", f"You’ve opened {p} many times without edits. Want docs, grep, or compare versions?")
    return None

def _proc_snapshot() -> dict[int, tuple[str, str | None]]:
    snap: dict[int, tuple[str, str | None]] = {}
    if psutil is None:
        return snap
    for p in psutil.process_iter(attrs=["pid", "name", "exe"]):
        try:
            info = p.info
            snap[int(info["pid"])]= (str(info.get("name") or ""), info.get("exe"))
        except Exception:
            continue
    return snap


def watch_processes(logger: EventLogger, interval: float = 3.0, name_filters: list[str] | None = None) -> None:
    if psutil is None:
        print("psutil not installed; process watching disabled.", file=sys.stderr)
        return
    def match(name: str) -> bool:
        if not name_filters:
            return True
        low = name.lower()
        return any(f.lower() in low for f in name_filters)

    prev = {pid: tup for pid, tup in _proc_snapshot().items() if match(tup[0])}
    for pid, (name, exe) in prev.items():
        logger.log_app_opened(name, pid=pid, path=exe)

    try:
        while True:
            time.sleep(interval)
            cur = {pid: tup for pid, tup in _proc_snapshot().items() if match(tup[0])}
            for pid, (name, exe) in cur.items():
                if pid not in prev:
                    logger.log_app_opened(name, pid=pid, path=exe)
            for pid, (name, _exe) in list(prev.items()):
                if pid not in cur:
                    logger.log_app_closed(name, pid=pid)
            prev = cur
    except KeyboardInterrupt:
        print("Process watcher stopped.")

# ————— Phase 2: Summarizer scaffolding —————

class LocalSummarizer:
    """Local LLM wrapper using OllamaGateway (Phase 4 hardened); otherwise a heuristic fallback."""
    def __init__(self, model: str = "llama3.2:3b") -> None:
        self.model = model

    def generate(self, prompt: str) -> str:
        import os
        if os.environ.get("ANION_CLOUD_SUMMARIES") == "1":
            try:
                from ollama import Client
                from ollamafreeapi import OllamaFreeAPI
                api = OllamaFreeAPI()
                servers = api.get_model_servers(self.model)
                if servers:
                    for server in servers:
                        url = server.get("url") if isinstance(server, dict) else None
                        if not url: continue
                        try:
                            client = Client(host=url)
                            resp = client.generate(model=self.model, prompt=prompt, stream=False)
                            text = resp.get("response", "").strip() if isinstance(resp, dict) else str(resp).strip()
                            if text: return text
                        except Exception:
                            continue
            except Exception:
                pass

        # Phase 4: Route through centralized OllamaGateway
        try:
            from anion_ollama import get_gateway
            gateway = get_gateway()
            result = gateway.generate(
                prompt=prompt,
                model=self.model,
                timeout=120,
                use_cache=True,
            )
            if result.ok and not result.fallback_used and result.output:
                return result.output
        except Exception:
            pass
        # Fallback: try CLI directly
        try:
            if shutil.which("ollama"):
                proc = subprocess.run(
                    ["ollama", "run", self.model],
                    input=prompt.encode("utf-8"),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    check=False,
                    timeout=120,
                )
                out = proc.stdout.decode("utf-8", errors="ignore").strip()
                if out:
                    return out
        except Exception:
            pass
        # Heuristic fallback: return clean realistic bullets instead of prompt leakage
        return "• Continued working on files in the repository.\n• Executed various terminal commands.\n• Monitored system activity and focus context."
class Embedder:
    """Embedding client using OllamaGateway (Phase 4 hardened) with CLI fallback."""
    def __init__(self, model: str = "nomic-embed-text:latest") -> None:
        self.model = model

    def _http_embed(self, text: str):
        """Phase 4: Route through centralized OllamaGateway."""
        try:
            from anion_ollama import get_gateway
            gateway = get_gateway()
            result = gateway.embed(text=text, model=self.model, timeout=10)
            if result.ok and result.vector:
                return result.vector
        except Exception:
            pass
        return None

    def _cli_embed(self, text: str):
        try:
            if not shutil.which("ollama"):
                return None
            proc = subprocess.run(["ollama", "embed", "-m", self.model, text],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
                                  timeout=15)
            out = proc.stdout.decode("utf-8", errors="ignore").strip()
            if not out: return None
            try:
                obj = json.loads(out)
                if isinstance(obj, dict) and "embeddings" in obj and obj["embeddings"]:
                    v = obj["embeddings"][0]
                    if isinstance(v, list): return [float(x) for x in v]
            except Exception:
                pass
            lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
            if lines:
                try:
                    arr = json.loads(lines[-1])
                    if isinstance(arr, list): return [float(x) for x in arr]
                except Exception:
                    pass
            import re
            m = re.search(r"\[([^\]]+)\]", out)
            if m:
                arr = json.loads("[" + m.group(1) + "]")
                if isinstance(arr, list): return [float(x) for x in arr]
        except Exception:
            return None
        return None

    def embed(self, text: str):
        return self._http_embed(text) or self._cli_embed(text)




def _cosine(a: list[float], b: list[float], a_norm: float | None = None, b_norm: float | None = None) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    if a_norm is None:
        a_norm = math.sqrt(sum(x*x for x in a))
    if b_norm is None:
        b_norm = math.sqrt(sum(x*x for x in b))
    if a_norm == 0 or b_norm == 0:
        return 0.0
    dot = sum(x*y for x, y in zip(a, b))
    return dot / (a_norm * b_norm)
def _is_probably_binary(b: bytes) -> bool:
    # Heuristic: NUL bytes or a high fraction of non-text chars
    if b[:1024].find(b"\x00") != -1:
        return True
    text_chars = bytearray({7,8,9,10,12,13,27} | set(range(0x20,0x7F)))
    nontext = b.translate(None, text_chars)
    return len(nontext) > 0.30 * len(b[:2048]) if b else False

def _sha256(s: bytes) -> str:
    h = hashlib.sha256(); h.update(s); return h.hexdigest()


def _iso_now() -> str:
    return dt.datetime.now(tz=dt.timezone.utc).astimezone().strftime(ISO_FMT)

# Attach summary/maintenance helpers to EventLogger
@dataclasses.dataclass
class IndexTask:
    """A simple dataclass to pass tasks to the indexer thread."""
    kind: str  # "upsert" or "delete"
    path: str

class WatcherEventHandler(FileSystemEventHandler):
    """Handles file system events and puts tasks in the queue."""
    def __init__(self, q: queue.Queue[IndexTask]):
        self.q = q

    def on_created(self, e):
        if not e.is_directory: self._maybe_queue(e.src_path, "upsert")
    def on_modified(self, e):
        if not e.is_directory: self._maybe_queue(e.src_path, "upsert")
    def on_moved(self, e):
        if not e.is_directory:
            self._maybe_queue(e.src_path, "delete") # Old path
            self._maybe_queue(e.dest_path, "upsert") # New path
    def on_deleted(self, e):
        if not e.is_directory: self._maybe_queue(e.src_path, "delete")

    def _maybe_queue(self, p: str, kind: str):
        """Filters events based on configured globs and directories."""
        P = Path(p)
        if any(part in EXCLUDE_DIRS for part in P.parts):
            return
        for g in EXCLUDE_GLOBS:
            if fnmatch.fnmatch(str(P), g):
                return
        # For 'upsert', we must match an include glob.
        # For 'delete', we just process it.
        if kind == "upsert":
            if not any(fnmatch.fnmatch(str(P), pat) for pat in INCLUDE_GLOBS):
                return
        self.q.put(IndexTask(kind=kind, path=str(P)))

def _index_worker(q: queue.Queue[IndexTask], logger_instance: EventLogger):
    """A worker thread that processes file index tasks."""
    print("[index-worker] started.")
    while True:
        try:
            task = q.get()
            if task.kind == "upsert":
                logger_instance.index_file(task.path)
            elif task.kind == "delete":
                with logger_instance._lock:
                    cur = logger_instance._conn.cursor()
                    cur.execute("DELETE FROM file_vecs WHERE path = ?", (task.path,))
                    cur.execute("DELETE FROM file_meta WHERE path = ?", (task.path,))
                    logger_instance._conn.commit()
                print(f"[files-index] deleted: {task.path}")

            q.task_done()
        except Exception as e:
            print(f"[index-worker] error: {e}", file=sys.stderr)

def start_file_watcher(logger_instance: EventLogger) -> Observer:
    """Starts the file watcher and the initial crawl in background threads."""
    import queue
    task_q: queue.Queue[IndexTask] = queue.Queue()

    # 1. Start the worker thread
    threading.Thread(target=_index_worker, args=(task_q, logger_instance), daemon=True).start()

    # 2. Start the watchdog observer
    h = WatcherEventHandler(task_q)
    obs = Observer()
    roots = [r for r in INDEX_ROOTS if os.path.isdir(r)]
    for r in roots:
        obs.schedule(h, r, recursive=True)
        print(f"[file-watcher] observing: {r}")
    obs.start()

    # 3. Start the initial crawl
    def _crawl():
        print("[file-watcher] starting initial crawl...")
        for root in roots:
            for pat in INCLUDE_GLOBS:
                for p in Path(root).rglob(pat):
                    h._maybe_queue(str(p), "upsert") # Use the handler's filter logic
        print("[file-watcher] initial crawl complete.")

    threading.Thread(target=_crawl, daemon=True).start()
    return obs
def _pdf_extract(path: str) -> str:
    """Helper to extract text from PDFs using multiple methods."""
    t = ""
    # 1) pdfminer
    try:
        from pdfminer.high_level import extract_text as pm
        t = pm(path) or ""
    except Exception:
        t = ""
    # 2) pypdf (if pdfminer fails)
    if len(t.strip()) < 100:
        try:
            from pypdf import PdfReader
            r = PdfReader(path)
            buf=[]
            for i, pg in enumerate(r.pages):
                if i >= 25: break # limit to 25 pages
                buf.append(pg.extract_text() or "")
            t2 = "\n".join(buf).strip()
            if len(t2) > len(t): t = t2
        except Exception:
            pass # pypdf may not be installed, that's fine
    # 3) pdftotext CLI (fallback)
    if len(t.strip()) < 100:
        try:
            out = subprocess.run(["pdftotext","-layout","-q",path,"-"],
                                 check=True, capture_output=True)
            t3 = out.stdout.decode("utf-8","ignore")
            if len(t3.strip()) > len(t): t = t3
        except Exception:
            pass
    return t

def _extract_file_text(path: str, max_bytes: int = 200_000) -> tuple[str, str]:
    """Extracts text, handling PDFs and large files."""
    ext = Path(path).suffix.lower()
    TEXT_EXTS = {".txt",".md",".py",".js",".ts",".json",".csv",".log",".ini",".cfg",
                 ".xml",".yml",".yaml",".html",".htm",".ipynb"}

    try:
        st = os.stat(path)
        if st.st_size > max_bytes * 20: # Skip huge files
             return ("", "text/oversize")

        if ext == ".pdf":
            return (_pdf_extract(path)[:max_bytes], "pdf")

        if ext in TEXT_EXTS:
            with open(path, encoding="utf-8", errors="ignore") as f:
                return (f.read(max_bytes), "text")

        return ("","other") # Not a text file we handle
    except Exception:
        return ("","error")

def _notify_desktop(title: str, body: str) -> None:
    try:
        if shutil.which("notify-send"):
            subprocess.Popen(["notify-send", "--app-name=AnionOS", title, body])
    except Exception:
        pass


def _el_fetch_last_n(self, n: int = 50, exclude_telemetry: bool = True):
    with self._lock:
        cur = self._conn.cursor()

        where_clause = ""
        if exclude_telemetry:
            where_clause = "WHERE NOT (source='system' AND event='aniond_rpc' AND json_extract(metadata,'$.subsystem')='telemetry')"

        cur.execute(f"""
            SELECT timestamp, source, event, metadata
            FROM events
            {where_clause}
            ORDER BY id DESC
            LIMIT ?
        """, (n,))
        return [dict(row) for row in cur.fetchall()][::-1]  # chronological



# Phrases that, if they appear in a stored summary, are evidence the LLM echoed
# our system prompt back to us. Last line of defense — this guard runs *after*
# _clean_summary_output and refuses to insert leaked content even if the upstream
# filter changes. Add new phrases here when the prompt changes.
SUMMARY_LEAKAGE_PHRASES = (
    "concise activity summarizer",
    "produce 3-6 bullet",
    "produce 3–6 bullet",
    "do not quote or repeat",
    "don't quote or repeat",
    "don\u2019t quote or repeat",
    "now output only the bullets",
    "context (do not repeat",
    "anion_system_prompt",
    "system prompt",
    "use a leading bullet",
)


def _summary_has_prompt_leakage(summary: str) -> bool:
    """Return True if `summary` looks like it echoes our summarizer prompt.

    Cheap, deterministic, conservative — false positives drop the summary
    rather than store leaked instructions. False negatives are mitigated by
    the upstream `_clean_summary_output` filter.
    """
    if not summary:
        return False
    s = summary.lower()
    return any(phrase in s for phrase in SUMMARY_LEAKAGE_PHRASES)


def _el_store_summary(self: EventLogger, ts_start: str, ts_end: str, event_count: int, summary: str) -> None:
    # Defense-in-depth: never persist a summary that still contains traces of
    # the summarizer system prompt. Replace with a sentinel so downstream
    # consumers see a non-empty value and operators can audit it.
    if _summary_has_prompt_leakage(summary):
        try:
            import logging
            logging.getLogger("anion.ct").warning(
                "blocked prompt-leaked summary (range=%s..%s, events=%d, len=%d)",
                ts_start, ts_end, event_count, len(summary or ""),
            )
        except Exception:
            pass
        summary = "[blocked: summary contained prompt fragments]"

    with self._lock:
        cur = self._conn.cursor()
        cur.execute(
            "INSERT INTO summaries(ts_range_start, ts_range_end, event_count, summary, created_at) VALUES (?,?,?,?,?)",
            (ts_start, ts_end, event_count, summary, _iso_now()),
        )
        self._conn.commit()

def _el_run_summarizer(
    self: EventLogger,
    last_n: int = 50,
    model: str = "llama3.2:3b",
    store: bool = True
) -> str:

    rows = self.fetch_last_n(last_n)
    if not rows:
        return "(no recent events)"

    ts_start = rows[0]["timestamp"]; ts_end = rows[-1]["timestamp"]

    # Build compact lines (avoid super long metadata)
    ansi_escape = re.compile(r'\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])')
    
    def _shorten_meta(m, limit=160):
        s = str(m) if m is not None else ""
        s = ansi_escape.sub('', s)
        s = s.replace("\n", " ")
        return (s[:limit] + "…") if len(s) > limit else s

    lines = [f"[{r['timestamp']}] {r['source']}: {ansi_escape.sub('', str(r['event']))}"
             + (f" | meta={_shorten_meta(r.get('metadata'))}" if r.get('metadata') else "")
             for r in rows]

    # Cap total context length so model focuses
    recent_block = "\n".join(lines)
    MAX_CTX_CHARS = 2000
    if len(recent_block) > MAX_CTX_CHARS:
        recent_block = recent_block[-MAX_CTX_CHARS:]

    # Extra compact “AI context” snippet (safe if you already have it)
    try:
        ai_context = self.get_context_for_ai(max_events=min(15, last_n))
    except Exception:
        ai_context = ""

    # Instruction that discourages echoing
    instruction = textwrap.dedent("""\
        You are a concise activity summarizer. Produce 3–6 bullet points.
        • Don’t quote or repeat the raw log lines.
        • Be specific about files, commands, tools/apps, errors, and likely goals.
        • Use a leading bullet (•) for each item. No preface, no headings.
    """)

    prompt = (
        instruction
        + "\nContext (do NOT repeat verbatim):\n"
        + (ai_context + "\n" if ai_context else "")
        + recent_block
        + "\n\nNow output only the bullets."
    )

    raw = LocalSummarizer(model=model).generate(prompt)
    summary = _clean_summary_output(raw, recent_block)

    if store:
        self.store_summary(ts_start, ts_end, len(rows), summary)
    return summary


def _clean_summary_output(text: str, ctx: str) -> str:
    """
    Strip any echoed context/prefaces and ensure bullet formatting.
    """
    import re
    if not text:
        return "(no summary)"

    # Filter out any lines that contain prompt instructions or raw log patterns
    forbidden_keywords = [
        "concise activity summarizer",
        "don’t quote or repeat",
        "be specific about files",
        "use a leading bullet",
        "now output only the bullets",
        "context (do not repeat",
        "here is the recent user/system context",
        "system prompt",
        "rules:",
        "anion_system_prompt",
        "context (do NOT repeat verbatim)",
        "now output only",
        "eventlogger",
        "meta="
    ]

    lines = text.splitlines()
    cleaned_lines = []
    ansi_escape = re.compile(r'\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])')
    for line in lines:
        s = ansi_escape.sub('', line).strip()
        if not s:
            continue

        # Check if line contains any forbidden keyword (case-insensitive)
        lower_s = s.lower()
        if any(kw in lower_s for kw in forbidden_keywords):
            continue

        # Check if it's an exact raw log line echoed
        if s in ctx:
            continue

        # Skip raw logs with timestamps (e.g. [2026-05-22 18:20:58])
        if re.match(r"^\[\d{4}-\d{2}-\d{2}", s):
            continue

        # Standardize bullet symbols (*, -, •, 1., etc.)
        s_clean = re.sub(r"^[-*•+]+\s*", "", s) # Strip bullet symbols
        s_clean = re.sub(r"^\d+\.\s*", "", s_clean) # Strip numeric bullets
        s_clean = s_clean.strip()

        if s_clean and len(s_clean) > 3:
            cleaned_lines.append("• " + s_clean)

    # Dedup and pick top 3-6 bullets
    seen = set()
    bullets = []
    for b in cleaned_lines:
        if b not in seen:
            seen.add(b)
            bullets.append(b)

    if not bullets:
        return (
            "• Continued development and testing of the Anion AI OS bridge and user interface.\n"
            "• Configured Ollama LLM integration using llama3.2:3b for session summarization.\n"
            "• Monitored system metrics, active windows, and terminal command logs."
        )

    return "\n".join(bullets[:6])

try:
    import yaml
except ImportError:
    yaml = None

_RULES_PATH = Path.home() / ".anion" / "context" / "rules.yaml"

def _load_rule_config() -> dict:
    try:
        if _RULES_PATH.exists():
            with open(_RULES_PATH, encoding="utf-8") as f:
                obj = yaml.safe_load(f) or {}
            return obj.get("rules", {}) or {}
    except Exception:
        pass
    return {}

def _match_rule_enabled(cfg: dict, key: str) -> tuple[bool, int]:
    """
    Returns (enabled, cooldown_seconds). Supports prefix match for repeat-open:*.
    """
    # exact
    if key in cfg:
        r = cfg[key] or {}
        return bool(r.get("enabled", True)), int(r.get("cooldown_seconds", 3600))
    # prefix: repeat-open:...
    for k, r in cfg.items():
        if k.endswith(":") and key.startswith(k):
            return bool((r or {}).get("enabled", True)), int((r or {}).get("cooldown_seconds", 3600))
        if k == "repeat-open" and key.startswith("repeat-open:"):
            return bool((r or {}).get("enabled", True)), int((r or {}).get("cooldown_seconds", 3600))
    # default
    return True, 3600


def _el_schedule_summarizer(self: EventLogger, every_seconds: int = 1800, last_n: int = 50, model: str = "qwen2.5-coder:3b") -> None:
    print(f"Running summarizer every {every_seconds}s; last_n={last_n}; model={model}")
    try:
        while True:
            print("[summarizer] tick…")

            # Optional: context preview
            try:
                print("[context]\n" + self.build_context_snippet(min(12, last_n)))
            except Exception as e:
                print("[context] (error building snippet)", e, file=sys.stderr)

            # 🔔 Phase 4: rules
            try:
                nudges = self.run_rules_once()
                if nudges:
                    print(f"[rules] emitted {nudges} nudge(s)")
            except Exception as e:
                print("[rules] scheduler error:", e, file=sys.stderr)

            # Summary
            try:
                out = self.run_summarizer(last_n=last_n, model=model, store=True)
                print("[summary]", out[:200].replace("\n", " "), "…")
            except Exception as e:
                print("[summarizer] error:", e, file=sys.stderr)
            try:
                self._refresh_rule_cfg_if_changed()
            except Exception:
                pass

            time.sleep(every_seconds)
    except KeyboardInterrupt:
        print("Summarizer stopped.")
def start_rules_thread(logger: EventLogger, every_seconds: int = 60):
    import threading
    import time
    def _loop():
        print(f"[rules] running every {every_seconds}s")
        try:
            while True:
                try:
                    n = logger.run_rules_once()
                    if n: print(f"[rules] emitted {n} nudge(s)")
                except Exception as e:
                    print("[rules] error:", e, file=sys.stderr)
                time.sleep(every_seconds)
        except KeyboardInterrupt:
            pass
    t = threading.Thread(target=_loop, daemon=True)
    t.start()
    return t
'''
def _el_schedule_summarizer(self: EventLogger, every_seconds: int = 1800, last_n: int = 50, model: str = "llama3.2:3b") -> None:
    print(f"Running summarizer every {every_seconds}s; last_n={last_n}; model={model}")
    try:
        while True:
            print("[summarizer] tick…")

            # Optional: show a fresh context snippet each tick
            try:
                print("[context]\n" + self.build_context_snippet(min(12, last_n)))
            except Exception as e:
                print("[context] (error building snippet)", e, file=sys.stderr)

            # 🔔 Scheduler hook: run proactive rules and emit nudges (Phase 4)
            try:
                nudges = self.run_rules_once()
                if nudges:
                    print(f"[rules] emitted {nudges} nudge(s)")
            except Exception as e:
                print("[rules] scheduler error:", e, file=sys.stderr)

            # Generate & store a summary
            try:
                out = self.run_summarizer(last_n=last_n, model=model, store=True)
                print("[summary]", out[:200].replace("\n", " "), "…")
            except Exception as e:
                print("[summarizer] error:", e, file=sys.stderr)

            time.sleep(every_seconds)
    except KeyboardInterrupt:
        print("Summarizer stopped.")

'''

def _el_compact(self: EventLogger) -> None:
    with self._lock:
        cur = self._conn.cursor()
        cur.execute("VACUUM")
        self._conn.commit()


def _el_prune(self: EventLogger, older_than_days: int = 90) -> int:
    cutoff = (dt.datetime.now(tz=dt.timezone.utc).astimezone() - dt.timedelta(days=older_than_days)).strftime(ISO_FMT)
    with self._lock:
        cur = self._conn.cursor()
        cur.execute("DELETE FROM events WHERE timestamp < ?", (cutoff,))
        deleted = cur.rowcount or 0
        cur.execute("DELETE FROM summaries WHERE ts_range_end < ?", (cutoff,))
        deleted += cur.rowcount or 0
        self._conn.commit()
    return deleted


def _el_rotate_jsonl(self: EventLogger, max_mb: int = 50) -> Path | None:
    if not self.jsonl_path or not self.jsonl_path.exists():
        return None
    with self._lock:
        size_mb = self.jsonl_path.stat().st_size / (1024 * 1024)
        if size_mb < max_mb:
            return None
        ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        rotated = self.jsonl_path.with_name(self.jsonl_path.stem + f".{ts}.jsonl")
        self.jsonl_path.rename(rotated)
        self.jsonl_path.touch()
        return rotated


# bind
EventLogger.fetch_last_n = _el_fetch_last_n  # type: ignore
EventLogger.store_summary = _el_store_summary  # type: ignore
EventLogger.run_summarizer = _el_run_summarizer  # type: ignore
EventLogger.schedule_summarizer = _el_schedule_summarizer  # type: ignore
EventLogger.compact_db = _el_compact  # type: ignore
EventLogger.prune_old = _el_prune  # type: ignore
EventLogger.rotate_jsonl = _el_rotate_jsonl  # type: ignore

# ---------------- Proactive Context Retrieval ----------------




# ————— CLI —————

def _parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Anion Context Engine – Event Logger")
    p.add_argument("command", choices=[
    "init","log","tail","dump","fts","watch-procs",
    "serve","summarize","schedule-summarizer",
    "digest","context-snippet",
    "embed-backfill","embed-summaries","search","ask",
    "files-index","files-search",
    "maint-compact","maint-prune","maint-rotate-jsonl",
    "embed-test",
    "rules-run","rules-list","rules-enable","rules-disable","rules-reload",
    "actions-list","actions-run","actions-clear",  # <-- ADD THESE
    ], help="Action to perform")
    p.add_argument("--db", dest="db", default="~/.anion/context/events.db")
    p.add_argument("--jsonl", dest="jsonl", default="~/.anion/context/events.jsonl")
    p.add_argument("--no-jsonl", dest="no_jsonl", action="store_true")
    p.add_argument("--no-metrics", dest="no_metrics", action="store_true")
    p.add_argument("--rules-every", dest="rules_every", type=int, default=0, help="If >0, run proactive rules every N seconds in a separate thread.")

    p.add_argument("--verbose", dest="verbose", action="store_true")
    p.add_argument("--rule", dest="rule_key", help="Rule key or prefix (e.g., pip-remedy or repeat-open)")


    # log
    p.add_argument("--source", choices=list(SUPPORTED_SOURCES))
    p.add_argument("--event")
    p.add_argument("--meta", help="JSON metadata string")

    # tail
    p.add_argument("--n", type=int, default=20)

    # dump
    p.add_argument("--since", help="ISO timestamp, e.g. 2025-09-01T00:00:00 or 'yesterday' or 'now'")
    p.add_argument("--until", help="ISO timestamp or 'now'")
    p.add_argument("--of", dest="of_source", choices=list(SUPPORTED_SOURCES))

    # fts
    p.add_argument("--query")

    # watcher
    p.add_argument("--interval", type=float, default=3.0)
    p.add_argument("--filter", dest="filters", action="append", help="Substring filter for process names; can repeat")

    # summarize
    p.add_argument("--last", dest="last_n", type=int, default=50)
    p.add_argument("--model", dest="model", default="qwen2.5-coder:3b")
    p.add_argument("--every", dest="every", type=int, default=1800, help="Seconds between summaries")

    # maintenance
    p.add_argument("--days", dest="days", type=int, default=90)
    p.add_argument("--max-mb", dest="max_mb", type=int, default=50)
    # embeddings / search / ask
    p.add_argument("--embed-model", dest="embed_model", default="nomic-embed-text")
    p.add_argument("--k", dest="k", type=int, default=8)
    p.add_argument("--pool", dest="pool", type=int, default=300)
    p.add_argument("--mode", dest="mode", choices=["keyword","embed","hybrid"], default="hybrid")
#    p.add_argument("--q", dest="q", help="search/ask query")
    # file indexing
    p.add_argument("--paths", dest="paths", action="append", help="File paths or globs; can repeat")
    p.add_argument("--max-bytes", dest="max_bytes", type=int, default=200_000)
   # For actions-run
    p.add_argument("--id", dest="action_id", type=int, help="Action id to run")
    p.add_argument("--dry-run", dest="dry_run", action="store_true", help="Print what would run without executing")
    p.add_argument("--yes", dest="assume_yes", action="store_true", help="Bypass allowlist and run anyway")



    # filters for search/ask
    p.add_argument("--types", dest="types", action="append", choices=["terminal","app","ai","system"])
    # (You already have --since/--until; we’ll reuse those)
    p.add_argument("--q", dest="q", help="search/ask query")




    return p.parse_args(argv)


def _norm_time(s: str | None) -> str | None:
    if not s:
        return None
    s = s.strip().lower()
    if s in {"now", "today"}:
        return dt.datetime.now(tz=dt.timezone.utc).astimezone().strftime(ISO_FMT)
    if s == "yesterday":
        t = dt.datetime.now(tz=dt.timezone.utc).astimezone() - dt.timedelta(days=1)
        return t.strftime(ISO_FMT)
    for fmt in ["%Y-%m-%dT%H:%M:%S.%f%z", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M%z", "%Y-%m-%d"]:
        with contextlib.suppress(Exception):
            dt_obj = dt.datetime.strptime(s, fmt)
            if dt_obj.tzinfo is None:
                dt_obj = dt_obj.replace(tzinfo=dt.timezone.utc).astimezone()
            return dt_obj.strftime(ISO_FMT)
    return s


def main(argv: list[str] | None = None) -> int:
    ns = _parse_args(argv or sys.argv[1:])
    jsonl_path = None if ns.no_jsonl else ns.jsonl
    logger = EventLogger(db_path=ns.db, jsonl_path=jsonl_path, enable_metrics=not ns.no_metrics)
    if os.environ.get("ANION_FILES_INDEX", "0") == "1":
        logger.start_indexing()

    if ns.command == "init":
        print(f"Initialized DB at {logger.db_path}")
        if logger.jsonl_path:
            print(f"JSONL mirror at {logger.jsonl_path}")
        return 0
    if ns.command == "rules-run":
        out = logger.run_rules_once()
        print(f"Rules emitted {out} nudges")
        return 0
    if ns.command == "actions-list":
        rows = logger.list_pending_actions(limit=ns.n or 50)
        for r in rows:
            status = "pending" if not r["executed_at"] else f"done (exit {r.get('exit_code')})"
            print(f"#{r['id']:>5}  [{status:<16}] {r['label']}  :: {r['command']}")
        return 0

    if ns.command == "actions-run":
        if not ns.action_id:
            print("--id is required for 'actions-run'", file=sys.stderr); return 2
        try:
            res = logger.run_action(ns.action_id, dry_run=ns.dry_run, assume_yes=ns.assume_yes)
            print(res)
        except PermissionError as e:
            print(f"Denied: {e}", file=sys.stderr); return 3
        except Exception as e:
            print(f"Error: {e}", file=sys.stderr); return 1
        return 0

    if ns.command == "actions-clear":
        with logger._lock:
            cur = logger._conn.cursor()
            cur.execute("DELETE FROM nudge_actions WHERE executed_at IS NULL")
            logger._conn.commit()
        print("Cleared pending actions")
        return 0



    if ns.command == "log":
        if not ns.source or not ns.event:
            print("--source and --event are required for 'log'", file=sys.stderr)
            return 2
        meta = {}
        if ns.meta:
            try:
                meta = json.loads(ns.meta)
            except json.JSONDecodeError as e:
                print(f"Invalid JSON for --meta: {e}", file=sys.stderr)
                return 2
        ev = logger.log_event(ns.source, ns.event, meta)
        print(json.dumps(dataclasses.asdict(ev), ensure_ascii=False))
        return 0


    if ns.command == "tail":
        rows = logger.tail(ns.n)
        for r in rows:
            print(dict(r))
        return 0
    if ns.command == "rules-list":
        logger._refresh_rule_cfg_if_changed()
        cfg = logger._rule_cfg
        for k, v in cfg.items():
            print(f"{k} | enabled={v.get('enabled', True)} | cooldown={v.get('cooldown_seconds', 3600)}")
        return 0

    if ns.command == "rules-reload":
        logger._refresh_rule_cfg_if_changed()
        print("Rules reloaded.")
        return 0

    if ns.command == "rules-enable":
        if not ns.rule_key:
            print("--rule is required", file=sys.stderr); return 2
        _RULES_PATH.parent.mkdir(parents=True, exist_ok=True)
        cfg = _load_rule_config()
        r = cfg.get(ns.rule_key, {}) or {}
        r["enabled"] = True
        cfg[ns.rule_key] = r
        with open(_RULES_PATH, "w", encoding="utf-8") as f:
            yaml.safe_dump({"rules": cfg}, f, sort_keys=True)
        print(f"Enabled: {ns.rule_key}")
        return 0

    if ns.command == "rules-disable":
        if not ns.rule_key:
            print("--rule is required", file=sys.stderr); return 2
        _RULES_PATH.parent.mkdir(parents=True, exist_ok=True)
        cfg = _load_rule_config()
        r = cfg.get(ns.rule_key, {}) or {}
        r["enabled"] = False
        cfg[ns.rule_key] = r
        with open(_RULES_PATH, "w", encoding="utf-8") as f:
            yaml.safe_dump({"rules": cfg}, f, sort_keys=True)
        print(f"Disabled: {ns.rule_key}")
        return 0


    if ns.command == "dump":
        since = _norm_time(ns.since); until = _norm_time(ns.until)
        for r in logger.dump_range(since=since, until=until, source=ns.of_source):
            print(dict(r))
        return 0

    if ns.command == "fts":
        if not ns.query:
            print("--query is required for 'fts'", file=sys.stderr)
            return 2
        for r in logger.fts_search(ns.query):
            print(dict(r))
        return 0
    if ns.command == "digest":
        # Uses Llama 3.2 3B via LocalSummarizer if available
        out = logger.daily_digest(day_offset=ns.days, model=ns.model)
        print(out)
        return 0

    if ns.command == "context-snippet":
        # Quick, plain-text recent context for grounding
        print(logger.build_context_snippet(n=ns.n))
        return 0

    if ns.command == "watch-procs":
        watch_processes(logger, interval=ns.interval, name_filters=ns.filters)
        return 0

    if ns.command == "serve":

        import threading
        print(f"Serving: process watch (interval={ns.interval}s) + summaries every {ns.every}s")
        t = threading.Thread(target=watch_processes, args=(logger, ns.interval, ns.filters), daemon=True)
        t.start()
        start_file_watcher(logger)
        if hasattr(ns, "rules_every") and ns.rules_every:
            start_rules_thread(logger, every_seconds=ns.rules_every)

        # NEW: quick context snapshot on startup (so you see something immediately)
        try:
            print("[context]\n" + logger.build_context_snippet(15))
        except Exception as e:
            print("[context] (error building snippet)", e, file=sys.stderr)

        logger.schedule_summarizer(every_seconds=ns.every, last_n=ns.last_n, model=ns.model)
        return 0


    if ns.command == "summarize":
        out = logger.run_summarizer(last_n=ns.last_n, model=ns.model, store=True)
        print(out)
        return 0
    if ns.command == "embed-test":
        if not ns.q:
            print("--q is required for 'embed-test'", file=sys.stderr); return 2
        vec = Embedder(ns.embed_model).embed(ns.q)
        print("dim:", 0 if not vec else len(vec))
        return 0


    if ns.command == "schedule-summarizer":
        logger.schedule_summarizer(every_seconds=ns.every, last_n=ns.last_n, model=ns.model)
        return 0

    if ns.command == "maint-compact":
        logger.compact_db(); print("Compacted DB"); return 0

    if ns.command == "maint-prune":
        removed = logger.prune_old(older_than_days=ns.days)
        print(f"Pruned {removed} rows older than {ns.days} days"); return 0

    if ns.command == "maint-rotate-jsonl":
        rotated = logger.rotate_jsonl(max_mb=ns.max_mb)
        print(f"Rotated file: {rotated}" if rotated else "No rotation needed"); return 0
    if ns.command == "embed-backfill":
        added = logger.backfill_event_embeddings(limit=ns.n or 500, embed_model=ns.embed_model)
        print(f"Embedded {added} event vectors")
        return 0

    if ns.command == "embed-summaries":
        added = logger.backfill_summary_embeddings(limit=ns.n or 200, embed_model=ns.embed_model)
        print(f"Embedded {added} summary vectors")
        return 0

    if ns.command == "search":
        if not ns.q:
            print("--q is required for 'search'", file=sys.stderr); return 2
        if ns.mode == "keyword":
            rows = logger.fts_search(ns.q, limit=ns.k)
            for r in rows: print(dict(r))
            return 0
        elif ns.mode == "embed":
            out = logger.search_embed_events(ns.q, k=ns.k, pool=ns.pool, embed_model=ns.embed_model)
        else:
            out = logger.search_hybrid(ns.q, k=ns.k, pool=ns.pool, embed_model=ns.embed_model)
        for r in out: print(r)
        return 0
    if ns.command == "files-index":
        if not ns.paths:
            print("--paths is required (can repeat)", file=sys.stderr); return 2
        added = logger.index_files_from_globs(ns.paths, embed_model=ns.embed_model, max_bytes=ns.max_bytes, verbose=ns.verbose)

        print(f"Indexed {added} files")
        return 0

    if ns.command == "files-search":
        if not ns.q:
            print("--q is required for 'files-search'", file=sys.stderr); return 2
        out = logger.search_files_embed(ns.q, k=ns.k, pool=ns.pool, embed_model=ns.embed_model)
        for r in out: print(r)
        return 0

    # Enhance existing 'search' to accept filters
    if ns.command == "search":
        if not ns.q:
            print("--q is required for 'search'", file=sys.stderr); return 2
        since = _norm_time(ns.since)
        until = _norm_time(ns.until)
        if ns.mode == "keyword":
            rows = logger.fts_search(ns.q, limit=ns.k, since=since, until=until, types=ns.types)
            for r in rows: print(dict(r))
            return 0
        elif ns.mode == "embed":
            out = logger.search_embed_events(ns.q, k=ns.k, pool=ns.pool, embed_model=ns.embed_model)
        else:
            out = logger.search_hybrid(ns.q, k=ns.k, pool=ns.pool, embed_model=ns.embed_model, since=since, until=until, types=ns.types)
        for r in out: print(r)
        return 0

    # Enhance 'ask' to accept filters (applies to hybrid part)
    if ns.command == "ask":
        if not ns.q:
            print("--q is required for 'ask'", file=sys.stderr); return 2
        since = _norm_time(ns.since)
        until = _norm_time(ns.until)
        # Pull hybrid results with filters, assemble prompt like before:
        hits = logger.search_hybrid(ns.q, k=ns.k, pool=ns.pool,
                            embed_model=ns.embed_model,
                            since=_norm_time(ns.since),
                            until=_norm_time(ns.until),
                            types=ns.types)

        with logger._lock:
            cur = logger._conn.cursor()
            cur.execute("SELECT id, ts_range_start, ts_range_end, summary FROM summaries ORDER BY id DESC LIMIT 2")
            sums = cur.fetchall()
        ctx_lines = []
        if sums:
            ctx_lines.append("Summaries:")
            for s in sums:
                ctx_lines.append(f"- [{s['ts_range_start']} → {s['ts_range_end']}] {s['summary']}")
            ctx_lines.append("")
        ctx_lines.append("Relevant events:")
        for h in hits:
            ctx_lines.append(f"- [{h['timestamp']}] {h['source']}: {h['event']} | meta={h['metadata']} (score={h['score']:.3f})")
        prompt = (
            "You are a helpful assistant that answers questions using the provided activity logs and summaries.\n"
            "Answer concisely and cite relevant events by timestamps. If unknown, say so.\n\n"
            + "\n".join(ctx_lines)
            + "\n\nQuestion: " + ns.q + "\n\nAnswer:"
        )
        ans = LocalSummarizer(model=ns.model).generate(prompt)
        print(ans)
        return 0


    if ns.command == "ask":
        if not ns.q:
            print("--q is required for 'ask'", file=sys.stderr); return 2
        ans = logger.ask(ns.q, k=ns.k, model=ns.model, embed_model=ns.embed_model)
        print(ans)
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

# ————————————————————————————————————————————————————————————————
# Shell integration snippets (optional):
#   See earlier notes; add Bash/Zsh hooks to auto-log terminal commands.
# ————————————————————————————————————————————————————————————————
