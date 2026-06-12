"""tests/test_local_first_invariant.py — Tier 1 invariant tripwire.

The $0 posture demands one hard guarantee: during a normal session, Anion
must NOT open an outbound HTTP connection to any non-local host unless the
user explicitly opted into cloud. This test is the tripwire — it catches the
exact regression (an accidental cloud call) that costs money in a paid
project and costs trust in a free one.

How it works:
  * We wrap ``http.client.HTTPConnection``/``HTTPSConnection`` (every urllib
    HTTP call funnels through these) to record the destination host WITHOUT
    connecting.
  * ``_is_local`` treats loopback / private / link-local IPs and
    ``localhost`` / ``*.local`` as local (Ollama lives at 127.0.0.1:11434).
  * We exercise a default (cloud-off) session and assert zero non-local hosts.
  * A positive control proves the recorder actually detects egress.
"""

from __future__ import annotations

import http.client
import ipaddress

import pytest
from anion_cloud_guard import CloudGuard, reset_cloud_guard

_LOCAL_NAMES = {"localhost", "127.0.0.1", "::1", "0.0.0.0", ""}


def _is_local(host: str) -> bool:
    h = (host or "").strip().lower().strip("[]")
    if h in _LOCAL_NAMES or h.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(h)
        return ip.is_loopback or ip.is_private or ip.is_link_local
    except ValueError:
        return False  # a real hostname like api.openai.com -> non-local


@pytest.fixture
def http_hosts(monkeypatch):
    """Record every HTTP(S) destination host; never actually connect."""
    hosts = []
    orig_http = http.client.HTTPConnection.__init__
    orig_https = http.client.HTTPSConnection.__init__

    def rec_http(self, host, *a, **k):
        hosts.append(host)
        return orig_http(self, host, *a, **k)

    def rec_https(self, host, *a, **k):
        hosts.append(host)
        return orig_https(self, host, *a, **k)

    monkeypatch.setattr(http.client.HTTPConnection, "__init__", rec_http)
    monkeypatch.setattr(http.client.HTTPSConnection, "__init__", rec_https)
    return hosts


def _non_local(hosts):
    return [h for h in hosts if not _is_local(h)]


def test_recorder_detects_nonlocal_egress(http_hosts):
    """Positive control: the tripwire must actually fire on a cloud host."""
    http.client.HTTPSConnection("api.openai.com")  # constructed, not connected
    assert "api.openai.com" in _non_local(http_hosts)


def test_local_connection_not_flagged(http_hosts):
    http.client.HTTPConnection("127.0.0.1", 11434)  # Ollama — local, allowed
    assert _non_local(http_hosts) == []


def test_default_session_makes_no_nonlocal_http(http_hosts, monkeypatch):
    """A cloud-off session must not dial any non-local host."""
    monkeypatch.delenv("ANION_CLOUD_ENABLED", raising=False)
    reset_cloud_guard()

    from assistant.model_router import ModelRouter, ProviderClass

    router = ModelRouter()  # cloud OFF by default (guard decides)
    assert router.cloud_enabled is False

    # Exercise routing decisions that, on a misconfigured build, might reach
    # for the cloud. None of these should open a non-local socket.
    for intent in ("conversation", "summarization", "explanation", "tool_execution"):
        route = router.route(intent)
        assert route.provider == ProviderClass.LOCAL_OLLAMA

    assert _non_local(http_hosts) == [], (
        f"local-first invariant violated: outbound HTTP to {_non_local(http_hosts)}"
    )


def test_cloud_egress_requires_explicit_opt_in():
    """With cloud off, neither ollama_cloud nor external_cloud is permitted."""
    g = CloudGuard(env={}, settings={})
    assert g.cloud_allowed("ollama_cloud") is False
    assert g.cloud_allowed("external_cloud") is False
    assert g.cloud_allowed("local_ollama") is True

    # Explicit opt-in flips ollama_cloud on; external still needs a user key.
    g2 = CloudGuard(env={"ANION_CLOUD_ENABLED": "1"}, settings={})
    assert g2.cloud_allowed("ollama_cloud") is True
    assert g2.cloud_allowed("external_cloud") is False


def test_guardrail_blocks_cloud_action_without_network(http_hosts, monkeypatch):
    """The guardrail refuses a cloud action (cloud off) and opens no socket."""
    monkeypatch.delenv("ANION_CLOUD_ENABLED", raising=False)
    reset_cloud_guard()
    from anion_capability import CapabilityMatrix
    from anion_guardrail import Action, Guardrail

    g = Guardrail(cloud_guard=CloudGuard(env={}), capabilities=CapabilityMatrix())
    ran = {}
    res = g.enforce(
        Action(kind="ask_model", route="cloud", provider="ollama_cloud", intent="conversation"),
        lambda a: ran.setdefault("hit", True),
    )
    assert res.allowed is False and res.stage == "budget"
    assert "hit" not in ran
    assert _non_local(http_hosts) == []
