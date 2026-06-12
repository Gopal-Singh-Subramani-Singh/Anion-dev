"""tests/test_anion_term_streaming.py — covers stream_chat().

Streaming wrapper must:
  - Drive a provider's stream() iterator, calling on_token per chunk.
  - Fall back to complete() when stream() is missing or raises.
  - Fall back to caller's fallback() when no model is available.
  - Honour total deadline (truncated=True).
  - Trip the stall watchdog when chunks stop arriving (stalled=True).
  - Tolerate misbehaving on_token callbacks without losing tokens.
  - Never raise — terminal needs to keep printing prompts.
"""

from __future__ import annotations

import time
from collections.abc import Iterator

import pytest
from anion_term.streaming import (
    set_model_provider,
    stream_chat,
)

# ── Fakes ────────────────────────────────────────────────────────────


class FakeStreamingModel:
    """Stream-capable provider double.

    Args:
      chunks: tokens (or chunk strings) to yield.
      per_chunk_sleep: delay between chunks (for stall / deadline tests).
      raise_at: index at which to raise during iteration.
      complete_text: response for the .complete() fallback path.
    """

    def __init__(
        self,
        chunks: list[str],
        *,
        per_chunk_sleep: float = 0.0,
        raise_at: int | None = None,
        complete_text: str = "(complete fallback)",
        complete_raises: BaseException | None = None,
    ):
        self.chunks = list(chunks)
        self.per_chunk_sleep = per_chunk_sleep
        self.raise_at = raise_at
        self.complete_text = complete_text
        self.complete_raises = complete_raises
        self.complete_calls = 0
        self.stream_calls = 0

    def stream(self, prompt: str, system: str = "", options=None) -> Iterator[str]:
        self.stream_calls += 1
        for i, c in enumerate(self.chunks):
            if self.raise_at is not None and i >= self.raise_at:
                raise RuntimeError(f"stream broke at chunk {i}")
            if self.per_chunk_sleep:
                time.sleep(self.per_chunk_sleep)
            yield c

    def complete(self, prompt: str, system: str = "", options=None) -> str:
        self.complete_calls += 1
        if self.complete_raises is not None:
            raise self.complete_raises
        return self.complete_text


class CompleteOnlyModel:
    """No stream() method — wrapper must fall back to complete()."""

    def __init__(self, text: str = "single-shot reply"):
        self.text = text
        self.calls = 0

    def complete(self, prompt: str, system: str = "", options=None) -> str:
        self.calls += 1
        return self.text


@pytest.fixture(autouse=True)
def _reset_provider():
    set_model_provider(None)
    yield
    set_model_provider(None)


# ── Happy path ───────────────────────────────────────────────────────


class TestHappyStream:
    def test_chunks_assembled_into_text(self):
        model = FakeStreamingModel(["Hello, ", "world", "!"])
        set_model_provider(lambda: model)
        seen: list[str] = []
        result = stream_chat(
            "say hi",
            on_token=seen.append,
            deadline=5.0,
            stall_seconds=2.0,
        )
        assert result.source == "stream"
        assert result.text == "Hello, world!"
        assert seen == ["Hello, ", "world", "!"]
        assert result.tokens == 3
        assert result.first_token_ms >= 0  # measured at first chunk
        assert not result.stalled
        assert not result.truncated

    def test_callback_optional(self):
        model = FakeStreamingModel(["a", "b"])
        set_model_provider(lambda: model)
        result = stream_chat("x", on_token=None, deadline=2.0)
        assert result.text == "ab"

    def test_misbehaving_callback_doesnt_kill_stream(self):
        model = FakeStreamingModel(["x", "y", "z"])
        set_model_provider(lambda: model)
        seen: list[str] = []

        def cb(s: str) -> None:
            seen.append(s)
            raise ValueError("UI rendered crashed!")

        result = stream_chat("x", on_token=cb, deadline=2.0)
        # All three chunks were collected internally even though every
        # callback raised; assembled text is still complete.
        assert result.text == "xyz"
        assert len(seen) == 3


