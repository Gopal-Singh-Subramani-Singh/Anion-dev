#!/usr/bin/env python3
"""
Anion Phase 6: System CLI

Usage:
    anion-system status         Show coordinator state, QoS status, snapshot count
    anion-system suggestions    List recent suggestions
"""

import argparse
import json
import sys

from pydbus import SessionBus


def get_coordinator():
    bus = SessionBus()
    return bus.get("org.anion.v1.Coordinator")


def get_qos():
    bus = SessionBus()
    return bus.get("org.anion.v1.QoS")


def get_snapshots():
    bus = SessionBus()
    return bus.get("org.anion.v1.Snapshots")


def cmd_status(args):
    print("═" * 50)
    print("  Anion System Status")
    print("═" * 50)

    # Coordinator state
    print("\n── Coordinator ──")
    try:
        coord = get_coordinator()
        state = json.loads(coord.GetSystemState())
        if state:
            print(f"  Last update:    {state.get('ts', 'N/A')}")
            meta_raw = state.get('metadata', '{}')
            meta = json.loads(meta_raw) if isinstance(meta_raw, str) else (meta_raw or {})
            ws_name = state.get('active_workspace_name', '') or meta.get('workspace_name', '')
            ws_id = state.get('active_workspace_id', 'None')
            print(f"  Workspace:      [{ws_id}] {ws_name}")
            print(f"  Active app:     {state.get('active_app', 'N/A')}")
            print(f"  CPU load:       {state.get('cpu_load', 0):.1f}%")
            print(f"  Memory usage:   {state.get('memory_usage', 0):.1f}%")
            print(f"  Activity level: {state.get('recent_activity_level', 0)} events/5min")
        else:
            print("  No state data yet. Coordinator may not have ticked yet.")
    except Exception as e:
        print(f"  ✗ Coordinator unavailable: {e}")

    # QoS status
    print("\n── QoS ──")
    try:
        qos = get_qos()
        status = json.loads(qos.GetStatus())
        enabled = "Enabled" if status.get("enabled") else "Disabled"
        cgroup = "Available" if status.get("cgroup_available") else "Unavailable (monitor-only)"
        print(f"  Status:       {enabled}")
        print(f"  cgroups v2:   {cgroup}")
        cfg = status.get("config", {})
        print(f"  Max boost:    {cfg.get('max_boost', 'N/A')}")
        print(f"  Max throttle: {cfg.get('max_throttle', 'N/A')}")
        adjustments = status.get("active_adjustments", [])
        if adjustments:
            print(f"  Active adjustments ({len(adjustments)}):")
            for adj in adjustments:
                print(f"    PID {adj.get('pid')}: weight={adj.get('weight')} ({adj.get('action', '')})")
        else:
            print("  Active adjustments: None")
        stats = status.get("system_stats", {})
        if stats:
            print(f"  System CPU:   {stats.get('cpu_percent', 0):.1f}%")
            print(f"  System RAM:   {stats.get('memory_used_mb', 0)}MB / {stats.get('memory_total_mb', 0)}MB ({stats.get('memory_percent', 0):.1f}%)")
    except Exception as e:
        print(f"  ✗ QoS unavailable: {e}")

    # Snapshot count
    print("\n── Snapshots ──")
    try:
        snaps = get_snapshots()
        snap_list = json.loads(snaps.ListSnapshots(""))
        print(f"  Total snapshots: {len(snap_list)}")
        if snap_list:
            latest = snap_list[0]
            print(f"  Latest: [{latest.get('id')}] {latest.get('path')} ({latest.get('created_at', 'N/A')})")
    except Exception as e:
        print(f"  ✗ Snapshots unavailable: {e}")

    print()


def cmd_suggestions(args):
    try:
        coord = get_coordinator()
        suggestions = json.loads(coord.GetSuggestions(getattr(args, "limit", 10)))
        if not suggestions:
            print("No recent suggestions.")
            return
        print(f"Recent Suggestions ({len(suggestions)}):")
        for s in suggestions:
            ts = s.get("ts", "")
            stype = s.get("type", "unknown")
            msg = s.get("message", "")
            print(f"  [{ts}] ({stype}) {msg}")
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        print("Is anion-coordinator D-Bus service running?", file=sys.stderr)
        sys.exit(1)


def main():
    parser = argparse.ArgumentParser(prog="anion-system", description="Anion System CLI")
    subparsers = parser.add_subparsers(dest="command")

    subparsers.add_parser("status", help="Show system status")

    p_suggestions = subparsers.add_parser("suggestions", help="List recent suggestions")
    p_suggestions.add_argument("--limit", type=int, default=10, help="Max suggestions to show")

    args = parser.parse_args()

    commands = {
        "status": cmd_status,
        "suggestions": cmd_suggestions,
    }

    if args.command in commands:
        try:
            commands[args.command](args)
        except Exception as e:
            print(f"Error: {e}", file=sys.stderr)
            sys.exit(1)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
