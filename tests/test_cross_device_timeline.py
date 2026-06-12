"""tests/test_cross_device_timeline.py — SQLite event log behaviour."""

from __future__ import annotations

import os

import pytest
from anion_cross_device_timeline import (
    DEFAULT_MAX_ROWS,
    KNOWN_KINDS,
    CrossDeviceTimeline,
    _format_relative,
)


@pytest.fixture
def tl(tmp_path):
    db = tmp_path / "tl.db"
    instance = CrossDeviceTimeline(db_path=str(db))
    yield instance
    instance.close()


# ── Helpers ─────────────────────────────────────────────────────────────────


def test_format_relative_renders_seconds_minutes_hours_days():
    assert _format_relative(0) == "0s"
    assert _format_relative(45) == "45s"
    assert _format_relative(60) == "1m"
    assert _format_relative(3599) == "59m"
    assert _format_relative(3600) == "1h"
    assert _format_relative(86_400) == "1d"
    assert _format_relative(-5) == "0s"  # never negative


# ── Init ────────────────────────────────────────────────────────────────────


def test_init_creates_db_and_indexes(tmp_path):
    db_path = tmp_path / "events.db"
    tl = CrossDeviceTimeline(db_path=str(db_path))
    assert tl.healthy is True
    assert os.path.exists(db_path)
    # Indexes present
    cur = tl._conn.cursor()
    rows = cur.execute(
        "SELECT name FROM sqlite_master WHERE type='index' AND name LIKE 'idx_cdt_%'"
    ).fetchall()
    names = sorted(r["name"] for r in rows)
    assert names == ["idx_cdt_kind", "idx_cdt_peer", "idx_cdt_ts"]
    tl.close()


def test_in_memory_db_is_supported():
    tl = CrossDeviceTimeline(db_path=":memory:")
    assert tl.healthy is True
    assert tl.record("peer.discovered", {"device_id": "d1"}) is True
    assert tl.count() == 1
    tl.close()


def test_init_failure_path_sets_init_error(tmp_path, monkeypatch):
    # Force a write-permission failure by pointing at a non-creatable nested
    # dir that already exists as a file.
    blocking_file = tmp_path / "blocker"
    blocking_file.write_text("not a dir")
    db_path = tmp_path / "blocker" / "events.db"
    tl = CrossDeviceTimeline(db_path=str(db_path))
    assert tl.healthy is False
    assert tl.init_error is not None


# ── Writes ──────────────────────────────────────────────────────────────────


def test_record_persists_payload_and_denormalises_peer_fields(tl):
    assert tl.record(
        "peer.discovered",
        {"device_id": "abc", "device_name": "Bob", "address": "10.0.0.5"},
    )
    rows = tl.list_events(limit=10)
    assert len(rows) == 1
    r = rows[0]
    assert r["kind"] == "peer.discovered"
    assert r["peer_id"] == "abc"
    assert r["peer_name"] == "Bob"
    assert r["payload"]["address"] == "10.0.0.5"
    assert r["age_seconds"] >= 0
    assert isinstance(r["relative"], str)


def test_record_with_empty_kind_returns_false(tl):
    assert tl.record("", {"x": 1}) is False
    assert tl.record(None, {"x": 1}) is False  # type: ignore[arg-type]
    assert tl.count() == 0


def test_record_handles_non_jsonable_payload(tl):
    class Weird:
        def __repr__(self):
            return "weird"

    # Should not raise; payload stringified via _json_default fallback.
    assert tl.record("peer.discovered", {"device_id": "x", "obj": Weird()}) is True


def test_make_recorder_returns_callable_with_pair_engine_signature(tl):
    rec = tl.make_recorder()
    rec("peer.discovered", {"device_id": "a", "device_name": "A"})
    rec("pair.trusted", {"device_id": "a"})
    assert tl.count() == 2


# ── Reads ───────────────────────────────────────────────────────────────────


