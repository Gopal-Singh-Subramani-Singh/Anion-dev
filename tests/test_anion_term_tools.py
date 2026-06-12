"""tests/test_anion_term_tools.py — covers chat_with_tools().

These tests use a fake model handle (FakeChatModel) to drive the
multi-turn loop deterministically, the same way test_ai_policy.py
uses FakeModel. No real Ollama needed.

The wrapper must:
  - Resolve tool calls and feed observations back to the model.
  - Stop when the model returns no more tool_calls.
  - Honour iteration cap (budget_exhausted).
  - Honour wall-clock deadline (timed_out).
  - Tolerate Ollama returning string-encoded `arguments`.
  - Never raise — even with a misbehaving dispatcher.
  - Stop and return when a tool returns approval_required=True.
  - Fall back gracefully when no model is available.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from typing import Any

import pytest
from anion_term.tools import (
    Dispatcher,
    ToolDispatchResult,
    chat_with_tools,
    set_model_provider,
)

# ── Fake model handle ────────────────────────────────────────────────


class FakeChatModel:
    """A test double for the .chat() interface.

    Args:
      responses: sequence of dicts to return in order on successive
        calls. Each response is a dict matching Ollama's parsed
        message: {role, content, tool_calls, done, ...}.
      sleep: optional per-call sleep to test timeouts.
      raises: optional exception to raise on chat().
    """

    def __init__(
        self,
        responses: Sequence[dict[str, Any]],
        *,
        sleep: float = 0.0,
        raises: BaseException | None = None,
    ):
        self._responses = list(responses)
        self._sleep = sleep
        self._raises = raises
        self.calls: list[dict[str, Any]] = []

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        options: dict[str, Any] | None = None,
        timeout: float = 15.0,
    ) -> dict[str, Any]:
        self.calls.append({"messages": list(messages), "tools": tools, "timeout": timeout})
        if self._sleep:
            time.sleep(self._sleep)
        if self._raises is not None:
            raise self._raises
        if self._responses:
            return self._responses.pop(0)
        # Default tail response if the test ran out of scripted answers.
        return {"role": "assistant", "content": "(end)", "tool_calls": [], "done": True}


@pytest.fixture(autouse=True)
def _reset_provider():
    set_model_provider(None)
    yield
    set_model_provider(None)


# ── Helpers ──────────────────────────────────────────────────────────


def _ok_dispatcher(tool_outputs: dict[str, dict[str, Any]] | None = None) -> Dispatcher:
    """Build a dispatcher that returns canned outputs per tool name."""
    outputs = dict(tool_outputs or {})

    def _dispatch(name: str, args: dict[str, Any]) -> ToolDispatchResult:
        out = outputs.get(name, {"echoed_args": args})
        return ToolDispatchResult(ok=True, tool_name=name, output=out, risk="low")

    return _dispatch


def _approval_dispatcher(approve_for: str = "delete_file") -> Dispatcher:
    def _dispatch(name: str, args: dict[str, Any]) -> ToolDispatchResult:
        if name == approve_for:
            return ToolDispatchResult(
                ok=False, tool_name=name, error="needs approval",
                approval_required=True, risk="high",
            )
        return ToolDispatchResult(ok=True, tool_name=name, output={})
    return _dispatch


def _explosive_dispatcher() -> Dispatcher:
    def _dispatch(name: str, args: dict[str, Any]) -> ToolDispatchResult:
        raise RuntimeError("dispatcher exploded")
    return _dispatch


def _tool_call(name: str, args: dict[str, Any], *, id_: str = "call_1") -> dict[str, Any]:
    return {"id": id_, "function": {"name": name, "arguments": args}}


# ── Tests ────────────────────────────────────────────────────────────


class TestHappyPath:
    def test_single_tool_call_then_final(self):
        model = FakeChatModel([
            {"role": "assistant", "content": "let me check",
             "tool_calls": [_tool_call("get_status", {})]},
            {"role": "assistant", "content": "all systems green", "tool_calls": []},
        ])
        set_model_provider(lambda: model)
        result = chat_with_tools(
            messages=[{"role": "user", "content": "status?"}],
            tools=[{"type": "function", "function": {"name": "get_status"}}],
            dispatch=_ok_dispatcher({"get_status": {"healthy": True}}),
        )
        assert result.source == "llm"
        assert result.iterations == 2
        assert result.final_text == "all systems green"
        assert len(result.tool_calls) == 1
        assert result.tool_calls[0].name == "get_status"
        assert result.tool_results[0].ok is True
        assert result.tool_results[0].output == {"healthy": True}
        assert not result.budget_exhausted
        assert not result.timed_out

    def test_no_tools_called_returns_text(self):
        model = FakeChatModel([
            {"role": "assistant", "content": "hi there", "tool_calls": []},
        ])
        set_model_provider(lambda: model)
        result = chat_with_tools(
            messages=[{"role": "user", "content": "hello"}],
            tools=[{"type": "function", "function": {"name": "noop"}}],
            dispatch=_ok_dispatcher(),
        )
        assert result.iterations == 1
        assert result.final_text == "hi there"
        assert result.tool_calls == []

    def test_string_encoded_arguments_parsed(self):
        # Some models send arguments as a JSON string rather than a dict.
        import json
        raw_args_json = json.dumps({"x": 42})
        model = FakeChatModel([
            {"role": "assistant", "content": "",
             "tool_calls": [
                 {"id": "c1", "function": {"name": "f", "arguments": raw_args_json}}
             ]},
            {"role": "assistant", "content": "done", "tool_calls": []},
        ])
        set_model_provider(lambda: model)
        captured: dict[str, Any] = {}

        def _dispatch(name: str, args: dict[str, Any]) -> ToolDispatchResult:
            captured.update(args)
            return ToolDispatchResult(ok=True, tool_name=name, output={})

        chat_with_tools(
            messages=[{"role": "user", "content": "x"}],
            tools=[],
            dispatch=_dispatch,
        )
        assert captured == {"x": 42}


class TestBudget:
    def test_iteration_cap(self):
        # Model keeps calling tools forever — we should stop at max_iterations.
        model = FakeChatModel([
            {"role": "assistant", "content": "step 1",
             "tool_calls": [_tool_call("loop", {})]},
            {"role": "assistant", "content": "step 2",
             "tool_calls": [_tool_call("loop", {})]},
            {"role": "assistant", "content": "step 3",
             "tool_calls": [_tool_call("loop", {})]},
            {"role": "assistant", "content": "should not reach", "tool_calls": []},
        ])
        set_model_provider(lambda: model)
        result = chat_with_tools(
            messages=[{"role": "user", "content": "go"}],
            tools=[],
            dispatch=_ok_dispatcher(),
            max_iterations=3,
        )
        assert result.iterations == 3
        assert result.budget_exhausted
        assert len(result.tool_calls) == 3

    def test_deadline_enforced(self):
        # Each chat call sleeps long enough to exceed the deadline.
        model = FakeChatModel(
            [
                {"role": "assistant", "content": "x",
                 "tool_calls": [_tool_call("f", {})]},
                {"role": "assistant", "content": "ok", "tool_calls": []},
            ],
            sleep=2.0,
        )
        set_model_provider(lambda: model)
        t0 = time.monotonic()
        result = chat_with_tools(
            messages=[{"role": "user", "content": "x"}],
            tools=[],
            dispatch=_ok_dispatcher(),
            deadline=0.3,
        )
        elapsed = time.monotonic() - t0
        # The wrapper adds 0.5s to thread join timeouts internally; verify
        # it doesn't blow past 2x the deadline.
        assert elapsed < 1.5, f"deadline not enforced: elapsed={elapsed:.2f}"
        assert result.timed_out


class TestSafety:
    def test_dispatcher_exception_captured(self):
        model = FakeChatModel([
            {"role": "assistant", "content": "",
             "tool_calls": [_tool_call("boom", {})]},
            {"role": "assistant", "content": "recovered", "tool_calls": []},
        ])
        set_model_provider(lambda: model)
        result = chat_with_tools(
            messages=[{"role": "user", "content": "x"}],
            tools=[],
            dispatch=_explosive_dispatcher(),
        )
        # The dispatcher exploded but the loop kept going.
        assert result.tool_results[0].ok is False
        assert "RuntimeError" in result.tool_results[0].error
        assert result.final_text == "recovered"

    def test_approval_required_halts_loop(self):
        model = FakeChatModel([
            {"role": "assistant", "content": "preparing delete",
             "tool_calls": [_tool_call("delete_file", {"path": "/tmp/x"})]},
            {"role": "assistant", "content": "should not be reached",
             "tool_calls": []},  # would-be next iteration
        ])
        set_model_provider(lambda: model)
        result = chat_with_tools(
            messages=[{"role": "user", "content": "wipe x"}],
            tools=[],
            dispatch=_approval_dispatcher(),
        )
        assert result.iterations == 1
        assert len(result.tool_calls) == 1
        assert result.tool_results[0].approval_required
        # The "should not be reached" content is exactly that.
        assert "should not be reached" not in (result.final_text or "")

    def test_tool_call_with_no_function_name(self):
        # Model returns a malformed tool call.
        model = FakeChatModel([
            {"role": "assistant", "content": "",
             "tool_calls": [{"id": "c1", "function": {"name": "", "arguments": {}}}]},
            {"role": "assistant", "content": "done", "tool_calls": []},
        ])
        set_model_provider(lambda: model)
        result = chat_with_tools(
            messages=[{"role": "user", "content": "x"}],
            tools=[],
            dispatch=_ok_dispatcher(),
        )
        assert result.tool_results[0].ok is False
        assert "no function name" in result.tool_results[0].error.lower()


class TestFallback:
    def test_no_model_returns_fallback(self):
        set_model_provider(lambda: None)
        result = chat_with_tools(
            messages=[{"role": "user", "content": "x"}],
            tools=[],
            dispatch=_ok_dispatcher(),
            fallback=lambda: "I'm offline.",
        )
        assert result.source == "fallback"
        assert result.final_text == "I'm offline."

    def test_no_model_no_fallback_uses_generic_text(self):
        set_model_provider(lambda: None)
        result = chat_with_tools(
            messages=[{"role": "user", "content": "x"}],
            tools=[],
            dispatch=_ok_dispatcher(),
        )
        assert result.source == "fallback"
        assert "no model" in result.final_text.lower() or "tool-calling" in result.final_text.lower()


class TestObservation:
    def test_observation_text_round_trip(self):
        # Tool results must serialise to JSON the model can parse back.
        import json
        r_ok = ToolDispatchResult(ok=True, tool_name="t", output={"k": "v"})
        parsed = json.loads(r_ok.to_observation_text())
        assert parsed == {"ok": True, "tool": "t", "output": {"k": "v"}}

        r_err = ToolDispatchResult(ok=False, tool_name="t", error="bad")
        parsed = json.loads(r_err.to_observation_text())
        assert parsed == {"ok": False, "tool": "t", "error": "bad"}
