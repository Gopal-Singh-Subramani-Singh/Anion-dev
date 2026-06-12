"""test_aria_agentic.py — Phase ARIA-AGENTIC tests.

Privacy + safety + budget + cloud-down + tool allowlist + trace.

These tests use a FakeOllamaCloud that scripts deterministic
``tool_calls`` / ``content`` returns, so the loop is exercised
end-to-end without ever hitting a real LLM. The action engine itself
is real — every successful tool call produces a real DB row in the
isolated ARIA home.
"""

from __future__ import annotations

import datetime as _dt
from typing import Any

import pytest

# ── Fakes ─────────────────────────────────────────────────────────────


class _CloudUnavailable(Exception):
    """Mirror of OllamaCloudProvider.CloudUnavailable for the fake."""


class FakeOllamaCloud:
    """Deterministic Ollama cloud stand-in.

    Pass a list of *responses*; each call to ``chat()`` consumes one.
    A response is either a dict (returned as the message) or an
    Exception subclass (raised).
    """

    CloudUnavailable = _CloudUnavailable

    def __init__(self, responses: list[Any]):
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def chat(self, messages, tools=None, options=None, timeout=None):  # noqa: ARG002
        self.calls.append({"messages": list(messages), "tools": tools})
        if not self._responses:
            return {"role": "assistant", "content": "(no more responses)", "tool_calls": []}
        nxt = self._responses.pop(0)
        if isinstance(nxt, type) and issubclass(nxt, BaseException):
            raise nxt("scripted failure")
        if isinstance(nxt, BaseException):
            raise nxt
        return nxt


class FakePrivacy:
    """PrivacyRedactor stand-in — every test states the verdict."""

    def __init__(self, cloud_safe: bool = True):
        self._cloud_safe = cloud_safe

    def is_query_safe_for_cloud(self, text: str) -> bool:  # noqa: ARG002
        return self._cloud_safe


def _tool_call(name: str, args: dict[str, Any], call_id: str = "c1") -> dict[str, Any]:
    return {
        "id": call_id,
        "function": {"name": name, "arguments": args},
    }


def _msg(content: str = "", tool_calls=None) -> dict[str, Any]:
    return {
        "role": "assistant",
        "content": content,
        "tool_calls": list(tool_calls or []),
    }


@pytest.fixture
def action_engine(aria_isolated):
    from assistant.aria_actions import AriaActionEngine
    from assistant.browser_actions import BrowserActionEngine

    opened = []
    eng = AriaActionEngine(
        browser=BrowserActionEngine(opener=lambda u: opened.append(u) or 0)
    )
    eng._opened_urls = opened
    return eng


def _build_loop(
    action_engine,
    responses,
    *,
    cloud_safe: bool = True,
    cloud_reachable: bool = True,
    budget=None,
    local_responses=None,
    pinned_provider=None,
):
    from assistant.aria_agentic import AgenticBudget, AriaAgenticLoop

    cloud = FakeOllamaCloud(responses)
    local = FakeOllamaCloud(local_responses) if local_responses is not None else None
    privacy = FakePrivacy(cloud_safe=cloud_safe)
    health = lambda: {"reachable": cloud_reachable}
    loop = AriaAgenticLoop(
        action_engine=action_engine,
        cloud_provider=cloud,
        local_provider=local,
        privacy_redactor=privacy,
        cloud_health=health,
        pinned_provider=pinned_provider,
        budget=budget or AgenticBudget(),
    )
    return loop, cloud, local


# ── Tests ─────────────────────────────────────────────────────────────


def test_happy_path_single_tool_call(action_engine):
    loop, cloud, _local = _build_loop(
        action_engine,
        responses=[
            _msg(tool_calls=[_tool_call("set_timer", {"label": "Focus", "duration_seconds": 60})]),
            _msg("Focus timer started for 1 minute."),
        ],
    )
    res = loop.run("start a focus session for 1 minute")
    assert res["ok"] is True
    assert res["action_type"] == "agentic"
    assert "Focus" in res["message"] or "focus" in res["message"].lower()
    # Real DB row written
    assert action_engine.timers.list_timers(status="running"), "timer row not created"
    # Trace has the tool call recorded
    trace = res["trace"]
    assert trace["status"] == "ok"
    assert any(c["name"] == "set_timer" for s in trace["steps"] for c in s["tool_calls"])


def test_privacy_gate_refuses_unsafe_input(action_engine):
    loop, cloud, _local = _build_loop(
        action_engine, responses=[], cloud_safe=False
    )
    res = loop.run("set a timer with my SSN 123-45-6789 in it")
    assert res["ok"] is False
    assert res["trace"]["status"] == "refused"
    # Loop must not have called the cloud at all
    assert cloud.calls == []
    # No timers created
    assert action_engine.timers.list_timers(status="running") == []


