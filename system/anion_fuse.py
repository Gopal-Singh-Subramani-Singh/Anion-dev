#!/usr/bin/env python3
"""
Anion FUSE Mount — Phase S: Semantic Filesystem 2.0

Projects semantic views as virtual read-only directories:
  /semantic/search/<query>/          — semantic search results
  /semantic/similar/<encoded_path>/  — similarity results
  /semantic/workspace/<id>/          — workspace file projection
  /semantic/thread/<slug>/           — semantic thread files
  /semantic/thread/                  — list active threads
  /semantic/time/today/              — today's files grouped by thread
  /semantic/time/yesterday/          — yesterday's files
  /semantic/time/last-week/          — last 7 days
  /semantic/recent/                  — recent files (6 hours)
  /semantic/triage/duplicates/       — duplicate clusters
  /semantic/triage/trash/            — trashed files

All results are projected as symlinks to real files.
All write operations return EROFS. The mount is read-only.
"""

import os
import sys
import stat
import errno
import time
import urllib.parse
from fuse import FUSE, FuseOSError, Operations

# Add system path to import Anion modules
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from anion_ct import EventLogger
from anion_dbus_bridge import DBusBridge

# Phase S imports (graceful)
try:
    from semantic_threads import SemanticThreadEngine
    from semantic_time_views import TemporalViewEngine
    HAS_PHASE_S = True
except ImportError:
    HAS_PHASE_S = False

# Top-level directories
ROOT_DIRS = ['search', 'similar', 'related', 'tag', 'workspace', 'thread', 'time', 'recent', 'triage', 'debug']
TIME_VIEWS = ['today', 'yesterday', 'last-week']


