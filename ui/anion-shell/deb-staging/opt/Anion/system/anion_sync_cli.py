#!/usr/bin/env python3
"""
Anion Phase 7: Sync Status CLI

Usage:
  anion-sync status
  anion-sync log [--limit N]
  anion-sync enable <category>
  anion-sync disable <category>
"""

import argparse
import json
import sys

from pydbus import SessionBus


def main():
    parser = argparse.ArgumentParser(description="Anion Sync Status CLI")
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("status", help="Show sync status")

    log_cmd = sub.add_parser("log", help="Show sync log")
    log_cmd.add_argument("--limit", type=int, default=10)

    enable = sub.add_parser("enable", help="Enable a sync category")
    enable.add_argument("category")

    disable = sub.add_parser("disable", help="Disable a sync category")
    disable.add_argument("category")

    args = parser.parse_args()
    if not args.command:
        parser.print_help()
        return

    bus = SessionBus()
    try:
        srv = bus.get("org.anion.v1.Sync")
    except Exception as e:
        print(f"Error: could not connect to org.anion.v1.Sync: {e}", file=sys.stderr)
        return

    if args.command == "status":
        status = json.loads(srv.GetSyncStatus())
        global_str = "ENABLED" if status.get("global_enabled") else "DISABLED"
        print(f"Sync: {global_str}\n")
        cats = status.get("categories", {})
        for name, info in cats.items():
            enabled = "✓" if info.get("enabled") else "✗"
            strategy = info.get("conflict_strategy", "?")
            last = info.get("last_sync") or "never"
            desc = info.get("description", "")
            print(f"  {enabled} {name:<25s}  strategy={strategy:<6s}  last_sync={last}  {desc}")

    elif args.command == "log":
        entries = json.loads(srv.GetSyncLog(args.limit))
        if not entries:
            print("No sync log entries.")
            return
        for e in entries:
            print(f"  [{e.get('ts', '')}] {e.get('direction', ''):<8s} {e.get('category', ''):<25s} device={e.get('device_id', '')[:8]}  status={e.get('status', '')}")

    elif args.command == "enable":
        ok = srv.SetCategoryEnabled(args.category, True)
        print(f"Category '{args.category}' enabled." if ok else f"Failed to enable '{args.category}'.")

    elif args.command == "disable":
        ok = srv.SetCategoryEnabled(args.category, False)
        print(f"Category '{args.category}' disabled." if ok else f"Failed to disable '{args.category}'.")


if __name__ == "__main__":
    main()
