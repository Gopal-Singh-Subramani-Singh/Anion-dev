#!/usr/bin/env python3
"""
Anion Phase 2: Semantic Filesystem Projection (FUSE layer).
Projects D-Bus Search and Similar results as symlink directories.
"""

import os
import sys
import stat
import errno
import time
import json
import urllib.parse
from fuse import FUSE, FuseOSError, Operations
from pydbus import SessionBus
from dbus.exceptions import DBusException

# Add system path to import Anion modules
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from anion_ct import EventLogger

class AnionSemanticFS(Operations):
    def __init__(self, mountpoint):
        self.mountpoint = mountpoint
        self.logger = EventLogger()
        self.bus = SessionBus()
        self.search_service = None
        self.workspace_service = None
        self._connect_dbus()

        # Cache structure: {(type, query): (timestamp, result_list)}
        self.cache = {}
        self.cache_ttl = int(os.environ.get("ANION_FUSE_CACHE_TTL", "30"))
        
    def _connect_dbus(self):
        try:
            self.search_service = self.bus.get("org.anion.v1.Search", "/org/anion/v1/Search")
        except Exception as e:
            self.logger.log_event("system", "fuse.error", {"op": "connect_dbus", "error": str(e)})
        try:
            self.workspace_service = self.bus.get("org.anion.v1.Workspace")
        except Exception:
            pass  # workspace service optional

    def _get_results(self, query_type, target):
        # Security: block path traversal attempts. 
        # For 'similar', target IS a file path, so it will start with '/'.
        if ".." in target:
            return {}

        now = time.time()
        cache_key = (query_type, target)
        
        # Check cache
        if cache_key in self.cache:
            ts, results = self.cache[cache_key]
            if now - ts < self.cache_ttl:
                return results

        if not self.search_service:
            self._connect_dbus()
            if not self.search_service:
                return {}

        results = []
        try:
            # Add timeout to D-Bus call if possible (pydbus usually doesn't expose it easily, 
            # but we can wrap with a thread if needed, or rely on system default).
            # Here we wrap in a try-except to catch timeouts/service failures.
            start_t = time.time()
            res_str = "[]"
            
            # Using synchronous calls, we catch DBusException for failures
            if query_type == "search":
                res_str = self.search_service.Search(target, 50)
            elif query_type == "similar":
                res_str = self.search_service.Similar(target, 50)
            
            if res_str is None:
                res_str = "[]"
                
            results = json.loads(res_str)
            if not isinstance(results, list):
                results = []
                
            latency_ms = int((time.time() - start_t) * 1000)
            self.logger.log_event("system", "fuse.query", {
                "type": query_type,
                "query": target,
                "result_count": len(results),
                "latency_ms": latency_ms,
                "cache_hit": False
            })
            
            # Format results into symlink mapping: { virtual_filename: target_path }
            parsed_results = {}
            for i, r in enumerate(results):
                if not isinstance(r, dict): continue
                real_path = r.get("path")
                if not real_path:
                    continue
                
                # Security: ensure file manager compatible and safe
                basename = os.path.basename(real_path)
                if not basename or basename in ('.', '..'):
                    continue
                    
                virtual_name = f"{i+1:02d}_{basename}"
                parsed_results[virtual_name] = real_path
                
            self.cache[cache_key] = (now, parsed_results)
            return parsed_results
            
        except DBusException as de:
             self.logger.log_event("system", "fuse.error", {"op": f"query_{query_type}", "error": "DBusTimeoutOrError", "details": str(de)})
             # Don't cache failures for long
             return {}
        except Exception as e:
            self.logger.log_event("system", "fuse.error", {"op": f"query_{query_type}", "error": str(e)})
            return {}

    def getattr(self, path, fh=None):
        """Called by FUSE to get attributes of a file/directory."""
        
        # Security: global traversal check
        if ".." in path:
            raise FuseOSError(errno.EACCES)

        parts = [p for p in path.split('/') if p]
        
        st = {
            'st_uid': os.getuid(),
            'st_gid': os.getgid(),
        }
        
        now = time.time()
        st['st_atime'] = now
        st['st_mtime'] = now
        st['st_ctime'] = now

        # Root and top level dirs
        if len(parts) == 0:
            st['st_mode'] = stat.S_IFDIR | 0o555
            st['st_nlink'] = 2
            return st
            
        if len(parts) == 1:
            if parts[0] in ("search", "similar", "tag", "workspace"):
                st['st_mode'] = stat.S_IFDIR | 0o555
                st['st_nlink'] = 2
                return st
            raise FuseOSError(errno.ENOENT)

        # Dirs under /search/ or /similar/
        if len(parts) >= 2:
            query_type = parts[0]
            
            if query_type == "tag":
                if len(parts) == 2:
                    st['st_mode'] = stat.S_IFDIR | 0o555
                    st['st_nlink'] = 2
                    return st
                raise FuseOSError(errno.ENOENT)

            # Phase 5: /workspace/<id>/ and /workspace/<id>/<file>
            if query_type == "workspace":
                if len(parts) == 2:
                    st['st_mode'] = stat.S_IFDIR | 0o555
                    st['st_nlink'] = 2
                    return st
                if len(parts) == 3:
                    ws_id = parts[1]
                    file_node = parts[2]
                    results = self._get_workspace_files(ws_id)
                    if file_node in results:
                        st['st_mode'] = stat.S_IFLNK | 0o444
                        st['st_nlink'] = 1
                        st['st_size'] = len(results[file_node])
                        try:
                            real_st = os.stat(results[file_node])
                            st['st_mtime'] = real_st.st_mtime
                            st['st_atime'] = real_st.st_atime
                        except OSError:
                            pass
                        return st
                raise FuseOSError(errno.ENOENT)

            if query_type in ("search", "similar"):
                encoded_target = parts[1]
                try:
                    target = urllib.parse.unquote(encoded_target)
                except Exception:
                    raise FuseOSError(errno.ENOENT)
                
                # Security: block traversal via unquoting
                if ".." in target:
                    raise FuseOSError(errno.EACCES)

                # The directory itself (/semantic/search/query)
                if len(parts) == 2:
                    st['st_mode'] = stat.S_IFDIR | 0o555
                    st['st_nlink'] = 2
                    return st
                    
                # Inside the directory (/semantic/search/query/01_file.txt)
                if len(parts) == 3:
                    file_node = parts[2]
                    results = self._get_results(query_type, target)
                    if file_node in results:
                        st['st_mode'] = stat.S_IFLNK | 0o444
                        st['st_nlink'] = 1
                        st['st_size'] = len(results[file_node])
                        
                        # Use actual file's mtime if possible, fallback to now
                        try:
                            # Use lstat because we are representing a symlink
                            real_st = os.stat(results[file_node])
                            st['st_mtime'] = real_st.st_mtime
                            st['st_atime'] = real_st.st_atime
                        except OSError:
                            pass
                        return st
                
        raise FuseOSError(errno.ENOENT)

    def readdir(self, path, fh):
        """Called by FUSE to read the directory contents."""
        if ".." in path:
            raise FuseOSError(errno.EACCES)

        parts = [p for p in path.split('/') if p]
        
        # Base entries
        yield '.'
        yield '..'

        if len(parts) == 0:
            for d in ['search', 'similar', 'tag', 'workspace']:
                yield d
            return

        if len(parts) == 1:
            if parts[0] == "workspace":
                # List workspace IDs
                for ws_id in self._list_workspace_ids():
                    yield ws_id
            return

        if len(parts) == 2:
            query_type = parts[0]
            if query_type == "tag":
                return

            # Phase 5: list files in workspace
            if query_type == "workspace":
                ws_id = parts[1]
                results = self._get_workspace_files(ws_id)
                for virtual_name in results.keys():
                    yield virtual_name
                return

            encoded_target = parts[1]
            try:
                target = urllib.parse.unquote(encoded_target)
            except Exception:
                return

            if ".." in target:
                return

            results = self._get_results(query_type, target)
            for virtual_name in results.keys():
                yield virtual_name

    def readlink(self, path):
        """Called by FUSE to resolve a symlink."""
        if ".." in path:
            raise FuseOSError(errno.EACCES)

        parts = [p for p in path.split('/') if p]
        if len(parts) == 3:
            # Phase 5: workspace symlinks
            if parts[0] == "workspace":
                ws_id = parts[1]
                file_node = parts[2]
                results = self._get_workspace_files(ws_id)
                if file_node in results:
                    return results[file_node]
                raise FuseOSError(errno.ENOENT)

            if parts[0] in ("search", "similar"):
                query_type = parts[0]
                try:
                    target = urllib.parse.unquote(parts[1])
                except Exception:
                    raise FuseOSError(errno.ENOENT)
                    
                if ".." in target:
                    raise FuseOSError(errno.EACCES)

                file_node = parts[2]
                results = self._get_results(query_type, target)
                if file_node in results:
                    return results[file_node]
                
        raise FuseOSError(errno.ENOENT)

    def _get_workspace_files(self, ws_id_str: str) -> dict:
        """Get files for a workspace as {virtual_name: real_path}."""
        cache_key = ("workspace", ws_id_str)
        now = time.time()
        if cache_key in self.cache:
            ts, results = self.cache[cache_key]
            if now - ts < self.cache_ttl:
                return results

        if not self.workspace_service:
            try:
                self.workspace_service = self.bus.get("org.anion.v1.Workspace")
            except Exception:
                return {}

        try:
            ws_json = self.workspace_service.GetWorkspace(int(ws_id_str))
            ws = json.loads(ws_json) if ws_json else {}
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

    def _list_workspace_ids(self) -> list:
        """List workspace IDs for FUSE directory listing."""
        if not self.workspace_service:
            try:
                self.workspace_service = self.bus.get("org.anion.v1.Workspace")
            except Exception:
                return []
        try:
            ws_json = self.workspace_service.ListWorkspaces()
            workspaces = json.loads(ws_json) if ws_json else []
            return [str(ws.get("id", "")) for ws in workspaces if ws.get("id")]
        except Exception:
            return []

    # All mutations raise Read-Only File System error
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
    # Ensure read-only mode explicitly
    logger.log_event("system", "fuse.mounted", {"mountpoint": mountpoint})
    try:
        FUSE(AnionSemanticFS(mountpoint), mountpoint, nothreads=True, foreground=True, ro=True, allow_other=False)
    finally:
        logger.log_event("system", "fuse.unmounted", {"mountpoint": mountpoint})

if __name__ == '__main__':
    main()
