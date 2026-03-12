#!/usr/bin/env python3
import os
import sys
import time
import json
from pathlib import Path
import fnmatch
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler

from anion_ct import EventLogger, INDEX_ROOTS, EXCLUDE_DIRS, EXCLUDE_GLOBS

class FsWatchHandler(FileSystemEventHandler):
    def __init__(self, logger: EventLogger):
        self.logger = logger

    def _should_watch(self, path: str) -> bool:
        P = Path(path)
        if any(part in EXCLUDE_DIRS for part in P.parts):
            return False
        for g in EXCLUDE_GLOBS:
            if fnmatch.fnmatch(str(P), g):
                return False
        return True

    def on_created(self, event):
        if not event.is_directory:
            p = os.path.realpath(os.path.expanduser(event.src_path))
            if self._should_watch(p):
                self.logger.log_event("system", "fs.created", {"path": p, "subsystem": "fs_watch"})

    def on_modified(self, event):
        if not event.is_directory:
            p = os.path.realpath(os.path.expanduser(event.src_path))
            if self._should_watch(p):
                self.logger.log_event("system", "fs.modified", {"path": p, "subsystem": "fs_watch"})

    def on_deleted(self, event):
        if not event.is_directory:
            p = os.path.realpath(os.path.expanduser(event.src_path))
            if self._should_watch(p):
                self.logger.log_event("system", "fs.deleted", {"path": p, "subsystem": "fs_watch"})

    def on_moved(self, event):
        if not event.is_directory:
            sp = os.path.realpath(os.path.expanduser(event.src_path))
            dp = os.path.realpath(os.path.expanduser(event.dest_path))
            if self._should_watch(sp):
                self.logger.log_event("system", "fs.deleted", {"path": sp, "subsystem": "fs_watch"})
            if self._should_watch(dp):
                self.logger.log_event("system", "fs.created", {"path": dp, "subsystem": "fs_watch"})

def perform_initial_crawl(logger: EventLogger, handler: FsWatchHandler, roots: list[str]):
    print("[fs-watch] Starting initial crawl...")
    for root in roots:
        for dirpath, dirnames, filenames in os.walk(root):
            # filter directories
            dirnames[:] = [d for d in dirnames if handler._should_watch(os.path.join(dirpath, d))]
            for f in filenames:
                file_path = os.path.join(dirpath, f)
                if handler._should_watch(file_path):
                    logger.log_event("system", "fs.modified", {"path": file_path, "subsystem": "fs_watch"})
    print("[fs-watch] Initial crawl complete.")

def main():
    logger = EventLogger()
    handler = FsWatchHandler(logger)
    observer = Observer()
    
    roots = [r for r in INDEX_ROOTS if os.path.isdir(r)]
    for r in roots:
        observer.schedule(handler, r, recursive=True)
        print(f"[fs-watch] Observing: {r}")
        
    observer.start()
    
    # Run initial crawl after starting observer so we don't miss anything
    perform_initial_crawl(logger, handler, roots)
    
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        observer.stop()
    observer.join()

if __name__ == "__main__":
    main()