def test_blocks_disallowed_tool_name(action_engine):
    loop, cloud, _local = _build_loop(
        action_engine,
        responses=[
            _msg(tool_calls=[_tool_call("delete_files", {"path": "/etc"})]),
            _msg("I can't delete files."),
        ],
    )
    res = loop.run("delete /etc for me")
    trace = res["trace"]
    # Disallowed tool was blocked, not executed
    blocked: list[str] = []
    for s in trace["steps"]:
        blocked.extend(s["blocked_tools"])
    assert "delete_files" in blocked
    # No tool_results — nothing actually ran
    assert all(not s["tool_results"] for s in trace["steps"])


def test_terminates_at_max_steps(action_engine):
    # Model keeps calling list_todos forever — budget should stop it.
    looping = [_msg(tool_calls=[_tool_call("list_todos", {})])] * 10
    from assistant.aria_agentic import AgenticBudget

    loop, _cloud, _local = _build_loop(
        action_engine,
        responses=looping,
        budget=AgenticBudget(max_steps=2, max_tool_calls=10, wall_clock_seconds=5.0),
    )
    res = loop.run("list todos repeatedly")
    trace = res["trace"]
    assert trace["status"] in ("budget", "ok")
    # Hard cap on steps respected
    assert len(trace["steps"]) <= 2


def test_max_tool_calls_respected(action_engine):
    # One step, three tool calls, but budget allows only one.
    from assistant.aria_agentic import AgenticBudget

    loop, _cloud, _local = _build_loop(
        action_engine,
        responses=[
            _msg(tool_calls=[
                _tool_call("list_todos", {}, "a"),
                _tool_call("list_todos", {}, "b"),
                _tool_call("list_todos", {}, "c"),
            ]),
            _msg("Done."),
        ],
        budget=AgenticBudget(max_steps=2, max_tool_calls=1, wall_clock_seconds=5.0),
    )
    res = loop.run("call list_todos three times")
    trace = res["trace"]
    # Only 1 tool was executed (the others were blocked by budget).
    executed = [r for s in trace["steps"] for r in s["tool_results"]]
    assert len(executed) == 1


def test_cloud_down_falls_back_gracefully(action_engine):
    loop, cloud, _local = _build_loop(
        action_engine, responses=[], cloud_reachable=False
    )
    res = loop.run("set a timer for 5 minutes")
    assert res["trace"]["status"] == "cloud_down"
    assert cloud.calls == []
    # Honest message, not a hallucinated success
    assert "unavail" in res["message"].lower()


def test_cloud_chat_raises_short_circuits_loop(action_engine):
    loop, _cloud, _local = _build_loop(
        action_engine,
        responses=[FakeOllamaCloud.CloudUnavailable],
    )
    res = loop.run("set a timer for 5 minutes")
    assert res["trace"]["status"] == "cloud_down"


def test_invalid_tool_args_returns_error_to_model(action_engine):
    # set_timer requires duration_seconds; the model omits it, then
    # apologises in plain text.
    loop, _cloud, _local = _build_loop(
        action_engine,
        responses=[
            _msg(tool_calls=[_tool_call("set_timer", {"label": "X"})]),
            _msg("Sorry, I need a duration."),
        ],
    )
    res = loop.run("start a timer")
    trace = res["trace"]
    # Error came back to the model as a tool result, no DB row.
    assert action_engine.timers.list_timers(status="running") == []
    results = [r for s in trace["steps"] for r in s["tool_results"]]
    assert results and results[0]["ok"] is False
    assert "duration_seconds" in results[0]["error"]


def test_request_clarification_halts_loop(action_engine):
    loop, _cloud, _local = _build_loop(
        action_engine,
        responses=[
            _msg(tool_calls=[_tool_call("request_clarification", {"question": "How long?"})]),
            _msg("(loop should not get here)"),
        ],
    )
    res = loop.run("set a timer")
    # The model's clarification question becomes the final user message
    assert "How long" in res["message"]
    trace = res["trace"]
    # And the loop stopped after that step
    assert len(trace["steps"]) == 1


def test_action_history_logs_run(action_engine):
    from assistant.aria_db import list_action_history

    loop, _cloud, _local = _build_loop(
        action_engine,
        responses=[
            _msg(tool_calls=[_tool_call("add_todo", {"text": "buy milk"})]),
            _msg("Added."),
        ],
    )
    loop.run("add todo buy milk via agentic path")
    rows = list_action_history()
    types = {r["action_type"] for r in rows}
    assert "agentic" in types


