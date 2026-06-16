#!/usr/bin/env python3
"""
Anion Context CLI — manage context snapshots.

Usage:
  anion-context list [--limit N]
  anion-context get <snapshot_id>
  anion-context search <query> [--limit N]
  anion-context clear --all
  anion-context prune --before <timestamp>
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def cmd_list(args):
    from pydbus import SessionBus
    bus = SessionBus()
    ctx = bus.get("org.anion.v1.Context")
    result = json.loads(ctx.GetRecentContexts(args.limit, ""))
    if not result:
        print("No snapshots found.")
        return
    for snap in result:
        sid = snap.get("id", "?")
        ts = snap.get("ts", "")
        app = snap.get("active_app", "")
        title = snap.get("active_window_title", "")
        snippet = (snap.get("focused_text_snippet") or "")[:60]
        linked = snap.get("linked_file_id") or ""
        link_str = f" [file:{linked}]" if linked else ""
        print(f"  [{sid}] {ts}  {app} | {title}{link_str}")
        if snippet:
            print(f"         {snippet}...")
        print()


def cmd_get(args):
    from pydbus import SessionBus
    bus = SessionBus()
    ctx = bus.get("org.anion.v1.Context")
    result = json.loads(ctx.GetContextById(args.snapshot_id))
    if not result:
        print(f"Snapshot {args.snapshot_id} not found.")
        return
    print(json.dumps(result, indent=2))


def cmd_search(args):
    from pydbus import SessionBus
    bus = SessionBus()
    ctx = bus.get("org.anion.v1.Context")
    result = json.loads(ctx.SearchContextual(args.query, args.limit))
    if not result:
        print("No results found.")
        return
    for snap in result:
        sid = snap.get("id", "?")
        ts = snap.get("ts", "")
        app = snap.get("active_app", "")
        snippet = (snap.get("focused_text_snippet") or "")[:80]
        print(f"  [{sid}] {ts}  {app}")
        if snippet:
            print(f"         {snippet}...")
        print()


def cmd_clear(args):
    from anion_ct import EventLogger
    logger = EventLogger()
    with logger._lock:
        cur = logger._conn.cursor()
        cur.execute("SELECT COUNT(*) FROM context_snapshots")
        count = cur.fetchone()[0]
        cur.execute("DELETE FROM context_snapshots")
        cur.execute("DELETE FROM context_index")
        logger._conn.commit()
    print(f"Cleared {count} snapshot(s).")


def cmd_prune(args):
    from anion_ct import EventLogger
    logger = EventLogger()
    with logger._lock:
        cur = logger._conn.cursor()
        cur.execute("SELECT COUNT(*) FROM context_snapshots WHERE ts < ?", (args.before,))
        count = cur.fetchone()[0]
        cur.execute("DELETE FROM context_snapshots WHERE ts < ?", (args.before,))
        cur.execute("DELETE FROM context_index WHERE snapshot_id NOT IN (SELECT id FROM context_snapshots)")
        logger._conn.commit()
    print(f"Pruned {count} snapshot(s) before {args.before}.")


def main():
    parser = argparse.ArgumentParser(
        prog="anion-context",
        description="Anion Context CLI — manage context snapshots",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # list
    p_list = sub.add_parser("list", help="List recent context snapshots")
    p_list.add_argument("--limit", type=int, default=10)
    p_list.set_defaults(func=cmd_list)

    # get
    p_get = sub.add_parser("get", help="Get a single snapshot by ID")
    p_get.add_argument("snapshot_id", type=int)
    p_get.set_defaults(func=cmd_get)

    # search
    p_search = sub.add_parser("search", help="Search context snapshots")
    p_search.add_argument("query", type=str)
    p_search.add_argument("--limit", type=int, default=10)
    p_search.set_defaults(func=cmd_search)

    # clear
    p_clear = sub.add_parser("clear", help="Clear all snapshots")
    p_clear.add_argument("--all", required=True, action="store_true")
    p_clear.set_defaults(func=cmd_clear)

    # prune
    p_prune = sub.add_parser("prune", help="Prune snapshots before a timestamp")
    p_prune.add_argument("--before", required=True, type=str, help="ISO timestamp")
    p_prune.set_defaults(func=cmd_prune)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