def test_list_events_ordered_newest_first(tl):
    for i in range(5):
        tl.record("peer.discovered", {"device_id": f"d{i}"})
    rows = tl.list_events(limit=10)
    assert [r["peer_id"] for r in rows] == ["d4", "d3", "d2", "d1", "d0"]


def test_list_events_filters_by_peer_id(tl):
    tl.record("peer.discovered", {"device_id": "a"})
    tl.record("peer.discovered", {"device_id": "b"})
    tl.record("pair.trusted", {"device_id": "a"})
    rows = tl.list_events(peer_id="a")
    assert len(rows) == 2
    assert all(r["peer_id"] == "a" for r in rows)


def test_list_events_filters_by_multiple_kinds(tl):
    tl.record("peer.discovered", {"device_id": "a"})
    tl.record("pair.trusted", {"device_id": "a"})
    tl.record("pair.rejected", {"device_id": "b"})
    rows = tl.list_events(kinds={"pair.trusted", "pair.rejected"})
    assert sorted(r["kind"] for r in rows) == ["pair.rejected", "pair.trusted"]


def test_list_events_respects_since(tl):
    # Force three events at known times via clock injection
    times = [1.0, 2.0, 3.0]
    cur = iter(times)
    tl.clock = lambda: next(cur)
    tl.record("peer.discovered", {"device_id": "a"})
    tl.record("peer.discovered", {"device_id": "b"})
    tl.record("peer.discovered", {"device_id": "c"})
    # Reset clock so age renders correctly
    tl.clock = lambda: 100.0
    rows = tl.list_events(since=2.5)
    assert [r["peer_id"] for r in rows] == ["c"]


def test_list_events_limit_is_clamped(tl):
    for i in range(10):
        tl.record("peer.discovered", {"device_id": f"d{i}"})
    rows = tl.list_events(limit=0)  # clamped to 1
    assert len(rows) == 1


def test_latest_for_peer_returns_most_recent_only(tl):
    tl.record("peer.discovered", {"device_id": "a", "device_name": "Anna"})
    tl.record("pair.initiated", {"device_id": "a"})
    tl.record("pair.trusted", {"device_id": "a"})
    latest = tl.latest_for_peer("a")
    assert latest is not None
    assert latest["kind"] == "pair.trusted"
    assert tl.latest_for_peer("missing") is None


# ── Stats / housekeeping ────────────────────────────────────────────────────


def test_stats_reports_healthy_count_by_kind_and_distinct_peers(tl):
    tl.record("peer.discovered", {"device_id": "a"})
    tl.record("peer.discovered", {"device_id": "b"})
    tl.record("pair.trusted", {"device_id": "a"})
    s = tl.stats()
    assert s["healthy"] is True
    assert s["count"] == 3
    assert s["by_kind"] == {"peer.discovered": 2, "pair.trusted": 1}
    assert s["peers"] == 2


def test_clear_removes_all_rows(tl):
    tl.record("peer.discovered", {"device_id": "a"})
    tl.record("peer.discovered", {"device_id": "b"})
    deleted = tl.clear()
    assert deleted == 2
    assert tl.count() == 0


def test_max_rows_trim_keeps_only_latest(tmp_path):
    db = tmp_path / "small.db"
    tl = CrossDeviceTimeline(db_path=str(db), max_rows=3)
    for i in range(8):
        tl.record("peer.discovered", {"device_id": f"d{i}"})
    assert tl.count() == 3
    rows = tl.list_events()
    # Newest three IDs survive
    assert [r["peer_id"] for r in rows] == ["d7", "d6", "d5"]
    tl.close()


def test_known_kinds_constants_are_strings_and_documented():
    assert "peer.discovered" in KNOWN_KINDS
    assert "pair.trusted" in KNOWN_KINDS
    assert all(isinstance(k, str) and "." in k for k in KNOWN_KINDS)


def test_default_max_rows_is_positive_when_env_unset(monkeypatch):
    # Sanity: the constant is sensible.
    assert DEFAULT_MAX_ROWS > 0