# ── Fallback paths ───────────────────────────────────────────────────


class TestFallback:
    def test_no_model_uses_fallback(self):
        set_model_provider(lambda: None)
        result = stream_chat(
            "x",
            fallback=lambda: "I'm offline right now.",
        )
        assert result.source == "fallback"
        assert result.text == "I'm offline right now."

    def test_no_model_no_fallback_uses_generic(self):
        set_model_provider(lambda: None)
        result = stream_chat("x")
        assert result.source == "fallback"
        assert "no model" in result.text.lower() or "ollama" in result.text.lower()

    def test_provider_without_stream_uses_complete(self):
        m = CompleteOnlyModel("from complete")
        set_model_provider(lambda: m)
        seen: list[str] = []
        result = stream_chat("x", on_token=seen.append)
        assert result.source == "complete"
        assert result.text == "from complete"
        # Even from complete() the callback fires with the full text once.
        assert seen == ["from complete"]
        assert m.calls == 1

    def test_stream_raises_falls_back_to_complete(self):
        # raise_at=0 — first iteration explodes before any chunk
        # arrives. Wrapper should silently switch to complete().
        m = FakeStreamingModel(["never seen"], raise_at=0,
                               complete_text="rescued")
        set_model_provider(lambda: m)
        result = stream_chat("x")
        assert result.source == "complete"
        assert result.text == "rescued"

    def test_empty_stream_falls_back_to_complete(self):
        # Stream yields nothing — fall back to complete().
        m = FakeStreamingModel([], complete_text="from complete")
        set_model_provider(lambda: m)
        result = stream_chat("x")
        assert result.source == "complete"

    def test_both_paths_fail_uses_fallback(self):
        m = FakeStreamingModel(
            ["x"], raise_at=0,
            complete_raises=RuntimeError("complete also down"),
        )
        set_model_provider(lambda: m)
        result = stream_chat("x", fallback=lambda: "graceful failure")
        assert result.source == "fallback"
        assert result.text == "graceful failure"


# ── Budget / safety ──────────────────────────────────────────────────


class TestBudget:
    def test_deadline_truncates(self):
        # 5 chunks at 0.5s each = 2.5s; deadline of 0.6s should cut.
        model = FakeStreamingModel(
            ["a", "b", "c", "d", "e"], per_chunk_sleep=0.5
        )
        set_model_provider(lambda: model)
        t0 = time.monotonic()
        result = stream_chat("x", deadline=0.6, stall_seconds=5.0)
        elapsed = time.monotonic() - t0
        assert elapsed < 1.5
        assert result.truncated
        assert result.source == "stream"
        # We got at least one chunk before the cut.
        assert result.tokens >= 1

    def test_stall_watchdog(self):
        # First chunk arrives, then a long pause, then another. The
        # stall watchdog should trip on the gap.
        class StallingModel:
            def stream(self, prompt, system="", options=None):
                yield "first "
                time.sleep(1.5)
                yield "second"

            def complete(self, prompt, system="", options=None):
                return "should not be called"

        set_model_provider(lambda: StallingModel())
        result = stream_chat("x", deadline=5.0, stall_seconds=0.3)
        assert result.stalled
        assert result.text == "first "

    def test_stall_does_not_trip_on_fast_chunks(self):
        model = FakeStreamingModel(
            ["a"] * 5, per_chunk_sleep=0.05
        )
        set_model_provider(lambda: model)
        result = stream_chat("x", deadline=5.0, stall_seconds=2.0)
        assert not result.stalled
        assert result.tokens == 5


# ── Result shape ─────────────────────────────────────────────────────


class TestResult:
    def test_total_ms_set(self):
        model = FakeStreamingModel(["a", "b"])
        set_model_provider(lambda: model)
        result = stream_chat("x")
        assert result.total_ms >= 0
        assert isinstance(result.text, str)

    def test_first_token_ms_only_for_streamed(self):
        m = CompleteOnlyModel("x")
        set_model_provider(lambda: m)
        r = stream_chat("x")
        assert r.first_token_ms == 0
        assert r.source == "complete"
