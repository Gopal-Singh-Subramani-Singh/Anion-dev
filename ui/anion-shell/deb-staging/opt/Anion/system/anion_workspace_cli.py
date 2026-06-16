#!/usr/bin/env python3
"""
Anion Phase 5.1: Workspace CLI

Usage:
    anion-workspace list
    anion-workspace detect
    anion-workspace resume <id>
    anion-workspace create <name> [--files file1 file2 ...]
    anion-workspace rename <id> <name>
    anion-workspace get <id>
    anion-workspace active
    anion-workspace pin <id>
    anion-workspace unpin
    anion-workspace preview <id>
    anion-workspace history <id> [--limit N]
    anion-workspace merge <target_id> <source_id>
    anion-workspace remove <id> <file_path>
    anion-workspace remote
    anion-workspace resume-remote <device_id> <workspace_id>
"""

import argparse
import json
import os
import sys

from pydbus import SessionBus


def get_service():
    bus = SessionBus()
    return bus.get("org.anion.v1.Workspace")


def resolve_id(svc, id_or_name: str) -> int:
    """Tries to convert input to ID, otherwise searches by name."""
    try:
        return int(id_or_name)
    except ValueError:
        # Search by name
        data = json.loads(svc.ListWorkspaces())
        for ws in data:
            if ws["name"].lower() == id_or_name.lower():
                return int(ws["id"])
        raise ValueError(f"Could not find workspace ID or name matching '{id_or_name}'")


def cmd_list(args):
    svc = get_service()
    data = json.loads(svc.ListWorkspaces())
    if not data:
        print("No active workspaces found.")
        return
    for ws in data:
        active = " ★" if ws.get("is_active") else ""
        pinned = " 📌" if ws.get("is_pinned") else ""
        score = f"(Score: {ws.get('active_score', 0):.1f})"
        print(f"  [{ws['id']}] {ws['name']}{active}{pinned} {score} (last active: {ws.get('last_active_ts', 'N/A')})")


def cmd_detect(args):
    svc = get_service()
    data = json.loads(svc.DetectWorkspaces())
    print(f"Detection complete. Currently tracking {len(data)} workspace(s):")
    cmd_list(args)


def cmd_resume(args):
    svc = get_service()
    ws_id = resolve_id(svc, args.id)
    result = json.loads(svc.ResumeWorkspace(ws_id))
    opened = result.get("opened", [])
    if opened:
        print(f"Resumed workspace {ws_id}. Opened {len(opened)} file(s):")
        for f in opened:
            print(f"  → {f}")
    else:
        print(f"Resumed workspace {args.id}. No files to open.")


def cmd_create(args):
    svc = get_service()
    seeds = []
    if args.files:
        for f in args.files:
            abs_path = os.path.abspath(os.path.expanduser(f))
            seeds.append({"entity_id": abs_path, "entity_type": "file", "score": 1.0})
    result = json.loads(svc.CreateWorkspace(args.name, json.dumps(seeds)))
    print(f"Created workspace [{result.get('id')}] \"{result.get('name')}\"")


def cmd_rename(args):
    svc = get_service()
    ws_id = resolve_id(svc, args.id)
    ok = svc.RenameWorkspace(ws_id, args.name)
    if ok:
        print(f"Renamed workspace {ws_id} to \"{args.name}\"")
    else:
        print(f"Failed to rename workspace {ws_id}")


def _print_ws_details(data: dict):
    if not data:
        print("Workspace not found.")
        return
    print(f"Workspace [{data['id']}]: {data['name']}")
    print(f"  Created: {data.get('created_at', 'N/A')}")
    print(f"  Last active: {data.get('last_active_ts', 'N/A')}")
    print(f"  Status: {data.get('status', 'active')}")
    print(f"  Active Score: {data.get('active_score', 0):.2f}")
    print(f"  Active: {'Yes' if data.get('is_active') else 'No'}")
    print(f"  Pinned: {'Yes' if data.get('is_pinned') else 'No'}")
    entities = data.get("entities", [])
    if entities:
        print(f"  Entities ({len(entities)}):")
        for e in entities:
            role_mark = "⭐ " if e.get("role") == "primary_file" else "   "
            print(f"    {role_mark}[{e.get('entity_type', '?')}] {e.get('entity_id', '?')} (Score: {e.get('score', 0):.2f})")


def cmd_get(args):
    svc = get_service()
    ws_id = resolve_id(svc, args.id)
    data = json.loads(svc.GetWorkspace(ws_id))
    _print_ws_details(data)


def cmd_active(args):
    svc = get_service()
    data = json.loads(svc.GetActiveWorkspace())
    if not data:
        print("No active workspace.")
        return
    _print_ws_details(data)


def cmd_pin(args):
    svc = get_service()
    ws_id = resolve_id(svc, args.id)
    if svc.PinWorkspace(ws_id):
        print(f"Pinned workspace {ws_id}. It is now the active workspace.")
    else:
        print(f"Failed to pin workspace {ws_id}")


def cmd_unpin(args):
    svc = get_service()
    if svc.UnpinWorkspace():
        print("Unpinned the active workspace. Standard automatic switching is now enabled.")
    else:
        print("No pinned workspace to unpin.")


def cmd_preview(args):
    svc = get_service()
    ws_id = resolve_id(svc, args.id)
    data = json.loads(svc.PreviewWorkspace(ws_id))
    print(f"Preview workspace {ws_id}:")
    print(f"  {data.get('summary', '')}")
    print("Files targeted for resume:")
    for f in data.get("files", []):
        print(f"  → {f}")