class AnionSemanticFS(Operations):
    def __init__(self, mountpoint):
        self.mountpoint = mountpoint
        self.logger = EventLogger()
        self.dbus = DBusBridge()

        # Cache structure: {(type, query): (timestamp, result_dict)}
        self.cache = {}
        self.cache_ttl = int(os.environ.get("ANION_FUSE_CACHE_TTL", "30"))

        # Phase S engines (lazy init)
        self._thread_engine = None
        self._time_engine = None
        self._thread_cache = {}
        self._thread_cache_ts = 0.0

    def _get_thread_engine(self):
        """Lazy-init thread engine."""
        if self._thread_engine is None and HAS_PHASE_S:
            try:
                self._thread_engine = SemanticThreadEngine(
                    self.logger._conn, self.logger._lock, self.logger
                )
            except Exception:
                pass
        return self._thread_engine

    def _get_time_engine(self):
        """Lazy-init time view engine."""
        if self._time_engine is None and HAS_PHASE_S:
            try:
                self._time_engine = TemporalViewEngine(
                    thread_engine=self._get_thread_engine(),
                    event_logger=self.logger,
                )
            except Exception:
                pass
        return self._time_engine

    # ── Query Helpers ─────────────────────────────────────────────────────

    def _get_results(self, query_type, target):
        if ".." in target:
            return {}

        now = time.time()
        cache_key = (query_type, target)

        if cache_key in self.cache:
            ts, results = self.cache[cache_key]
            if now - ts < self.cache_ttl:
                return results

        results = []
        try:
            start_t = time.time()
            if query_type == "search":
                results = self.dbus.search(target, 50)
            elif query_type in ("similar", "related"):
                results = self.dbus.similar(target, 50)

            latency_ms = int((time.time() - start_t) * 1000)
            self.logger.log_event("system", "fuse.query", {
                "type": query_type,
                "query": target,
                "result_count": len(results),
                "latency_ms": latency_ms,
                "cache_hit": False
            })

            parsed_results = {}
            for i, r in enumerate(results):
                real_path = r.get("path")
                if not real_path: continue
                basename = os.path.basename(real_path)
                if not basename or basename in ('.', '..'): continue
                virtual_name = f"{i+1:02d}_{basename}"
                parsed_results[virtual_name] = real_path

            self.cache[cache_key] = (now, parsed_results)
            return parsed_results
        except Exception as e:
            self.logger.log_event("system", "fuse.error", {"op": f"query_{query_type}", "error": str(e)})
            return {}

    def _get_workspace_files(self, ws_id_str: str) -> dict:
        cache_key = ("workspace", ws_id_str)
        now = time.time()
        if cache_key in self.cache:
            ts, results = self.cache[cache_key]
            if now - ts < self.cache_ttl:
                return results

        try:
            ws = self.dbus.get_workspace(int(ws_id_str))
            entities = ws.get("entities", [])
            parsed = {}
            for i, e in enumerate(entities):
                if e.get("entity_type") == "file":
                    real_path = e.get("entity_id", "")
                    if real_path and os.path.isfile(real_path):
                        basename = os.path.basename(real_path)
                        virtual_name = f"{i+1:02d}_{basename}"
                        parsed[virtual_name] = real_path
            self.cache[cache_key] = (now, parsed)
            return parsed
        except Exception:
            return {}

    def _get_thread_list(self) -> dict:
        """Get active threads as virtual directory entries."""
        now = time.time()
        if now - self._thread_cache_ts < self.cache_ttl and self._thread_cache:
            return self._thread_cache

        engine = self._get_thread_engine()
        if not engine:
            return {}

        try:
            threads = engine.list_threads(limit=20)
            result = {}
            for t in threads:
                slug = t.get("slug", t.get("thread_id", ""))
                if slug:
                    result[slug] = t
            self._thread_cache = result
            self._thread_cache_ts = now
            return result
        except Exception:
            return {}

    def _get_thread_files(self, thread_slug: str) -> dict:
        """Get files for a specific thread as virtual entries."""
        cache_key = ("thread_files", thread_slug)
        now = time.time()
        if cache_key in self.cache:
            ts, results = self.cache[cache_key]
            if now - ts < self.cache_ttl:
                return results

        engine = self._get_thread_engine()
        if not engine:
            return {}

        try:
            # Resolve slug to thread
            thread = engine.get_thread(thread_slug)
            if not thread:
                return {}

            files = engine.get_thread_files(thread["thread_id"], limit=50)
            parsed = {}
            for i, f in enumerate(files):
                real_path = f.get("canonical_path", "")
                if real_path and os.path.isfile(real_path):
                    basename = os.path.basename(real_path)
                    virtual_name = f"{i+1:02d}_{basename}"
                    parsed[virtual_name] = real_path

            # Add __summary__ pseudo-entry
            summary = engine.summarize_thread(thread["thread_id"])
            if summary:
                parsed["__summary__"] = summary

            self.cache[cache_key] = (now, parsed)
            return parsed
        except Exception:
            return {}

    def _get_time_view_files(self, view_name: str) -> dict:
        """Get files for a temporal view."""
        cache_key = ("time", view_name)
        now = time.time()
        if cache_key in self.cache:
            ts, results = self.cache[cache_key]
            if now - ts < self.cache_ttl:
                return results

        engine = self._get_time_engine()
        if not engine:
            return {}

        try:
            files = engine.get_view(view_name, limit=50)
            parsed = {}
            for f in files:
                real_path = f.get("canonical_path", "")
                rank = f.get("rank", 0)
                if real_path and os.path.isfile(real_path):
                    basename = os.path.basename(real_path)
                    virtual_name = f"{rank:02d}_{basename}"
                    parsed[virtual_name] = real_path
            self.cache[cache_key] = (now, parsed)
            return parsed
        except Exception:
            return {}

    def _get_triage_duplicates(self) -> dict:
        cache_key = ("triage", "duplicates")
        now = time.time()
        if cache_key in self.cache:
            ts, results = self.cache[cache_key]
            if now - ts < self.cache_ttl:
                return results
        try:
            raw_dupes = self.dbus.get_duplicates()
            parsed = {}
            for cluster_hash, files in raw_dupes.items():
                if len(files) > 1:
                    cluster_dir = {}
                    for i, file_obj in enumerate(files):
                        rp = file_obj.get("path", "")
                        if os.path.isfile(rp):
                            basename = os.path.basename(rp)
                            cluster_dir[f"{i+1:02d}_{basename}"] = rp
                    parsed[cluster_hash[:12]] = cluster_dir
            self.cache[cache_key] = (now, parsed)
            return parsed
        except Exception:
            return {}

    def _get_triage_trash(self) -> dict:
        cache_key = ("triage", "trash")
        now = time.time()
        if cache_key in self.cache:
            ts, results = self.cache[cache_key]
            if now - ts < self.cache_ttl:
                return results
        try:
            trash_logs = self.dbus.list_trash()
            parsed = {}
            for i, t in enumerate(trash_logs):
                orig = t.get("original_path", "")
                dest = t.get("trashed_path", "")
                if os.path.isfile(dest):
                    basename = os.path.basename(orig)
                    parsed[f"{i+1:02d}_{basename}"] = dest
            self.cache[cache_key] = (now, parsed)
            return parsed
        except Exception:
            return {}

    def _get_debug_threads(self) -> dict:
        """Get internal thread quality state as JSON pseudo-files."""
        cache_key = ("debug", "threads")
        now = time.time()
        if cache_key in self.cache:
            ts, results = self.cache[cache_key]
            if now - ts < self.cache_ttl:
                return results
                
        engine = self._get_thread_engine()
        if not engine:
            return {}
            
        try:
            import json
            threads = engine.list_threads(limit=100, status="active")
            parsed = {}
            for t in threads:
                slug = t.get("slug", t.get("thread_id", ""))
                if slug:
                    parsed[f"{slug}.json"] = json.dumps(t, indent=2)
            self.cache[cache_key] = (now, parsed)
            return parsed
        except Exception:
            return {}

    # ── FUSE Operations ───────────────────────────────────────────────────

    def getattr(self, path, fh=None):
        if ".." in path: raise FuseOSError(errno.EACCES)
        parts = [p for p in path.split('/') if p]

        st = {'st_uid': os.getuid(), 'st_gid': os.getgid()}
        now = time.time()
        st['st_atime'] = now; st['st_mtime'] = now; st['st_ctime'] = now

        if len(parts) == 0:
            st['st_mode'] = stat.S_IFDIR | 0o555; st['st_nlink'] = 2; return st

        if len(parts) == 1:
            if parts[0] in ROOT_DIRS:
                st['st_mode'] = stat.S_IFDIR | 0o555; st['st_nlink'] = 2; return st
            raise FuseOSError(errno.ENOENT)

        query_type = parts[0]

        # Thread directories
        if query_type == "thread":
            if len(parts) == 2:
                # Thread slug directory
                threads = self._get_thread_list()
                if parts[1] in threads:
                    st['st_mode'] = stat.S_IFDIR | 0o555; st['st_nlink'] = 2; return st
                raise FuseOSError(errno.ENOENT)
            if len(parts) == 3:
                thread_files = self._get_thread_files(parts[1])
                file_node = parts[2]
                if file_node == "__summary__" and "__summary__" in thread_files:
                    content = thread_files["__summary__"]
                    st['st_mode'] = stat.S_IFREG | 0o444; st['st_nlink'] = 1
                    st['st_size'] = len(content.encode('utf-8')); return st
                if file_node in thread_files:
                    st['st_mode'] = stat.S_IFLNK | 0o444; st['st_nlink'] = 1
                    st['st_size'] = len(thread_files[file_node]); return st
            raise FuseOSError(errno.ENOENT)

        # Time directories
        if query_type == "time":
            if len(parts) == 2:
                if parts[1] in TIME_VIEWS:
                    st['st_mode'] = stat.S_IFDIR | 0o555; st['st_nlink'] = 2; return st
                raise FuseOSError(errno.ENOENT)
            if len(parts) == 3:
                time_files = self._get_time_view_files(parts[1])
                if parts[2] in time_files:
                    st['st_mode'] = stat.S_IFLNK | 0o444; st['st_nlink'] = 1
                    st['st_size'] = len(time_files[parts[2]]); return st
            raise FuseOSError(errno.ENOENT)

        # Recent (alias for time/recent)
        if query_type == "recent":
            if len(parts) == 1:
                st['st_mode'] = stat.S_IFDIR | 0o555; st['st_nlink'] = 2; return st
            if len(parts) == 2:
                time_files = self._get_time_view_files("recent")
                if parts[1] in time_files:
                    st['st_mode'] = stat.S_IFLNK | 0o444; st['st_nlink'] = 1
                    st['st_size'] = len(time_files[parts[1]]); return st
            raise FuseOSError(errno.ENOENT)

        # Triage directories
        if query_type == "triage":
            if len(parts) == 2:
                if parts[1] in ("duplicates", "trash"):
                    st['st_mode'] = stat.S_IFDIR | 0o555; st['st_nlink'] = 2; return st
                raise FuseOSError(errno.ENOENT)
            if len(parts) == 3 and parts[1] == "duplicates":
                cluster_id = parts[2]
                dupes = self._get_triage_duplicates()
                if cluster_id in dupes:
                    st['st_mode'] = stat.S_IFDIR | 0o555; st['st_nlink'] = 2; return st
            if len(parts) == 3 and parts[1] == "trash":
                file_node = parts[2]
                trash_items = self._get_triage_trash()
                if file_node in trash_items:
                    st['st_mode'] = stat.S_IFLNK | 0o444; st['st_nlink'] = 1; st['st_size'] = len(trash_items[file_node]); return st
            if len(parts) == 4 and parts[1] == "duplicates":
                cluster_id = parts[2]
                file_node = parts[3]
                dupes = self._get_triage_duplicates()
                if cluster_id in dupes and file_node in dupes[cluster_id]:
                    st['st_mode'] = stat.S_IFLNK | 0o444; st['st_nlink'] = 1; st['st_size'] = len(dupes[cluster_id][file_node]); return st
            raise FuseOSError(errno.ENOENT)

        # Debug directories
        if query_type == "debug":
            if len(parts) == 2:
                if parts[1] == "threads":
                    st['st_mode'] = stat.S_IFDIR | 0o555; st['st_nlink'] = 2; return st
                raise FuseOSError(errno.ENOENT)
            if len(parts) == 3 and parts[1] == "threads":
                debug_files = self._get_debug_threads()
                if parts[2] in debug_files:
                    st['st_mode'] = stat.S_IFREG | 0o444; st['st_nlink'] = 1
                    st['st_size'] = len(debug_files[parts[2]].encode('utf-8')); return st
            raise FuseOSError(errno.ENOENT)

        # Workspace directories
        if query_type == "workspace":
            if len(parts) == 2:
                st['st_mode'] = stat.S_IFDIR | 0o555; st['st_nlink'] = 2; return st
            if len(parts) == 3:
                ws_id, file_node = parts[1], parts[2]
                results = self._get_workspace_files(ws_id)
                if file_node in results:
                    st['st_mode'] = stat.S_IFLNK | 0o444; st['st_nlink'] = 1; st['st_size'] = len(results[file_node])
                    try:
                        real_st = os.stat(results[file_node])
                        st['st_mtime'] = real_st.st_mtime
                    except OSError: pass
                    return st
            raise FuseOSError(errno.ENOENT)

        # Search / similar / related
        if query_type in ("search", "similar", "related"):
            try: target = urllib.parse.unquote(parts[1])
            except Exception: raise FuseOSError(errno.ENOENT)
            if ".." in target: raise FuseOSError(errno.EACCES)

            if len(parts) == 2:
                st['st_mode'] = stat.S_IFDIR | 0o555; st['st_nlink'] = 2; return st

            if len(parts) == 3:
                file_node = parts[2]
                results = self._get_results(query_type, target)
                if file_node in results:
                    st['st_mode'] = stat.S_IFLNK | 0o444; st['st_nlink'] = 1; st['st_size'] = len(results[file_node])
                    try:
                        real_st = os.stat(results[file_node])
                        st['st_mtime'] = real_st.st_mtime
                    except OSError: pass
                    return st

        raise FuseOSError(errno.ENOENT)

    def readdir(self, path, fh):
        if ".." in path: raise FuseOSError(errno.EACCES)
        parts = [p for p in path.split('/') if p]

        yield '.'; yield '..'
        if len(parts) == 0:
            for d in ROOT_DIRS: yield d
            return

        query_type = parts[0]
        if len(parts) == 1:
            if query_type == "workspace":
                workspaces = self.dbus.list_workspaces()
                for ws in workspaces: yield str(ws.get("id", ""))
            elif query_type == "triage":
                yield "duplicates"; yield "trash"
            elif query_type == "thread":
                for slug in self._get_thread_list().keys(): yield slug
            elif query_type == "time":
                for v in TIME_VIEWS: yield v
            elif query_type == "recent":
                for v in self._get_time_view_files("recent").keys(): yield v
            elif query_type == "debug":
                yield "threads"
            return

        if query_type == "thread" and len(parts) == 2:
            for v in self._get_thread_files(parts[1]).keys(): yield v
            return

        if query_type == "time" and len(parts) == 2:
            for v in self._get_time_view_files(parts[1]).keys(): yield v
            return

        if query_type == "triage":
            if len(parts) == 2 and parts[1] == "duplicates":
                for cluster_id in self._get_triage_duplicates().keys(): yield cluster_id
            elif len(parts) == 2 and parts[1] == "trash":
                for virtual_name in self._get_triage_trash().keys(): yield virtual_name
            elif len(parts) == 3 and parts[1] == "duplicates":
                dupes = self._get_triage_duplicates()
                cluster_id = parts[2]
                if cluster_id in dupes:
                    for virtual_name in dupes[cluster_id].keys(): yield virtual_name
            return

        if query_type == "debug" and len(parts) == 2 and parts[1] == "threads":
            for v in self._get_debug_threads().keys(): yield v
            return

        if len(parts) == 2:
            if query_type == "workspace":
                results = self._get_workspace_files(parts[1])
                for v in results.keys(): yield v
                return

            try: target = urllib.parse.unquote(parts[1])
            except Exception: return
            if ".." in target: return

            results = self._get_results(query_type, target)
            for v in results.keys(): yield v

    def readlink(self, path):
        if ".." in path: raise FuseOSError(errno.EACCES)
        parts = [p for p in path.split('/') if p]

        query_type = parts[0]

        # Thread symlinks
        if query_type == "thread" and len(parts) == 3:
            thread_files = self._get_thread_files(parts[1])
            if parts[2] in thread_files and parts[2] != "__summary__":
                return thread_files[parts[2]]
            raise FuseOSError(errno.ENOENT)

        # Time symlinks
        if query_type == "time" and len(parts) == 3:
            time_files = self._get_time_view_files(parts[1])
            if parts[2] in time_files:
                return time_files[parts[2]]
            raise FuseOSError(errno.ENOENT)

        # Recent symlinks
        if query_type == "recent" and len(parts) == 2:
            time_files = self._get_time_view_files("recent")
            if parts[1] in time_files:
                return time_files[parts[1]]
            raise FuseOSError(errno.ENOENT)

        # Triage symlinks
        if query_type == "triage":
            if len(parts) == 3 and parts[1] == "trash":
                trash = self._get_triage_trash()
                if parts[2] in trash: return trash[parts[2]]
            if len(parts) == 4 and parts[1] == "duplicates":
                dupes = self._get_triage_duplicates()
                if parts[2] in dupes and parts[3] in dupes[parts[2]]: return dupes[parts[2]][parts[3]]
            raise FuseOSError(errno.ENOENT)

        if len(parts) == 3:
            if query_type == "workspace":
                results = self._get_workspace_files(parts[1])
                if parts[2] in results: return results[parts[2]]

            if query_type in ("search", "similar", "related"):
                try: target = urllib.parse.unquote(parts[1])
                except Exception: raise FuseOSError(errno.ENOENT)
                if ".." in target: raise FuseOSError(errno.EACCES)
                results = self._get_results(query_type, target)
                if parts[2] in results: return results[parts[2]]

        raise FuseOSError(errno.ENOENT)

    def open(self, path, flags):
        """Handle open for virtual files like __summary__."""
        parts = [p for p in path.split('/') if p]
        if len(parts) == 3 and parts[0] == "thread" and parts[2] == "__summary__":
            return 0  # Allow read
        if len(parts) == 3 and parts[0] == "debug" and parts[1] == "threads":
            return 0
        raise FuseOSError(errno.EACCES)

    def read(self, path, size, offset, fh):
        """Read virtual file content (e.g., __summary__)."""
        parts = [p for p in path.split('/') if p]
        if len(parts) == 3 and parts[0] == "thread" and parts[2] == "__summary__":
            thread_files = self._get_thread_files(parts[1])
            content = thread_files.get("__summary__", "")
            data = content.encode('utf-8')
            return data[offset:offset + size]
        if len(parts) == 3 and parts[0] == "debug" and parts[1] == "threads":
            debug_files = self._get_debug_threads()
            content = debug_files.get(parts[2], "")
            data = content.encode('utf-8')
            return data[offset:offset + size]
        raise FuseOSError(errno.ENOENT)

    # ── Write operations blocked ──────────────────────────────────────────

    def chmod(self, path, mode): raise FuseOSError(errno.EROFS)
    def chown(self, path, uid, gid): raise FuseOSError(errno.EROFS)
    def create(self, path, mode, fi=None): raise FuseOSError(errno.EROFS)
    def mkdir(self, path, mode): raise FuseOSError(errno.EROFS)
    def rmdir(self, path): raise FuseOSError(errno.EROFS)
    def rename(self, old, new): raise FuseOSError(errno.EROFS)
    def unlink(self, path): raise FuseOSError(errno.EROFS)
    def symlink(self, target, source): raise FuseOSError(errno.EROFS)
    def write(self, path, buf, offset, fh): raise FuseOSError(errno.EROFS)
    def truncate(self, path, length, fh=None): raise FuseOSError(errno.EROFS)
    def mknod(self, path, mode, dev): raise FuseOSError(errno.EROFS)
    def utimens(self, path, times=None): raise FuseOSError(errno.EROFS)

def main():
    if len(sys.argv) < 2:
        print("Usage: anion-fuse <mountpoint>")
        sys.exit(1)

    mountpoint = sys.argv[1]
    if not os.path.exists(mountpoint):
        os.makedirs(mountpoint, exist_ok=True)

    logger = EventLogger()
    logger.log_event("system", "fuse.mounted", {"mountpoint": mountpoint})
    try:
        FUSE(AnionSemanticFS(mountpoint), mountpoint, nothreads=True, foreground=True, ro=True, allow_other=False)
    finally:
        logger.log_event("system", "fuse.unmounted", {"mountpoint": mountpoint})

if __name__ == '__main__':
    main()
