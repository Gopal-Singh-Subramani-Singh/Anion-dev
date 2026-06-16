#!/usr/bin/env python3
"""
Anion Phase 8C: Enhanced Memory Facts CLI

Usage:
  anion-memory list [--type TYPE] [--limit N]
  anion-memory get <fact_id>
  anion-memory delete <fact_id>
  anion-memory derive
  anion-memory edit <fact_id> --value '...' [--confidence 0.8]
  anion-memory touch <fact_id>
  anion-memory decay [--max-age-days 30]
"""

import argparse
import json
import sys

from pydbus import SessionBus


def main():
    parser = argparse.ArgumentParser(description="Anion Memory Facts CLI (Phase 8C)")
    sub = parser.add_subparsers(dest="command")

    ls = sub.add_parser("list", help="List memory facts")
    ls.add_argument("--type", default="", help="Filter by fact_type")
    ls.add_argument("--limit", type=int, default=20)

    get = sub.add_parser("get", help="Get a specific fact")
    get.add_argument("fact_id", type=int)

    delete = sub.add_parser("delete", help="Delete a fact")
    delete.add_argument("fact_id", type=int)

    sub.add_parser("derive", help="Derive facts from history")

    # Phase 8C additions
    edit = sub.add_parser("edit", help="Edit a fact's value and/or confidence")
    edit.add_argument("fact_id", type=int)
    edit.add_argument("--value", type=str, default=None, help="New value_json string")
    edit.add_argument("--confidence", type=float, default=None, help="New confidence (0.0–1.0)")

    touch = sub.add_parser("touch", help="Touch a fact (increment usage)")
    touch.add_argument("fact_id", type=int)

    decay = sub.add_parser("decay", help="Apply decay to stale facts")
    decay.add_argument("--max-age-days", type=int, default=30, help="Max age in days before decay (default: 30)")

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
            usage = f.get("usage_count", 0) or 0
            last = f.get("last_used", "") or "never"
            decay_f = f.get("decay_factor", 0.95) or 0.95
            print(f"  [{f['id']}] {f['fact_type']:<30s}  key={f['key']:<30s}  conf={conf:.2f}  usage={usage}  decay={decay_f:.2f}  last={last}")
            val = f.get("value_json", "{}")
            if val and val != "{}":
                print(f"        value: {val[:120]}")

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

    elif args.command == "edit":
        if args.value is None and args.confidence is None:
            print("Error: provide --value and/or --confidence to edit.", file=sys.stderr)
            return

        # Get current fact first
        fact = json.loads(srv.GetFact(args.fact_id))
        if not fact:
            print("Fact not found.", file=sys.stderr)
            return

        new_value = args.value if args.value is not None else fact.get("value_json", "{}")
        new_conf = args.confidence if args.confidence is not None else float(fact.get("confidence", 0.5))

        ok = srv.UpdateFact(args.fact_id, new_value, new_conf)
        if ok:
            print(f"Fact {args.fact_id} updated.")
            print(f"  value_json: {new_value[:120]}")
            print(f"  confidence: {new_conf:.3f}")
        else:
            print("Failed to update fact.", file=sys.stderr)

    elif args.command == "touch":
        ok = srv.TouchFact(args.fact_id)
        if ok:
            print(f"Fact {args.fact_id} touched (usage count incremented).")
        else:
            print("Failed to touch fact (check fact_id).", file=sys.stderr)

    elif args.command == "decay":
        affected = srv.ApplyDecay(args.max_age_days)
        print(f"Decay applied: {affected} fact(s) had confidence reduced.")


if __name__ == "__main__":
    main()
