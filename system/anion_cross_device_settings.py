#!/usr/bin/env python3
"""
anion_cross_device_settings.py — Phase Cx-F: privacy controls + audit + merge

This module owns the "what's allowed to leave this device" surface that
sits between the LAN transport (``anion_cross_device_pair``) and the
sync layer (``anion_sync``):

  * ``CrossDeviceSettings``  — persisted JSON at
    ``~/.anion/cross_device_settings.json``. Holds:
      - ``local_only``: bool — when True, discovery + sync are both blocked.
      - ``thread_sync_excluded``: list[str] — thread_ids to never sync.
  * ``CrossDeviceAudit``     — read-only aggregator that joins the
    ``cross_device_timeline`` table with ``EventLogger`` rows whose kind
    matches ``device.*`` / ``sync.*`` / ``cross_device.*`` so the UI gets
    a single timeline of "what crossed the boundary".
  * ``three_way_merge``      — pure function: given local + other + base
    (common ancestor) descriptors of a thread state, compute the merged
    descriptor with deterministic conflict markers for human review.

Everything here is best-effort: failure to read settings means
"local_only=False" (open by default — but discovery is *still* off until
the operator clicks Start). Failure to read EventLogger rows means audit
shows just the cross-device timeline.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time
from dataclasses import asdict, dataclass, field
from typing import Any

logger = logging.getLogger("anion-cross-device-settings")


DEFAULT_SETTINGS_PATH = os.path.expanduser(
    os.environ.get(
        "ANION_CROSS_DEVICE_SETTINGS",
        "~/.anion/cross_device_settings.json",
    )
)

# ─────────────────────────────────────────────────────────────────────────────
# Settings store
# ─────────────────────────────────────────────────────────────────────────────


@dataclass
class CrossDeviceSettingsData:
    local_only: bool = False
    thread_sync_excluded: list[str] = field(default_factory=list)
    updated_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class CrossDeviceSettings:
    """Tiny JSON-backed settings store.

    Thread-safe; the on-disk file is rewritten atomically (write-to-tmp +
    rename) so a crash mid-update can't leave a half-flushed JSON blob.
    """

    def __init__(
        self,
        *,
        path: str = DEFAULT_SETTINGS_PATH,
        clock=time.time,
    ):
        self.path = path
        self.clock = clock
        self._lock = threading.RLock()
        self._cache: CrossDeviceSettingsData = CrossDeviceSettingsData()
        self.load()

    # ── Persistence ─────────────────────────────────────────────────────────

    def load(self) -> CrossDeviceSettingsData:
        with self._lock:
            if not os.path.exists(self.path):
                self._cache = CrossDeviceSettingsData()
                return self._cache
            try:
                with open(self.path, encoding="utf-8") as f:
                    raw = json.load(f)
                if not isinstance(raw, dict):
                    raise ValueError("not a dict")
                self._cache = CrossDeviceSettingsData(
                    local_only=bool(raw.get("local_only", False)),
                    thread_sync_excluded=[
                        str(t) for t in raw.get("thread_sync_excluded", [])
                        if isinstance(t, (str, int))
                    ],
                    updated_at=float(raw.get("updated_at") or 0.0),
                )
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                logger.warning(
                    "CrossDeviceSettings: load failed (%s); using defaults", exc
                )
                self._cache = CrossDeviceSettingsData()
            return self._cache

    def _save(self) -> None:
        with self._lock:
            self._cache.updated_at = self.clock()
            try:
                d = os.path.dirname(self.path)
                if d:
                    os.makedirs(d, exist_ok=True)
                tmp = self.path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(self._cache.to_dict(), f, indent=2)
                os.replace(tmp, self.path)
            except OSError as exc:
                logger.warning("CrossDeviceSettings: save failed: %s", exc)

    # ── Public API ──────────────────────────────────────────────────────────

    @property
    def data(self) -> CrossDeviceSettingsData:
        with self._lock:
            return CrossDeviceSettingsData(
                local_only=self._cache.local_only,
                thread_sync_excluded=list(self._cache.thread_sync_excluded),
                updated_at=self._cache.updated_at,
            )

    @property
    def local_only(self) -> bool:
        with self._lock:
            return self._cache.local_only

    def set_local_only(self, value: bool) -> CrossDeviceSettingsData:
        with self._lock:
            self._cache.local_only = bool(value)
            self._save()
        return self.data

    def is_thread_excluded(self, thread_id: str) -> bool:
        if not thread_id:
            return False
        with self._lock:
            return thread_id in self._cache.thread_sync_excluded

    def exclude_thread(self, thread_id: str) -> CrossDeviceSettingsData:
        if not thread_id:
            return self.data
        with self._lock:
            if thread_id not in self._cache.thread_sync_excluded:
                self._cache.thread_sync_excluded.append(thread_id)
                self._save()
        return self.data

    def include_thread(self, thread_id: str) -> CrossDeviceSettingsData:
        with self._lock:
            if thread_id in self._cache.thread_sync_excluded:
                self._cache.thread_sync_excluded.remove(thread_id)
                self._save()
        return self.data

    def excluded_threads(self) -> list[str]:
        with self._lock:
            return list(self._cache.thread_sync_excluded)


# ─────────────────────────────────────────────────────────────────────────────
# Audit aggregator
# ─────────────────────────────────────────────────────────────────────────────


class CrossDeviceAudit:
    """Read-only join across cross_device_timeline + EventLogger.

    Used by the UI's "Audit" tab. Filters EventLogger rows by event-kind
    prefix (``device.``, ``sync.``, ``cross_device.``). The timeline DB
    is the source for discover + pair events; the EventLogger DB is the
    source for sync events and device-registry events.
    """

    SYNC_KIND_PREFIXES = ("device.", "sync.", "cross_device.")

    def __init__(
        self,
        *,
        timeline=None,
        event_logger_conn: sqlite3.Connection | None = None,
        clock=time.time,
    ):
        self.timeline = timeline
        self._conn = event_logger_conn
        self.clock = clock

    def list_events(self, *, limit: int = 100) -> list[dict[str, Any]]:
        """Return up to ``limit`` events newest-first across all sources."""
        merged: list[dict[str, Any]] = []
        # 1. Timeline events
        if self.timeline is not None:
            try:
                merged.extend(self.timeline.list_events(limit=limit))
            except Exception as exc:
                logger.debug("audit: timeline.list_events failed: %s", exc)
        # 2. EventLogger rows whose kind matches a sync prefix
        if self._conn is not None:
            try:
                placeholders = " OR ".join(
                    ["kind LIKE ?"] * len(self.SYNC_KIND_PREFIXES)
                )
                params = [f"{prefix}%" for prefix in self.SYNC_KIND_PREFIXES]
                cur = self._conn.cursor()
                rows = cur.execute(
                    f"SELECT id, ts, source, kind, payload "
                    f"FROM events WHERE {placeholders} "
                    f"ORDER BY id DESC LIMIT ?",
                    (*params, int(max(1, limit))),
                ).fetchall()
                for r in rows:
                    merged.append(_event_row_to_audit_dict(r, self.clock()))
            except sqlite3.Error as exc:
                logger.debug("audit: events query failed: %s", exc)
        # Newest first by ``ts``; fall back to id if ts is identical.
        merged.sort(
            key=lambda d: (
                d.get("ts") or 0.0,
                d.get("id") or 0,
            ),
            reverse=True,
        )
        return merged[:limit]


def _event_row_to_audit_dict(row, now: float) -> dict[str, Any]:
    """Coerce an EventLogger row into the shape used by the timeline UI."""
    try:
        if isinstance(row, sqlite3.Row):
            r = dict(row)
        else:
            r = {
                "id": row[0],
                "ts": row[1],
                "source": row[2],
                "kind": row[3],
                "payload": row[4],
            }
    except Exception:
        return {
            "id": 0, "ts": now, "kind": "audit.unknown",
            "peer_id": None, "peer_name": None, "payload": {},
            "age_seconds": 0, "relative": "0s", "source": "events",
        }
    raw_payload = r.get("payload") or "{}"
    if isinstance(raw_payload, (bytes, bytearray)):
        try:
            raw_payload = raw_payload.decode("utf-8", errors="replace")
        except Exception:
            raw_payload = "{}"
    try:
        payload = json.loads(raw_payload) if isinstance(raw_payload, str) else dict(raw_payload)
        if not isinstance(payload, dict):
            payload = {"value": payload}
    except (json.JSONDecodeError, TypeError):
        payload = {}
    # Best-effort ts conversion (EventLogger rows might use ISO strings)
    ts_val = r.get("ts")
    ts_seconds = _coerce_ts(ts_val, now)
    return {
        "id": int(r.get("id") or 0),
        "ts": ts_seconds,
        "kind": str(r.get("kind") or "audit.unknown"),
        "peer_id": _str_or_none(payload.get("device_id") or payload.get("peer_id")),
        "peer_name": _str_or_none(
            payload.get("device_name") or payload.get("peer_name")
        ),
        "payload": payload,
        "age_seconds": max(0, int(now - ts_seconds)),
        "relative": _format_relative(now - ts_seconds),
        "source": str(r.get("source") or "events"),
    }


def _coerce_ts(value, fallback: float) -> float:
    if value is None:
        return fallback
    try:
        # numeric — already seconds since epoch
        return float(value)
    except (TypeError, ValueError):
        pass
    if isinstance(value, str):
        # ISO 8601: "2026-05-29T10:09:23Z"
        for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S.%fZ"):
            try:
                import datetime as _dt
                return _dt.datetime.strptime(value, fmt).replace(
                    tzinfo=_dt.timezone.utc
                ).timestamp()
            except ValueError:
                continue
    return fallback


def _str_or_none(v) -> str | None:
    if v is None:
        return None
    s = str(v)
    return s if s else None


def _format_relative(seconds: float) -> str:
    s = int(max(0, seconds))
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m"
    if s < 86_400:
        return f"{s // 3600}h"
    return f"{s // 86_400}d"


# ─────────────────────────────────────────────────────────────────────────────
# 3-way merge for thread state
# ─────────────────────────────────────────────────────────────────────────────


@dataclass
class ThreadStateDescriptor:
    """Minimum set of fields we know how to merge across devices.

    ``files``     — set of canonical paths the thread touched.
    ``actions``   — append-only list of ``(id, ts)`` tuples ordered by ``ts``.
    ``last_seen`` — wall-clock seconds; used as a tiebreaker for LWW fields.
    """

    files: set[str] = field(default_factory=set)
    actions: list[tuple[str, float]] = field(default_factory=list)
    last_seen: float = 0.0
    workspace: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "files": sorted(self.files),
            "actions": [list(a) for a in self.actions],
            "last_seen": self.last_seen,
            "workspace": self.workspace,
        }


def _coerce_descriptor(raw: Any) -> ThreadStateDescriptor:
    if isinstance(raw, ThreadStateDescriptor):
        return raw
    if not isinstance(raw, dict):
        return ThreadStateDescriptor()
    files = set()
    for f in raw.get("files") or []:
        if isinstance(f, str) and f:
            files.add(f)
    actions: list[tuple[str, float]] = []
    for a in raw.get("actions") or []:
        if isinstance(a, (list, tuple)) and len(a) >= 2:
            try:
                actions.append((str(a[0]), float(a[1])))
            except (TypeError, ValueError):
                continue
        elif isinstance(a, dict):
            try:
                actions.append((
                    str(a.get("id") or a.get("action_id") or ""),
                    float(a.get("ts") or a.get("timestamp") or 0.0),
                ))
            except (TypeError, ValueError):
                continue
    last_seen = 0.0
    try:
        last_seen = float(raw.get("last_seen") or 0.0)
    except (TypeError, ValueError):
        pass
    workspace = str(raw.get("workspace") or "")
    return ThreadStateDescriptor(
        files=files,
        actions=actions,
        last_seen=last_seen,
        workspace=workspace,
    )


@dataclass
class MergeResult:
    descriptor: ThreadStateDescriptor
    conflicts: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "descriptor": self.descriptor.to_dict(),
            "conflicts": list(self.conflicts),
        }


def three_way_merge(
    local: Any,
    other: Any,
    base: Any | None = None,
) -> MergeResult:
    """Pure 3-way merge for thread state.

    Strategy
    --------
    files     — set union, minus files removed in *both* sides relative to base.
                Intentionally conservative: a file only disappears from the
                merged set if both devices forgot it.
    actions   — concatenation of unique ``(id, ts)`` pairs ordered by ``ts``.
                Duplicates collapse on ``id``.
    last_seen — max of the two sides.
    workspace — local wins unless local is empty, then other; if both differ
                non-empty, conflict marker emitted but local kept (LWW).
    """
    L = _coerce_descriptor(local)
    O = _coerce_descriptor(other)
    B = _coerce_descriptor(base) if base is not None else ThreadStateDescriptor()
    conflicts: list[dict[str, Any]] = []

    # Files: union minus shared deletions.
    deleted_in_both = (B.files - L.files) & (B.files - O.files)
    merged_files = (L.files | O.files) - deleted_in_both

    # Actions: dedup by id, sort by ts asc.
    seen: set[str] = set()
    merged_actions: list[tuple[str, float]] = []
    for action_id, ts in sorted(
        list(L.actions) + list(O.actions),
        key=lambda x: x[1],
    ):
        if action_id and action_id not in seen:
            seen.add(action_id)
            merged_actions.append((action_id, ts))

    # Workspace: LWW with conflict marker.
    workspace = L.workspace or O.workspace
    if L.workspace and O.workspace and L.workspace != O.workspace:
        conflicts.append({
            "field": "workspace",
            "local": L.workspace,
            "other": O.workspace,
            "resolution": "local_kept",
        })
        workspace = L.workspace

    # last_seen: max
    last_seen = max(L.last_seen, O.last_seen)

    # Surface file-level conflict info too — files unique to each side.
    only_local = sorted(L.files - O.files - B.files)
    only_other = sorted(O.files - L.files - B.files)
    if only_local or only_other:
        conflicts.append({
            "field": "files",
            "only_local": only_local,
            "only_other": only_other,
            "resolution": "union",
        })

    return MergeResult(
        descriptor=ThreadStateDescriptor(
            files=merged_files,
            actions=merged_actions,
            last_seen=last_seen,
            workspace=workspace,
        ),
        conflicts=conflicts,
    )


def merge_choice(
    local: Any,
    other: Any,
    *,
    pick: str = "merge",
    base: Any | None = None,
) -> MergeResult:
    """Implements the conflict-modal's three buttons.

    ``pick`` is one of:
        * ``"local"``  — keep local descriptor verbatim.
        * ``"other"``  — adopt other descriptor verbatim.
        * ``"merge"``  — apply ``three_way_merge``.
    """
    if pick == "local":
        return MergeResult(descriptor=_coerce_descriptor(local))
    if pick == "other":
        return MergeResult(descriptor=_coerce_descriptor(other))
    return three_way_merge(local, other, base)
