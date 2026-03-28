#!/usr/bin/env python3
"""
Anion Phase 6: Snapshot CLI

Usage:
    anion-snapshot create <path>       Create a snapshot
    anion-snapshot list [path]         List snapshots (optionally filtered by path)
    anion-snapshot preview <id>        Preview what restore would change
    anion-snapshot restore <id>        Restore from snapshot (creates backup first)
    anion-snapshot delete <id>         Delete a snapshot
    anion-snapshot detect <path>       Check filesystem type
"""

import argparse
import json
import os
import sys

from pydbus import SessionBus


def get_service():
    bus = SessionBus()
    return bus.get("org.anion.v1.Snapshots")


def _format_size(size_bytes):
    """Format bytes into human-readable size."""
    if size_bytes is None:
        return "N/A"
    for unit in ("B", "KB", "MB", "GB"):
        if abs(size_bytes) < 1024.0:
            return f"{size_bytes:.1f} {unit}"
        size_bytes /= 1024.0
    return f"{size_bytes:.1f} TB"


def cmd_create(args):
    svc = get_service()
    path = os.path.abspath(os.path.expanduser(args.path))
    result = json.loads(svc.CreateSnapshot(path))
    if result.get("ok"):
        print(f"✓ Snapshot created:")
        print(f"  ID:       {result.get('snapshot_id')}")
        print(f"  Path:     {result.get('path')}")
        print(f"  Method:   {result.get('method')}")
        print(f"  Size:     {_format_size(result.get('size_bytes'))}")
        print(f"  Created:  {result.get('created_at')}")
    else:
        print(f"✗ Failed: {result.get('error', 'Unknown error')}", file=sys.stderr)
        sys.exit(1)


def cmd_list(args):
    svc = get_service()
    path = os.path.abspath(os.path.expanduser(args.path)) if args.path else ""
    snapshots = json.loads(svc.ListSnapshots(path))
    if not snapshots:
        if path:
            print(f"No snapshots found for {path}")
        else:
            print("No snapshots found.")
        return
    print(f"Snapshots ({len(snapshots)}):")
    for snap in snapshots:
        ws_tag = f" [ws:{snap.get('workspace_id')}]" if snap.get('workspace_id') else ""
        print(f"  [{snap['id']}] {snap['path']}{ws_tag}")
        print(f"       Created: {snap.get('created_at', 'N/A')}  Size: {_format_size(snap.get('size_bytes'))}")


def cmd_preview(args):
    svc = get_service()
    result = json.loads(svc.PreviewRestore(int(args.id)))
    if not result.get("ok"):
        print(f"✗ Preview failed: {result.get('error', 'Unknown error')}", file=sys.stderr)
        sys.exit(1)

    diff = result.get("diff", {})
    total = result.get("total_changes", 0)
    print(f"Preview restore of snapshot {args.id}:")
    print(f"  Original: {result.get('original_path')}")
    print(f"  Snapshot:  {result.get('created_at')}")
    print(f"  Total changes: {total}")

    if diff.get("modified"):
        print(f"\n  Modified ({len(diff['modified'])}):")
        for f in diff["modified"]:
            print(f"    ~ {f}")
    if diff.get("added"):
        print(f"\n  Added since snapshot ({len(diff['added'])}):")
        for f in diff["added"]:
            print(f"    + {f}")
    if diff.get("removed"):
        print(f"\n  Removed since snapshot ({len(diff['removed'])}):")
        for f in diff["removed"]:
            print(f"    - {f}")
    if diff.get("unchanged"):
        print(f"\n  Unchanged: {len(diff['unchanged'])} file(s)")


def cmd_restore(args):
    svc = get_service()

    # Show preview first
    preview = json.loads(svc.PreviewRestore(int(args.id)))
    if not preview.get("ok"):
        print(f"✗ Preview failed: {preview.get('error', 'Unknown error')}", file=sys.stderr)
        sys.exit(1)

    total = preview.get("total_changes", 0)
    if total == 0:
        print("No changes detected. Nothing to restore.")
        return

    print(f"About to restore {preview.get('original_path')} from snapshot {args.id}")
    print(f"  {total} change(s) will be applied.")
    print(f"  A safety backup will be created first.")

    if not args.yes:
        confirm = input("\nProceed? [y/N] ").strip().lower()
        if confirm not in ("y", "yes"):
            print("Aborted.")
            return

    result = json.loads(svc.RestoreSnapshot(int(args.id)))
    if result.get("ok"):
        print(f"✓ Restored successfully!")
        print(f"  Backup snapshot ID: {result.get('backup_id', 'N/A')}")
        print(f"  {result.get('message', '')}")
    else:
        print(f"✗ Restore failed: {result.get('error', 'Unknown error')}", file=sys.stderr)
        backup_id = result.get("backup_id")
        if backup_id:
            print(f"  Safety backup was created at snapshot {backup_id}")
        sys.exit(1)


def cmd_delete(args):
    svc = get_service()
    result = json.loads(svc.DeleteSnapshot(int(args.id)))
    if result.get("ok"):
        print(f"✓ Snapshot {args.id} deleted.")
    else:
        print(f"✗ Delete failed: {result.get('error', 'Unknown error')}", file=sys.stderr)
        sys.exit(1)


def cmd_detect(args):
    svc = get_service()
    path = os.path.abspath(os.path.expanduser(args.path))
    result = json.loads(svc.DetectFilesystem(path))
    btrfs_icon = "✓" if result.get("btrfs") else "✗"
    print(f"Filesystem detection for {path}:")
    print(f"  Type:  {result.get('fs_type', 'unknown')}")
    print(f"  btrfs: {btrfs_icon} {'Yes (native snapshots)' if result.get('btrfs') else 'No (using copy-based snapshots)'}")


def main():
    parser = argparse.ArgumentParser(prog="anion-snapshot", description="Anion Snapshot CLI")
    subparsers = parser.add_subparsers(dest="command")

    p_create = subparsers.add_parser("create", help="Create a snapshot")
    p_create.add_argument("path", type=str, help="Path to snapshot")

    p_list = subparsers.add_parser("list", help="List snapshots")
    p_list.add_argument("path", type=str, nargs="?", default="", help="Filter by path")

    p_preview = subparsers.add_parser("preview", help="Preview restore changes")
    p_preview.add_argument("id", type=str, help="Snapshot ID")

    p_restore = subparsers.add_parser("restore", help="Restore from snapshot")
    p_restore.add_argument("id", type=str, help="Snapshot ID")
    p_restore.add_argument("-y", "--yes", action="store_true", help="Skip confirmation prompt")

    p_delete = subparsers.add_parser("delete", help="Delete a snapshot")
    p_delete.add_argument("id", type=str, help="Snapshot ID")

    p_detect = subparsers.add_parser("detect", help="Detect filesystem type")
    p_detect.add_argument("path", type=str, help="Path to check")

    args = parser.parse_args()

    commands = {
        "create": cmd_create,
        "list": cmd_list,
        "preview": cmd_preview,
        "restore": cmd_restore,
        "delete": cmd_delete,
        "detect": cmd_detect,
    }

    if args.command in commands:
        try:
            commands[args.command](args)
        except Exception as e:
            print(f"Error: {e}", file=sys.stderr)
            print("Is anion-snapshots D-Bus service running?", file=sys.stderr)
            sys.exit(1)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
