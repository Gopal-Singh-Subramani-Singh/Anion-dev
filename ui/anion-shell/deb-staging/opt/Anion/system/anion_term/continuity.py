"""anion_term.continuity — pull session summaries into the terminal's system prompt.

When a user types "continue my work" or asks an open-ended question
like "where was I?", the LLM has zero memory of previous sessions
unless we feed it the running summary log that ``anion_ct.py``
already maintains.

This module is the read-only side of that pipeline:

  build_continuity_prefix(*, db_path=None, limit=2) -> ContinuityPrefix

Returns a ContinuityPrefix struct with:
  * a small block of markdown the caller can prepend to the system
    prompt (or insert as the first user-message),
  * the raw summary rows it pulled (for the UI to display),
  * a count of rows skipped because they were marked corrupt /
    blocked (the leakage guard sentinels installed in Week 1).

This is **pure data plumbing**. No LLM call, no rule engine, no
external state. The only AI involved is the upstream summarizer
that originally produced the rows — and our guard ensures we
never resurface its blocked outputs.

Why this is its own module instead of inlined into the terminal:

  * The same continuity prefix is useful for the chat path AND for
    any future tool-calling flow ("read my last session summary
    and tell me what I was doing").
  * Tests need to point at a temporary DB; isolating the read here
    keeps the contract simple.
  * Future work (Week 3+) might add an embedding-based "most relevant
    past summaries given current intent" pass on top of the recency
    fetch — keeping the function pure makes that swap painless.

Sentinel handling:
  Rows whose summary equals '[CORRUPT_REMOVED]' (set by
  anion_db_sanity.HIDE_CORRUPT_SUMMARY_*) or that begin with
  '[blocked' (set by the Week-1 _el_store_summary guard) are
  silently skipped — they do not count towards ``limit`` and do not
  appear in the prefix. The skip count is reported so the operator
  can audit it.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import time
from dataclasses import dataclass, field

logger = logging.getLogger("anion.term.continuity")


# ── Default DB location ───────────────────────────────────────────────


DEFAULT_DB_PATH = os.path.expanduser("~/.anion/context/events.db")


# Substrings that mark a row as already-blocked by upstream guards.
# Kept here (not imported from anion_ct) so the continuity reader
# stays loose-coupled and importable without anion_ct on the path.
_BLOCKED_PREFIXES = ("[blocked",)
_CORRUPT_MARKERS = ("[corrupt_removed]", "[CORRUPT_REMOVED]")


# ── Public dataclasses ────────────────────────────────────────────────


@dataclass(frozen=True)
class ContinuitySummary:
    """One row from the summaries table, post-filter."""

    row_id: int
    ts_range_start: str
    ts_range_end: str
    event_count: int
    summary: str
    created_at: str


@dataclass(frozen=True)
class ContinuityPrefix:
    """The bundle returned to the caller.

    Fields:
      prefix_text: A markdown block ready to be prepended to the
        system prompt. Empty string when there are no usable
        summaries — the caller should NOT inject empty bullet
        scaffolding into the prompt.
      summaries: The raw rows we pulled, newest first.
      rows_returned: ``len(summaries)`` for convenience.
      rows_skipped_blocked: How many candidate rows we threw out
        because they were sentinel-blocked. Useful for the doctor.
      db_used: Path of the DB we read from.
      elapsed_ms: Time spent building this prefix.
    """

    prefix_text: str
    summaries: list[ContinuitySummary] = field(default_factory=list)
    rows_returned: int = 0
    rows_skipped_blocked: int = 0
    db_used: str = ""
    elapsed_ms: int = 0


# ── Internal: row predicates ──────────────────────────────────────────


def _is_blocked_or_corrupt(text: str) -> bool:
    """Return True if `text` is a sentinel left by upstream guards.

    Cheap, deterministic. Mirrors the sentinel shapes installed in
    Week 1 (`_summary_has_prompt_leakage` blocks → '[blocked: ...]'
    and `anion_db_sanity` HIDE_CORRUPT_SUMMARY → '[CORRUPT_REMOVED]').
    """
    if not text:
        return True
    s = text.strip().lower()
    if not s:
        return True
    if any(s.startswith(p) for p in _BLOCKED_PREFIXES):
        return True
    if s in (m.lower() for m in _CORRUPT_MARKERS):
        return True
    # Defensive: if someone manually inserts '[CORRUPT_REMOVED]' or
    # similar mid-text, treat the whole row as untrusted.
    if "[corrupt_removed]" in s or "[blocked" in s:
        return True
    return False


# ── Internal: DB read ─────────────────────────────────────────────────


def _read_summaries(db_path: str, fetch_limit: int) -> tuple[list[ContinuitySummary], int]:
    """Load up to fetch_limit rows from the summaries table.

    Returns (clean_rows, skipped_blocked_count). We over-fetch because
    we may need to skip blocked rows; ``fetch_limit`` is the SQL
    limit, the caller asks separately for how many usable rows it
    needs.

    Read-only: opens the DB with `mode=ro` URI so we cannot accidentally
    mutate the user's events.db. Returns (empty, 0) on any error.
    """
    if not db_path or not os.path.exists(db_path):
        return [], 0

    clean: list[ContinuitySummary] = []
    skipped = 0
    try:
        # Read-only URI keeps this safe even if the events.db is
        # actively being written by aniond. SQLite handles concurrent
        # readers via WAL.
        uri = f"file:{db_path}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=2.0)
        try:
            cur = conn.cursor()
            cur.execute(
                "SELECT id, ts_range_start, ts_range_end, event_count, "
                "       summary, created_at "
                "  FROM summaries "
                "ORDER BY id DESC "
                "LIMIT ?",
                (max(1, int(fetch_limit)),),
            )
            for row in cur.fetchall():
                row_id, ts_start, ts_end, ev_count, summary, created_at = row
                if _is_blocked_or_corrupt(summary or ""):
                    skipped += 1
                    continue
                clean.append(ContinuitySummary(
                    row_id=int(row_id),
                    ts_range_start=str(ts_start or ""),
                    ts_range_end=str(ts_end or ""),
                    event_count=int(ev_count or 0),
                    summary=str(summary or "").strip(),
                    created_at=str(created_at or ""),
                ))
        finally:
            conn.close()
    except sqlite3.Error as exc:
        logger.debug("continuity: sqlite error reading %s: %s", db_path, exc)
        return [], 0
    except Exception as exc:  # pragma: no cover — defensive
        logger.debug("continuity: unexpected error reading %s: %s", db_path, exc)
        return [], 0

    return clean, skipped


# ── Prefix formatting ─────────────────────────────────────────────────


def _format_prefix(summaries: list[ContinuitySummary]) -> str:
    """Render the markdown block injected into the system prompt.

    Format (deliberately compact — the LLM doesn't need the world):

        ## Recent session context
        Most recent session summary (created 2026-05-29T01:14):
        • Edited X.py and Y.py
        • Ran pytest, 12/12 passed
        • Started a deploy to staging
        Older summary (created 2026-05-28T22:50):
        • …

    Returns "" when summaries is empty so the caller knows to skip
    injection entirely.
    """
    if not summaries:
        return ""

    lines: list[str] = ["## Recent session context"]
    for i, s in enumerate(summaries):
        label = "Most recent session summary" if i == 0 else "Older summary"
        ts = s.ts_range_end or s.created_at or "(unknown time)"
        lines.append(f"{label} (created {ts}):")
        # The summary is already bullet-formatted by the upstream
        # summarizer; just indent each line so the model sees it as
        # a coherent block. Strip trailing whitespace.
        for body_line in s.summary.splitlines():
            body_line = body_line.rstrip()
            if body_line:
                lines.append(body_line)
        lines.append("")  # blank line between summaries
    # Close with a hint so the model uses the context appropriately.
    lines.append(
        "Use this context only to inform follow-up answers; do not "
        "repeat it back unless the user asks."
    )
    return "\n".join(lines).rstrip() + "\n"


# ── Public API ────────────────────────────────────────────────────────


def build_continuity_prefix(
    *,
    db_path: str | None = None,
    limit: int = 2,
    over_fetch: int = 6,
) -> ContinuityPrefix:
    """Build the continuity prefix bundle.

    Args:
      db_path: Where to read summaries from. Defaults to
        ``~/.anion/context/events.db``. Tests should pass a tmp DB.
      limit: How many CLEAN summaries to surface. Most callers want
        1-2 — more crowds the system prompt without much benefit.
      over_fetch: How many rows to ask SQLite for, so we can survive
        sentinel-blocked rows being interleaved. ``over_fetch`` >=
        ``limit`` always.

    Returns:
      ContinuityPrefix with ``prefix_text`` empty when there's
      nothing usable.

    Never raises. DB errors return an empty prefix so the terminal
    keeps working even if events.db is locked / missing / corrupt.
    """
    started = time.monotonic()
    path = db_path or DEFAULT_DB_PATH
    fetch_n = max(int(over_fetch), int(limit))

    clean, skipped = _read_summaries(path, fetch_n)

    if not clean:
        return ContinuityPrefix(
            prefix_text="",
            summaries=[],
            rows_returned=0,
            rows_skipped_blocked=skipped,
            db_used=path,
            elapsed_ms=int((time.monotonic() - started) * 1000),
        )

    # Sort by ts_range_end descending so the formatter's "Most recent"
    # label matches actual chronology even if id ordering ever diverges
    # (e.g. backfilled summaries, manual repairs). Falls back to
    # created_at, then id, when ts_range_end is missing.
    clean.sort(
        key=lambda s: (s.ts_range_end or s.created_at or "", s.row_id),
        reverse=True,
    )

    chosen = clean[: max(1, int(limit))]
    prefix = _format_prefix(chosen)

    return ContinuityPrefix(
        prefix_text=prefix,
        summaries=chosen,
        rows_returned=len(chosen),
        rows_skipped_blocked=skipped,
        db_used=path,
        elapsed_ms=int((time.monotonic() - started) * 1000),
    )


def inject_into_messages(
    messages: list[dict],
    *,
    db_path: str | None = None,
    limit: int = 2,
) -> tuple[list[dict], ContinuityPrefix]:
    """Convenience: prepend the continuity prefix to the system message.

    If the messages list has a leading {"role": "system"} entry, the
    prefix is appended to its content (after a blank line). Otherwise
    a new system message is inserted at index 0.

    The original messages list is NOT mutated; a new list is returned.

    Returns ``(new_messages, ContinuityPrefix)`` so the caller can also
    show the bundle in a UI panel.

    No-op when the prefix would be empty (no usable summaries).
    """
    bundle = build_continuity_prefix(db_path=db_path, limit=limit)
    if not bundle.prefix_text:
        return list(messages), bundle

    out: list[dict] = list(messages)
    if out and isinstance(out[0], dict) and out[0].get("role") == "system":
        existing = (out[0].get("content") or "").rstrip()
        joined = f"{existing}\n\n{bundle.prefix_text}".lstrip() if existing else bundle.prefix_text
        out[0] = {**out[0], "content": joined}
    else:
        out.insert(0, {"role": "system", "content": bundle.prefix_text})
    return out, bundle


__all__ = [
    "ContinuitySummary",
    "ContinuityPrefix",
    "build_continuity_prefix",
    "inject_into_messages",
    "DEFAULT_DB_PATH",
]
