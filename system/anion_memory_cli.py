#!/usr/bin/env python3
"""
Anion Phase 7: Memory Facts CLI

Usage:
  anion-memory list [--type TYPE] [--limit N]
  anion-memory get <fact_id>
  anion-memory delete <fact_id>
  anion-memory derive
"""

import argparse
import json
import sys

from pydbus import SessionBus


def main():
    parser = argparse.ArgumentParser(description="Anion Memory Facts CLI")
    sub = parser.add_subparsers(dest="command")

    ls = sub.add_parser("list", help="List memory facts")
    ls.add_argument("--type", default="", help="Filter by fact_type")
    ls.add_argument("--limit", type=int, default=20)

    get = sub.add_parser("get", help="Get a specific fact")
    get.add_argument("fact_id", type=int)

    delete = sub.add_parser("delete", help="Delete a fact")
    delete.add_argument("fact_id", type=int)

    sub.add_parser("derive", help="Derive facts from history")

    args = parser.parse_args()
    if not args.command:
        parser.print_help()
        return

    bus = SessionBus()
    try:
        srv = bus.get("org.anion.v1.Memory")
    except Exception as e:
        print(f"Error: could not connect to org.anion.v1.Memory: {e}", file=sys.stderr)
        return

    if args.command == "list":
        facts = json.loads(srv.ListFacts(args.type, args.limit))
        if not facts:
            print("No memory facts found.")
            return
        for f in facts:
            conf = f.get("confidence", 0)
            print(f"  [{f['id']}] {f['fact_type']:<30s}  key={f['key']:<30s}  conf={conf:.2f}  updated={f.get('updated_at', 'N/A')}")
            val = f.get("value_json", "{}")
            if val and val != "{}":
                print(f"        value: {val[:100]}")

    elif args.command == "get":
        fact = json.loads(srv.GetFact(args.fact_id))
        if not fact:
            print("Fact not found.")
        else:
            print(json.dumps(fact, indent=2))

    elif args.command == "delete":
        ok = srv.DeleteFact(args.fact_id)
        print("Fact deleted." if ok else "Failed to delete fact.")

    elif args.command == "derive":
        derived = json.loads(srv.DeriveFacts())
        print(f"Derived {len(derived)} facts:")
        for f in derived:
            print(f"  [{f.get('id')}] {f.get('fact_type', '')}: {f.get('key', '')}")


if __name__ == "__main__":
    main()
