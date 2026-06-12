"""tests/conftest.py — shared pytest setup for Anion tests.

- Adds system/ to sys.path so `from assistant.X import Y` works.
- Provides an `aria_isolated` fixture that points ANION_HOME at a tmp dir
  and resets the shared aria_db connection so tests can't pollute the
  real ~/.anion store.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from collections.abc import Iterator

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SYSTEM_DIR = os.path.join(ROOT, "system")
if SYSTEM_DIR not in sys.path:
    sys.path.insert(0, SYSTEM_DIR)


@pytest.fixture
def aria_isolated() -> Iterator[str]:
    """Run a test against an isolated ARIA home directory."""
    prev = os.environ.get("ANION_HOME")
    tmp = tempfile.mkdtemp(prefix="anion_aria_test_")
    os.environ["ANION_HOME"] = tmp
    try:
        from assistant import aria_db
        aria_db.reset_connection()
        yield tmp
    finally:
        try:
            from assistant import aria_db
            aria_db.reset_connection()
        except Exception:
            pass
        if prev is None:
            os.environ.pop("ANION_HOME", None)
        else:
            os.environ["ANION_HOME"] = prev
        shutil.rmtree(tmp, ignore_errors=True)