def cmd_history(args):
    svc = get_service()
    ws_id = resolve_id(svc, args.id)
    limit = getattr(args, "limit", 50)
    data = json.loads(svc.GetWorkspaceHistory(ws_id, limit))
    if not data:
        print(f"No recent activity found for workspace {ws_id}.")
        return
    print(f"Recent Activity (Workspace {args.id}):")
    for r in data:
        print(f"  [{r['ts']}] {r['event_type']} -> {r['entity_id']}")


def cmd_merge(args):
    svc = get_service()
    t_id = resolve_id(svc, args.target_id)
    s_id = resolve_id(svc, args.source_id)
    data = json.loads(svc.MergeWorkspaces(t_id, s_id))
    print(f"Merged workspace {s_id} into workspace {t_id}.")
    _print_ws_details(data)


def cmd_remove(args):
    svc = get_service()
    ws_id = resolve_id(svc, args.id)
    abs_path = os.path.abspath(os.path.expanduser(args.file))
    if svc.RemoveFromWorkspace(ws_id, abs_path, "file"):
        print(f"Removed '{abs_path}' from workspace {ws_id}")
    else:
        print(f"Failed to remove '{abs_path}' from workspace {args.id}")


def cmd_remote(args):
    svc = get_service()
    data = json.loads(svc.ListRemoteWorkspaces())
    if not data:
        print("No remote workspaces found.")
        return
    for ws in data:
        print(f"  [{ws.get('id', '?')}] {ws.get('name', 'unnamed')}  device={ws.get('device_name', ws.get('device_id', '?'))}  sync_ts={ws.get('sync_ts', 'N/A')}")


def cmd_resume_remote(args):
    svc = get_service()
    result = json.loads(svc.ResumeRemoteWorkspace(args.device_id, args.workspace_id))
    if "error" in result:
        print(f"Error: {result['error']}")
        return
    print(f"Resumed workspace '{result.get('name', '')}' from device {args.device_id[:8]}")
    if result.get("opened"):
        print(f"  Opened {len(result['opened'])} files:")
        for f in result["opened"]:
            print(f"    {f}")
    if result.get("unresolved"):
        print(f"  Unresolved {len(result['unresolved'])} files (not found locally):")
        for f in result["unresolved"]:
            print(f"    {f}")

def main():
    parser = argparse.ArgumentParser(prog="anion-workspace", description="Anion Workspace CLI")
    subparsers = parser.add_subparsers(dest="command")

    subparsers.add_parser("list", help="List all workspaces")
    subparsers.add_parser("detect", help="Run workspace detection")
    subparsers.add_parser("active", help="Show active workspace")
    subparsers.add_parser("unpin", help="Unpin the currently pinned workspace")

    p_resume = subparsers.add_parser("resume", help="Resume a workspace")
    p_resume.add_argument("id", type=str, help="Workspace ID")

    p_create = subparsers.add_parser("create", help="Create a workspace")
    p_create.add_argument("name", type=str, help="Workspace name")
    p_create.add_argument("--files", nargs="*", help="Seed files")

    p_rename = subparsers.add_parser("rename", help="Rename a workspace")
    p_rename.add_argument("id", type=str, help="Workspace ID")
    p_rename.add_argument("name", type=str, help="New name")

    p_get = subparsers.add_parser("get", help="Get workspace details")
    p_get.add_argument("id", type=str, help="Workspace ID")

    p_pin = subparsers.add_parser("pin", help="Pin a workspace as active")
    p_pin.add_argument("id", type=str, help="Workspace ID")

    p_preview = subparsers.add_parser("preview", help="Preview resume operation")
    p_preview.add_argument("id", type=str, help="Workspace ID")

    p_history = subparsers.add_parser("history", help="Show workspace activity history")
    p_history.add_argument("id", type=str, help="Workspace ID")
    p_history.add_argument("--limit", type=int, default=50, help="Number of events to show")

    p_merge = subparsers.add_parser("merge", help="Merge a source workspace into a target workspace")
    p_merge.add_argument("target_id", type=str, help="Target Workspace ID (keeps this one)")
    p_merge.add_argument("source_id", type=str, help="Source Workspace ID (gets archived)")

    p_remove = subparsers.add_parser("remove", help="Remove a file entity from a workspace")
    p_remove.add_argument("id", type=str, help="Workspace ID")
    p_remove.add_argument("file", type=str, help="File path to remove")

    subparsers.add_parser("remote", help="List remote workspaces from trusted devices")

    p_resume_remote = subparsers.add_parser("resume-remote", help="Resume a workspace from a remote device")
    p_resume_remote.add_argument("device_id", type=str, help="Device ID")
    p_resume_remote.add_argument("workspace_id", type=int, help="Remote workspace ID")

    args = parser.parse_args()

    commands = {
        "list": cmd_list,
        "detect": cmd_detect,
        "resume": cmd_resume,
        "create": cmd_create,
        "rename": cmd_rename,
        "get": cmd_get,
        "active": cmd_active,
        "pin": cmd_pin,
        "unpin": cmd_unpin,
        "preview": cmd_preview,
        "history": cmd_history,
        "merge": cmd_merge,
        "remove": cmd_remove,
        "remote": cmd_remote,
        "resume-remote": cmd_resume_remote,
    }

    if args.command in commands:
        try:
            commands[args.command](args)
        except Exception as e:
            print(f"Error: {e}", file=sys.stderr)
            print("Is anion-workspace D-Bus service running?", file=sys.stderr)
            sys.exit(1)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
