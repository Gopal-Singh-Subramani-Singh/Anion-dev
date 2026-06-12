"""tests/test_anion_audit.py — Tier 1, Step 5: hash-chained audit log."""

from __future__ import annotations

import sqlite3

import pytest
from anion_audit import GENESIS_HASH, HashChainedAuditLog


@pytest.fixture
def log(tmp_path):
    return HashChainedAuditLog(db_path=str(tmp_path / "audit.db"))


def test_append_returns_hash_and_chains(log):
    h1 = log.append({"action": "a"})
    h2 = log.append({"action": "b"})
    assert len(h1) == 64 and len(h2) == 64
    assert h1 != h2
    entries = log.entries()
    assert entries[0].prev_hash == GENESIS_HASH
    assert entries[1].prev_hash == h1
    assert log.head_hash() == h2
    assert log.count() == 2


def test_clean_chain_verifies(log):
    for i in range(5):
        log.append({"i": i})
    ok, broken = log.verify()
    assert ok is True and broken is None


def test_detects_edited_payload(log, tmp_path):
    log.append({"action": "read", "path": "/safe"})
    log.append({"action": "delete", "path": "/important"})
    log.append({"action": "read", "path": "/other"})

    # Tamper directly in the DB: rewrite entry 2's payload to hide the delete.
    con = sqlite3.connect(str(tmp_path / "audit.db"))
    con.execute("UPDATE audit_chain SET payload=? WHERE seq=2",
                ('{"action":"read","path":"/important"}',))
    con.commit()
    con.close()

    ok, broken = log.verify()
    assert ok is False
    assert broken == 2


def test_detects_deleted_row(log, tmp_path):
    for i in range(4):
        log.append({"i": i})
    con = sqlite3.connect(str(tmp_path / "audit.db"))
    con.execute("DELETE FROM audit_chain WHERE seq=2")
    con.commit()
    con.close()
    ok, broken = log.verify()
    assert ok is False
    # seq 2 is gone, so row that was seq 3 now sits at position 2 -> mismatch.
    assert broken == 3


def test_detects_tampered_hash(log, tmp_path):
    log.append({"i": 0})
    log.append({"i": 1})
    con = sqlite3.connect(str(tmp_path / "audit.db"))
    con.execute("UPDATE audit_chain SET entry_hash=? WHERE seq=2", ("deadbeef" * 8,))
    con.commit()
    con.close()
    ok, broken = log.verify()
    assert ok is False and broken == 2


def test_append_is_failsafe_on_bad_payload(log):
    # Non-dict payloads are wrapped, never crash.
    h = log.append("just a string")  # type: ignore[arg-type]
    assert len(h) == 64
    assert log.entries()[-1].payload == {"value": "just a string"}


def test_guardrail_uses_hash_chain_when_present(tmp_path, monkeypatch):
    import anion_audit
    monkeypatch.setattr(anion_audit, "_global_audit",
                        HashChainedAuditLog(db_path=str(tmp_path / "audit.db")))
    from anion_capability import CapabilityMatrix
    from anion_cloud_guard import CloudGuard
    from anion_guardrail import Action, Guardrail

    g = Guardrail(cloud_guard=CloudGuard(env={}), capabilities=CapabilityMatrix())
    res = g.enforce(Action(kind="open_url", route="local"), lambda a: "ok")
    assert res.allowed is True
    # audit_id is the chain hash, and the chain verifies.
    assert res.audit_id == anion_audit.get_audit_log().head_hash()
    ok, broken = anion_audit.get_audit_log().verify()
    assert ok is True