def test_open_url_safety_recheck_blocks_unsafe_scheme(action_engine):
    # The schema validator already blocks javascript:, but make sure
    # is_safe_url is still consulted at exec time as defense in depth.
    from assistant.browser_actions import BrowserActionEngine

    class StrictBrowser(BrowserActionEngine):
        def is_safe_url(self, url):  # noqa: ARG002
            return False

        def open_url(self, url):  # noqa: ARG002
            return {"ok": True}

    action_engine.browser = StrictBrowser(opener=lambda u: 0)
    loop, _cloud, _local = _build_loop(
        action_engine,
        responses=[
            _msg(tool_calls=[_tool_call("open_url", {"url": "https://example.com"})]),
            _msg("Done."),
        ],
    )
    res = loop.run("open example.com")
    results = [r for s in res["trace"]["steps"] for r in s["tool_results"]]
    assert results and results[0]["ok"] is False
    assert "policy" in results[0]["error"].lower()


def test_looks_like_action_request_helper():
    from assistant.aria_agentic import looks_like_action_request

    assert looks_like_action_request("set a timer for 5 minutes")
    assert looks_like_action_request("remind me about laundry tomorrow")
    assert looks_like_action_request("open YouTube")
    assert not looks_like_action_request("explain async/await in python")
    assert not looks_like_action_request("what do you think of go vs rust")


def test_synthesizes_confirmation_when_model_silent(action_engine):
    # Model returns NO content and NO new tool_calls after a successful
    # tool run. The loop should still produce a user-facing message.
    loop, _cloud, _local = _build_loop(
        action_engine,
        responses=[
            _msg(tool_calls=[_tool_call("set_timer", {"duration_seconds": 60, "label": "Focus"})]),
            _msg(""),  # empty final turn
        ],
    )
    res = loop.run("start a 1 minute focus timer")
    assert res["message"], "loop must always produce a final message"
    # Synthesized phrasing is sane
    assert "minute" in res["message"].lower() or "timer" in res["message"].lower()


# ── Phase ARIA-AGENTIC v2: new tools + local fallback ───────────────────


def test_list_active_timers_returns_running(action_engine):
    # Pre-create a timer so list_active_timers has something to return.
    action_engine.timers.start_timer(label="Brew", duration_seconds=600)

    loop, _cloud, _ = _build_loop(
        action_engine,
        responses=[
            _msg(tool_calls=[_tool_call("list_active_timers", {})]),
            _msg("You have one timer running."),
        ],
    )
    res = loop.run("what timers are running")
    results = [r for s in res["trace"]["steps"] for r in s["tool_results"]]
    assert results and results[0]["ok"] is True
    assert results[0]["output"]["count"] == 1
    assert results[0]["output"]["items"][0]["label"] == "Brew"


def test_cancel_timer_by_match(action_engine):
    action_engine.timers.start_timer(label="Tea", duration_seconds=600)
    action_engine.timers.start_timer(label="Brew", duration_seconds=600)

    loop, _cloud, _ = _build_loop(
        action_engine,
        responses=[
            _msg(tool_calls=[_tool_call("cancel_timer", {"match": "tea"})]),
            _msg("Cancelled the Tea timer."),
        ],
    )
    res = loop.run("cancel the tea timer")
    results = [r for s in res["trace"]["steps"] for r in s["tool_results"]]
    assert results and results[0]["ok"] is True
    # Tea cancelled; Brew still running.
    running = action_engine.timers.list_timers(status="running")
    labels = {t["label"] for t in running}
    assert labels == {"Brew"}


def test_list_pending_reminders(action_engine):

    action_engine.reminders.create_reminder(
        text="laundry", when=_dt.datetime.now() + _dt.timedelta(hours=1)
    )
    loop, _cloud, _ = _build_loop(
        action_engine,
        responses=[
            _msg(tool_calls=[_tool_call("list_pending_reminders", {})]),
            _msg("You have one reminder."),
        ],
    )
    res = loop.run("what reminders do I have")
    results = [r for s in res["trace"]["steps"] for r in s["tool_results"]]
    assert results and results[0]["ok"] is True
    assert results[0]["output"]["count"] == 1
    assert results[0]["output"]["items"][0]["text"] == "laundry"


def test_cancel_reminder_by_match(action_engine):

    action_engine.reminders.create_reminder(
        text="laundry", when=_dt.datetime.now() + _dt.timedelta(hours=1)
    )
    loop, _cloud, _ = _build_loop(
        action_engine,
        responses=[
            _msg(tool_calls=[_tool_call("cancel_reminder", {"match": "laundry"})]),
            _msg("Cancelled."),
        ],
    )
    res = loop.run("cancel laundry reminder")
    results = [r for s in res["trace"]["steps"] for r in s["tool_results"]]
    assert results and results[0]["ok"] is True
    pending = action_engine.reminders.list_reminders(status="pending")
    assert pending == []


