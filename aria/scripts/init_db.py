#!/usr/bin/env python3
"""Initialize the ARIA SQLite database and vault folders.

Usage:
    python scripts/init_db.py
"""
from __future__ import annotations

import sys
from pathlib import Path


def main() -> int:
    here = Path(__file__).resolve().parent
    project_root = here.parent
    if str(project_root) not in sys.path:
        sys.path.insert(0, str(project_root))

    from backend import config as config_mod  # noqa: E402
    from backend import memory as memory_mod  # noqa: E402

    settings = config_mod.get_settings()
    warnings = settings.validate()
    for w in warnings:
        print(f"[warn] {w}")

    db_path = memory_mod.init_db(settings)
    print(f"[ok] database initialised at {db_path}")
    print(f"[ok] vault root         : {settings.vault_abs()}")
    print(f"[ok] vault notes mirror : {settings.vault_abs() / 'notes'}")

    # Tiny sanity insert + read so the user sees memories work end-to-end.
    sample = memory_mod.add_memory(
        "ARIA initialised on this machine.",
        importance=3,
        source="init_db",
    )
    print(f"[ok] inserted memory id={sample.get('id')}")
    digest = memory_mod.top_memory_digest(limit=3)
    print(f"[ok] memory digest size : {len(digest)}")

    memory_mod.close_db()
    return 0


if __name__ == "__main__":
    sys.exit(main())
