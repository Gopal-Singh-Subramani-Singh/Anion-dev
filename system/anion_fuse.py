#!/usr/bin/env python3
"""
Anion FUSE Mount (Virtual Projection layer).
Projects Semantic Graph, Workspaces, and Triage elements as dynamic bash directories.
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

class AnionSemanticFS(Operations):
    def __init__(self, mountpoint):
        self.mountpoint = mountpoint
        self.logger = EventLogger()
        self.dbus = DBusBridge()
        
        # Cache structure: {(type, query): (timestamp, result_list)}
        self.cache = {}
        self.cache_ttl = int(os.environ.get("ANION_FUSE_CACHE_TTL", "30"))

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

    def getattr(self, path, fh=None):
        if ".." in path: raise FuseOSError(errno.EACCES)
        parts = [p for p in path.split('/') if p]
        
        st = {'st_uid': os.getuid(), 'st_gid': os.getgid()}
        now = time.time()
        st['st_atime'] = now; st['st_mtime'] = now; st['st_ctime'] = now

        if len(parts) == 0:
            st['st_mode'] = stat.S_IFDIR | 0o555; st['st_nlink'] = 2; return st
            
        if len(parts) == 1:
            if parts[0] in ("search", "similar", "related", "tag", "workspace", "triage"):
                st['st_mode'] = stat.S_IFDIR | 0o555; st['st_nlink'] = 2; return st
            raise FuseOSError(errno.ENOENT)

        query_type = parts[0]

        if query_type == "triage":
            if len(parts) == 2:
                if parts[1] in ("duplicates", "trash"):
                    st['st_mode'] = stat.S_IFDIR | 0o555; st['st_nlink'] = 2; return st
                raise FuseOSError(errno.ENOENT)
            if len(parts) == 3 and parts[1] == "duplicates":
                # The cluster directory itself
                cluster_id = parts[2]
                dupes = self._get_triage_duplicates()
                if cluster_id in dupes:
                    st['st_mode'] = stat.S_IFDIR | 0o555; st['st_nlink'] = 2; return st
            if len(parts) == 3 and parts[1] == "trash":
                # Symlinks inside trash
                file_node = parts[2]
                trash_items = self._get_triage_trash()
                if file_node in trash_items:
                    st['st_mode'] = stat.S_IFLNK | 0o444; st['st_nlink'] = 1; st['st_size'] = len(trash_items[file_node]); return st
            if len(parts) == 4 and parts[1] == "duplicates":
                # Symlinks inside a cluster directory
                cluster_id = parts[2]
                file_node = parts[3]
                dupes = self._get_triage_duplicates()
                if cluster_id in dupes and file_node in dupes[cluster_id]:
                    st['st_mode'] = stat.S_IFLNK | 0o444; st['st_nlink'] = 1; st['st_size'] = len(dupes[cluster_id][file_node]); return st
            raise FuseOSError(errno.ENOENT)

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
            for d in ['search', 'similar', 'related', 'tag', 'workspace', 'triage']: yield d
            return

        query_type = parts[0]
        if len(parts) == 1:
            if query_type == "workspace":
                workspaces = self.dbus.list_workspaces()
                for ws in workspaces: yield str(ws.get("id", ""))
            elif query_type == "triage":
                yield "duplicates"; yield "trash"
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