def test_read_pinned_file_blocked_on_cloud_route(action_engine, tmp_path):
    f = tmp_path / "secret.txt"
    f.write_text("private content")

    loop, _cloud, _ = _build_loop(
        action_engine,
        responses=[
            _msg(tool_calls=[_tool_call("read_pinned_file", {"path": str(f)})]),
            _msg("Sorry, can't do that on cloud."),
        ],
        pinned_provider=lambda: [str(f)],
    )
    # cloud_safe=True and cloud reachable, so the loop chooses the cloud
    # route. The catalog filter strips read_pinned_file entirely, but
    # we re-check at the dispatcher level too — so even if a model
    # produces the call name (this fake one does), it must be blocked.
    res = loop.run("read my pinned file")
    trace = res["trace"]
    assert trace["route"] == "cloud"
    blocked = []
    for s in trace["steps"]:
        blocked.extend(s["blocked_tools"])
    # The tool was blocked at the route check (in the loop) before
    # ever reaching dispatch.
    assert "read_pinned_file" in blocked


def test_read_pinned_file_allowed_on_local_route(action_engine, tmp_path):
    f = tmp_path / "notes.md"
    f.write_text("# notes\nThis is important content.")

    # cloud_safe=False forces local route.
    loop, _cloud, local = _build_loop(
        action_engine,
        responses=[],
        cloud_safe=False,
        local_responses=[
            _msg(tool_calls=[_tool_call(
                "read_pinned_file", {"path": str(f), "max_chars": 200}
            )]),
            _msg("Read the file."),
        ],
        pinned_provider=lambda: [str(f)],
    )
    res = loop.run("summarize my pinned notes")
    trace = res["trace"]
    assert trace["route"] == "local"
    assert trace["privacy_decision"] == "redirected_local"
    results = [r for s in trace["steps"] for r in s["tool_results"]]
    assert results and results[0]["ok"] is True
    assert "important content" in results[0]["output"]["content"]


def test_cloud_down_falls_back_to_local_provider(action_engine):
    # Cloud chat raises immediately; local picks up.
    loop, cloud, local = _build_loop(
        action_engine,
        responses=[FakeOllamaCloud.CloudUnavailable],
        local_responses=[
            _msg(tool_calls=[_tool_call("set_timer", {"duration_seconds": 60})]),
            _msg("Timer started."),
        ],
    )
    res = loop.run("set a 1 minute timer")
    trace = res["trace"]
    # Loop attempted cloud first, then transparently fell back to local.
    assert trace["route"] == "local"
    assert trace["privacy_decision"] == "redirected_local"
    # And actually executed the tool on local.
    assert action_engine.timers.list_timers(status="running")


def test_no_provider_available_refuses(action_engine):
    # No local, cloud unreachable. Loop must refuse honestly.
    from assistant.aria_agentic import AriaAgenticLoop

    cloud = FakeOllamaCloud([])
    privacy = FakePrivacy(cloud_safe=True)
    loop = AriaAgenticLoop(
        action_engine=action_engine,
        cloud_provider=cloud,
        local_provider=None,
        privacy_redactor=privacy,
        cloud_health=lambda: {"reachable": False},
    )
    res = loop.run("set a timer for 5 minutes")
    assert res["ok"] is False
    assert res["trace"]["status"] == "cloud_down"
    assert cloud.calls == []


def test_private_input_routes_to_local_when_available(action_engine):
    loop, cloud, local = _build_loop(
        action_engine,
        responses=[],
        cloud_safe=False,
        local_responses=[
            _msg(tool_calls=[_tool_call("add_todo", {"text": "buy milk"})]),
            _msg("Added."),
        ],
    )
    res = loop.run("add todo buy milk")
    trace = res["trace"]
    # Cloud must NOT have been called for a private-flagged input.
    assert cloud.calls == []
    assert trace["route"] == "local"
    # And the tool actually ran.
    items = action_engine.todos.list({"status": "open"})
    assert any(t["text"] == "buy milk" for t in items)


def test_schemas_for_route_filters_local_only_tools():
    from assistant.aria_tools import (
        LOCAL_ONLY_TOOLS,
        TOOL_SCHEMAS,
        schemas_for_route,
    )

    cloud_names = {s["function"]["name"] for s in schemas_for_route("cloud")}
    local_names = {s["function"]["name"] for s in schemas_for_route("local")}
    assert LOCAL_ONLY_TOOLS.isdisjoint(cloud_names)
    assert LOCAL_ONLY_TOOLS.issubset(local_names)
    # Cloud must include all non-local tools (otherwise we've broken the
    # existing tool surface).
    all_names = {s["function"]["name"] for s in TOOL_SCHEMAS}
    assert cloud_names == all_names - LOCAL_ONLY_TOOLS
