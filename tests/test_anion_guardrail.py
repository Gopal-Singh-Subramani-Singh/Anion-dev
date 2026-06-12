"""tests/test_anion_guardrail.py — Tier 1, Step 4: unified guardrail pipeline."""

from __future__ import annotations

import pytest
from anion_capability import CapabilityMatrix
from anion_cloud_guard import CloudGuard
from anion_guardrail import Action, Guardrail
from anion_metrics import MetricsRegistry
from anion_perf import PerfTracer


class RecordingAudit:
    def __init__(self):
        self.entries = []

    def append(self, entry):
        self.entries.append(entry)
        return f"id{len(self.entries)}"


@pytest.fixture
def reg():
    return MetricsRegistry(tracer=PerfTracer())


def _grail(reg, *, env=None, cloud_settings=None, caps=None, audit=None, policy_fn=None):
    return Guardrail(
        cloud_guard=CloudGuard(env=env or {}, settings=cloud_settings or {}, registry=reg),
        capabilities=caps or CapabilityMatrix(),
        audit=audit or RecordingAudit(),
        policy_fn=policy_fn,
        registry=reg,
        env=env or {},
    )


def _ran(flag):
    def _execute(action):
        flag["ran"] = True
        flag["payload"] = action.payload
        return "done"
    return _execute


def test_local_action_executes(reg):
    g = _grail(reg)
    flag = {}
    res = g.enforce(Action(kind="open_url", route="local"), _ran(flag))
    assert res.allowed and res.executed and res.result == "done"
    assert res.stage == "execute"
    assert flag["ran"] is True


def test_policy_block_all_denies_first(reg):
    audit = RecordingAudit()
    g = _grail(reg, env={"ANION_GUARDRAIL_BLOCK_ALL": "1"}, audit=audit)
    flag = {}
    res = g.enforce(Action(kind="open_url"), _ran(flag))
    assert res.allowed is False and res.stage == "policy"
    assert "ran" not in flag
    assert audit.entries[-1]["outcome"] == "denied"


def test_budget_blocks_cloud_when_not_opted_in(reg):
    g = _grail(reg)  # cloud off by default
    flag = {}
    res = g.enforce(
        Action(kind="ask_model", route="cloud", provider="ollama_cloud", intent="conversation"),
        _ran(flag),
    )
    assert res.allowed is False and res.stage == "budget"
    assert "ran" not in flag


def test_budget_allows_cloud_when_opted_in(reg):
    g = _grail(reg, env={"ANION_CLOUD_ENABLED": "1"})
    flag = {}
    res = g.enforce(
        Action(kind="ask_model", route="cloud", provider="ollama_cloud"),
        _ran(flag),
    )
    assert res.allowed is True and res.executed is True


def test_capability_denies_tool(reg):
    caps = CapabilityMatrix()
    caps.revoke_tool("rm_rf")
    g = _grail(reg, caps=caps)
    flag = {}
    res = g.enforce(Action(kind="rm_rf"), _ran(flag))
    assert res.allowed is False and res.stage == "capability"
    assert "ran" not in flag


def test_capability_denies_ssh_path(reg):
    g = _grail(reg)
    flag = {}
    res = g.enforce(
        Action(kind="read_file", paths=("~/.ssh/id_rsa",), path_mode="read"),
        _ran(flag),
    )
    assert res.allowed is False and res.stage == "capability"
    assert ".ssh" in res.reason


def test_redaction_scrubs_cloud_payload(reg):
    g = _grail(reg, env={"ANION_CLOUD_ENABLED": "1"})
    flag = {}
    res = g.enforce(
        Action(kind="ask_model", route="cloud", provider="ollama_cloud",
               payload={"text": "my password = hunter2 ok"}),
        _ran(flag),
    )
    assert res.allowed is True
    assert "hunter2" not in flag["payload"]["text"]
    assert "[REDACTED]" in flag["payload"]["text"]


def test_local_payload_not_redacted(reg):
    g = _grail(reg)
    flag = {}
    res = g.enforce(
        Action(kind="note", route="local", payload={"text": "password = hunter2"}),
        _ran(flag),
    )
    assert flag["payload"]["text"] == "password = hunter2"


def test_dry_run_skips_execute(reg):
    g = _grail(reg, env={"ANION_DRY_RUN": "1"})
    flag = {}
    res = g.enforce(Action(kind="open_url"), _ran(flag))
    assert res.allowed is True and res.executed is False and res.stage == "dry_run"
    assert "ran" not in flag


def test_execute_error_is_caught_and_audited(reg):
    audit = RecordingAudit()
    g = _grail(reg, audit=audit)

    def _boom(action):
        raise RuntimeError("kaboom")

    res = g.enforce(Action(kind="open_url"), _boom)
    assert res.allowed is False and res.stage == "execute"
    assert "kaboom" in res.reason
    assert audit.entries[-1]["outcome"] == "denied"


def test_metrics_recorded(reg):
    g = _grail(reg)
    g.enforce(Action(kind="open_url"), _ran({}))
    counters = reg.snapshot()["counters"]
    assert "anion_guardrail_actions_total" in counters


def test_audit_receives_every_decision(reg):
    audit = RecordingAudit()
    g = _grail(reg, audit=audit)
    g.enforce(Action(kind="open_url"), _ran({}))
    assert len(audit.entries) == 1
    assert audit.entries[0]["kind"] == "open_url"
    assert audit.entries[0]["outcome"] == "allowed"
