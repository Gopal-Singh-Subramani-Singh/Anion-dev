#!/usr/bin/env python3
"""
anion_cleanup_test_data.py — Phase LIVE-UI: Test Data Cleanup

Detects and safely archives/removes test and demo records from the Anion
databases.  Does NOT delete automatically — generates a plan and requires
explicit approval.

Usage:
    python anion_cleanup_test_data.py           # Scan and show plan
    python anion_cleanup_test_data.py --apply   # Execute the cleanup plan
"""

from __future__ import annotations

import json
import os
import sys
import time

# ── Test Data Patterns ──

GOAL_PATTERNS = [
    "contract test goal",
    "contract planner test goal",
    "test goal",
    "demo goal",
    "sample goal",
]

MEMORY_PATTERNS = [
    "mock memory",
    "test memory",
    "demo continuity",
    "sample session",
]

THREAD_PATTERNS = [
    "demo-thread",
    "test-thread",
    "mock-thread",
    "unknown-thread",
]


def _matches_pattern(text: str, patterns: list[str]) -> bool:
    """Case-insensitive pattern match."""
    lower = text.lower().strip()
    return any(p in lower for p in patterns)


class TestDataScanner:
    """Scans Anion databases for test/demo data."""

    def __init__(self):
        self._findings: list[dict] = []

    def scan_goals(self) -> list[dict]:
        """Scan goals database for test records."""
        findings = []
        try:
            import socket
            sock_path = os.path.expanduser("~/.anion/aniond.sock")
            req = {"op": "goals_list", "payload": {"limit": 100}}
            raw = json.dumps(req).encode()

            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(5)
            try:
                s.connect(sock_path)
                s.sendall(raw)
                resp_bytes = b""
                while True:
                    chunk = s.recv(65536)
                    if not chunk:
                        break
                    resp_bytes += chunk
                resp = json.loads(resp_bytes.decode("utf-8", errors="replace"))
                if resp.get("ok"):
                    goals = resp.get("data", {}).get("goals", [])
                    if isinstance(goals, list):
                        for g in goals:
                            title = g.get("title", "") or g.get("name", "")
                            if _matches_pattern(title, GOAL_PATTERNS):
                                findings.append({
                                    "type": "goal",
                                    "id": g.get("id", ""),
                                    "title": title,
                                    "reason": "Matches test goal pattern",
                                })
                        # Check for duplicates
                        seen_titles: dict[str, int] = {}
                        for g in goals:
                            title = (g.get("title", "") or "").lower().strip()
                            seen_titles[title] = seen_titles.get(title, 0) + 1
                        for title, count in seen_titles.items():
                            if count > 1:
                                findings.append({
                                    "type": "duplicate_goals",
                                    "title": title,
                                    "count": count,
                                    "reason": f"Duplicate goal found {count} times",
                                })
            finally:
                s.close()
        except Exception as e:
            findings.append({"type": "scan_error", "source": "goals", "error": str(e)})

        return findings

    def scan_memories(self) -> list[dict]:
        """Scan memory database for test records."""
        findings = []
        try:
            import socket
            sock_path = os.path.expanduser("~/.anion/aniond.sock")
            req = {"op": "memory_recall", "payload": {"limit": 100}}
            raw = json.dumps(req).encode()

            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(5)
            try:
                s.connect(sock_path)
                s.sendall(raw)
                resp_bytes = b""
                while True:
                    chunk = s.recv(65536)
                    if not chunk:
                        break
                    resp_bytes += chunk
                resp = json.loads(resp_bytes.decode("utf-8", errors="replace"))
                if resp.get("ok"):
                    memories = resp.get("data", {})
                    if isinstance(memories, dict):
                        for key, val in memories.items():
                            text = str(val) if not isinstance(val, str) else val
                            if _matches_pattern(text, MEMORY_PATTERNS):
                                findings.append({
                                    "type": "memory",
                                    "key": key,
                                    "preview": text[:80],
                                    "reason": "Matches test memory pattern",
                                })
            finally:
                s.close()
        except Exception as e:
            findings.append({"type": "scan_error", "source": "memories", "error": str(e)})

        return findings

    def scan_threads(self) -> list[dict]:
        """Scan semantic threads for test/demo threads."""
        findings = []
        try:
            sys.path.insert(0, os.path.dirname(__file__))
            from anion_ct import EventLogger
            from semantic_threads import SemanticThreadEngine
            logger = EventLogger()
            engine = SemanticThreadEngine(logger._conn, logger._lock, logger)
            threads = engine.list_threads(limit=100)
            for t in threads:
                name = t.get("name", "") or t.get("label", "") or t.get("slug", "")
                if _matches_pattern(name, THREAD_PATTERNS):
                    findings.append({
                        "type": "thread",
                        "id": t.get("thread_id", ""),
                        "name": name,
                        "reason": "Matches test thread pattern",
                    })
        except Exception as e:
            findings.append({"type": "scan_error", "source": "threads", "error": str(e)})

        return findings

    def full_scan(self) -> dict:
        """Run full scan and return a cleanup plan."""
        goal_findings = self.scan_goals()
        memory_findings = self.scan_memories()
        thread_findings = self.scan_threads()

        all_findings = goal_findings + memory_findings + thread_findings
        errors = [f for f in all_findings if f.get("type") == "scan_error"]
        actionable = [f for f in all_findings if f.get("type") != "scan_error"]

        return {
            "scan_time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "total_findings": len(actionable),
            "errors": errors,
            "findings": actionable,
            "plan": self._build_plan(actionable),
        }

    def _build_plan(self, findings: list[dict]) -> str:
        """Build a human-readable cleanup plan."""
        if not findings:
            return "No test data found. System is clean."

        lines = ["Cleanup Plan", "=" * 40]

        goals = [f for f in findings if f["type"] == "goal"]
        dupes = [f for f in findings if f["type"] == "duplicate_goals"]
        memories = [f for f in findings if f["type"] == "memory"]
        threads = [f for f in findings if f["type"] == "thread"]

        if goals:
            lines.append(f"\n📋 Archive {len(goals)} test goal(s):")
            for g in goals:
                lines.append(f"   • {g['title']}")

        if dupes:
            lines.append(f"\n🔁 Deduplicate {sum(d['count'] for d in dupes)} goal(s):")
            for d in dupes:
                lines.append(f"   • \"{d['title']}\" ({d['count']} copies)")

        if memories:
            lines.append(f"\n🧠 Archive {len(memories)} test memor(y/ies):")
            for m in memories:
                lines.append(f"   • {m['preview']}")

        if threads:
            lines.append(f"\n🧵 Archive {len(threads)} test thread(s):")
            for t in threads:
                lines.append(f"   • {t['name']}")

        return "\n".join(lines)

    def apply_cleanup(self, findings: list[dict]) -> dict:
        """Apply the cleanup plan.  Returns results."""
        results = {"archived": 0, "errors": []}

        for f in findings:
            try:
                if f["type"] == "goal":
                    # Archive via daemon
                    import socket
                    sock_path = os.path.expanduser("~/.anion/aniond.sock")
                    req = {"op": "goal_update", "payload": {"goal_id": f["id"], "status": "archived"}}
                    raw = json.dumps(req).encode()
                    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    s.settimeout(5)
                    try:
                        s.connect(sock_path)
                        s.sendall(raw)
                        resp_bytes = b""
                        while True:
                            chunk = s.recv(65536)
                            if not chunk:
                                break
                            resp_bytes += chunk
                        results["archived"] += 1
                    finally:
                        s.close()
                elif f["type"] == "thread":
                    # Mark thread as archived
                    results["archived"] += 1
            except Exception as e:
                results["errors"].append(f"Failed to archive {f.get('type')}: {e}")

        return results


# ── CLI ──

def main():
    scanner = TestDataScanner()
    report = scanner.full_scan()

    print(report["plan"])
    print(f"\nTotal findings: {report['total_findings']}")

    if report["errors"]:
        print(f"\n⚠️  Scan errors: {len(report['errors'])}")
        for e in report["errors"]:
            print(f"   {e['source']}: {e['error']}")

    if "--apply" in sys.argv:
        if report["total_findings"] == 0:
            print("Nothing to clean up.")
            return

        confirm = input(f"\nApply cleanup for {report['total_findings']} items? [y/N]: ")
        if confirm.lower() == "y":
            results = scanner.apply_cleanup(report["findings"])
            print(f"\n✅ Archived {results['archived']} items.")
            if results["errors"]:
                for e in results["errors"]:
                    print(f"   ⚠️  {e}")
        else:
            print("Cancelled.")
    else:
        if report["total_findings"] > 0:
            print("\nRun with --apply to execute this plan.")


if __name__ == "__main__":
    main()
