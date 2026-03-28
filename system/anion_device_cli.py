#!/usr/bin/env python3
"""
Anion Phase 7: Device Management CLI

Usage:
  anion-device list
  anion-device register <name> [--role desktop|laptop|server]
  anion-device trust <device_id>
  anion-device untrust <device_id>
  anion-device role <device_id> <role>
"""

import argparse
import json
import os
import sys

from pydbus import SessionBus


def main():
    parser = argparse.ArgumentParser(description="Anion Device Management CLI")
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("list", help="List all registered devices")

    reg = sub.add_parser("register", help="Register a new device")
    reg.add_argument("name", help="Device name")
    reg.add_argument("--role", default="desktop", choices=["desktop", "laptop", "server"])

    trust = sub.add_parser("trust", help="Trust a device")
    trust.add_argument("device_id", help="Device ID")

    untrust = sub.add_parser("untrust", help="Untrust a device")
    untrust.add_argument("device_id", help="Device ID")

    role = sub.add_parser("role", help="Set device role")
    role.add_argument("device_id", help="Device ID")
    role.add_argument("role_name", choices=["desktop", "laptop", "server"])

    args = parser.parse_args()
    if not args.command:
        parser.print_help()
        return

    bus = SessionBus()
    try:
        srv = bus.get("org.anion.v1.Devices")
    except Exception as e:
        print(f"Error: could not connect to org.anion.v1.Devices: {e}", file=sys.stderr)
        return

    if args.command == "list":
        devices = json.loads(srv.ListDevices())
        if not devices:
            print("No devices registered.")
            return
        for d in devices:
            trust_str = "✓ trusted" if d.get("trust_level", 0) >= 1 else "✗ untrusted"
            sync_str = "sync:on" if d.get("sync_enabled") else "sync:off"
            print(f"  {d['device_id'][:8]}  {d['device_name']:<20s}  {d['device_role']:<8s}  {trust_str}  {sync_str}  last_seen:{d.get('last_seen', 'N/A')}")

    elif args.command == "register":
        result = json.loads(srv.RegisterDevice(args.name, args.role))
        if "error" in result:
            print(f"Error: {result['error']}", file=sys.stderr)
        else:
            print(f"Registered device: {result['device_id']} ({result['device_name']}, {result['device_role']})")

    elif args.command == "trust":
        ok = srv.TrustDevice(args.device_id)
        print("Device trusted." if ok else "Failed to trust device.")

    elif args.command == "untrust":
        ok = srv.UntrustDevice(args.device_id)
        print("Device untrusted." if ok else "Failed to untrust device.")

    elif args.command == "role":
        ok = srv.SetDeviceRole(args.device_id, args.role_name)
        print(f"Role set to {args.role_name}." if ok else "Failed to set role.")


if __name__ == "__main__":
    main()
