#!/usr/bin/env python3
"""
assistant/streaming.py — Phase A: Streaming LLM Response Helpers

Provides streaming token-by-token output from Ollama, emitting structured
events that the UI can consume to progressively render assistant messages.

Works alongside the existing OllamaGateway but uses Ollama's streaming
HTTP endpoint directly for token-level granularity.
"""

import json
import logging
import threading
import time
import urllib.request
import urllib.error
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger("anion-streaming")

# Ollama endpoint
import os
OLLAMA_BASE_URL = os.environ.get("ANION_OLLAMA_URL", "http://127.0.0.1:11434")
OLLAMA_GENERATE_URL = f"{OLLAMA_BASE_URL}/api/generate"
DEFAULT_MODEL = os.environ.get("ANION_MODEL", "qwen2.5-coder:3b")


@dataclass
class StreamEvent:
    """Structured streaming event."""
    event_type: str  # stream_start, stream_token, stream_end, stream_error
    token: str = ""
    accumulated: str = ""
    done: bool = False
    error: str = ""
    model: str = ""
    latency_ms: int = 0
    metadata: Dict[str, Any] = field(default_factory=dict)


class StreamingSession:
    """Manages one streaming LLM response.

    Usage:
        session = StreamingSession(on_event=callback)
        session.start(prompt, system_prompt, model)
        # Callback receives StreamEvent objects as tokens arrive
        # Call session.cancel() to abort

    Guarantees:
    - Exactly one stream_start event at the beginning
    - Zero or more stream_token events with accumulated text
    - Exactly one stream_end or stream_error event at the end
    - Thread-safe cancellation
    - No UI blocking
    """

    def __init__(self, on_event: Callable[[StreamEvent], None],
                 event_logger=None):
        self._on_event = on_event
        self._event_logger = event_logger
        self._cancelled = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._accumulated = ""
        self._started = False

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(
        self,
        prompt: str,
        system_prompt: str = "",
        model: str = "",
        options: Optional[Dict[str, Any]] = None,
        timeout: float = 45.0,
    ) -> None:
        """Start streaming in a background thread."""
        if self.is_running:
            return

        self._cancelled.clear()
        self._accumulated = ""
        self._started = False

        model = model or DEFAULT_MODEL

        self._thread = threading.Thread(
            target=self._stream_worker,
            args=(prompt, system_prompt, model, options or {}, timeout),
            daemon=True,
        )
        self._thread.start()

    def cancel(self) -> None:
        """Cancel the current streaming session."""
        self._cancelled.set()

    def _stream_worker(
        self,
        prompt: str,
        system_prompt: str,
        model: str,
        options: Dict[str, Any],
        timeout: float,
    ) -> None:
        """Background worker that reads the Ollama streaming response."""
        t0 = time.time()

        # Emit start
        self._emit(StreamEvent(
            event_type="stream_start",
            model=model,
        ))
        self._started = True

        if self._event_logger:
            try:
                self._event_logger.log_event("system", "assistant_stream_start", {
                    "model": model, "prompt_length": len(prompt),
                })
            except Exception:
                pass

        body = {
            "model": model,
            "prompt": prompt,
            "stream": True,
        }
        if system_prompt:
            body["system"] = system_prompt
        if options:
            body["options"] = options

        try:
            data = json.dumps(body).encode("utf-8")
            req = urllib.request.Request(
                OLLAMA_GENERATE_URL,
                data=data,
                headers={"Content-Type": "application/json"},
                method="POST",
            )

            with urllib.request.urlopen(req, timeout=timeout) as resp:
                for raw_line in resp:
                    if self._cancelled.is_set():
                        break

                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line:
                        continue

                    try:
                        chunk = json.loads(line)
                    except json.JSONDecodeError:
                        continue

                    token = chunk.get("response", "")
                    if token:
                        self._accumulated += token
                        self._emit(StreamEvent(
                            event_type="stream_token",
                            token=token,
                            accumulated=self._accumulated,
                            model=model,
                        ))

                    if chunk.get("done", False):
                        break

            # Stream completed
            latency_ms = int((time.time() - t0) * 1000)
            self._emit(StreamEvent(
                event_type="stream_end",
                accumulated=self._accumulated,
                done=True,
                model=model,
                latency_ms=latency_ms,
            ))

            if self._event_logger:
                try:
                    self._event_logger.log_event("system", "assistant_stream_end", {
                        "model": model,
                        "total_chars": len(self._accumulated),
                        "latency_ms": latency_ms,
                    })
                except Exception:
                    pass

        except Exception as e:
            latency_ms = int((time.time() - t0) * 1000)
            error_msg = f"{type(e).__name__}: {e}"
            logger.error(f"Streaming error: {error_msg}")

            self._emit(StreamEvent(
                event_type="stream_error",
                error=error_msg,
                accumulated=self._accumulated,
                model=model,
                latency_ms=latency_ms,
            ))

            if self._event_logger:
                try:
                    self._event_logger.log_event("system", "assistant_stream_error", {
                        "model": model,
                        "error": error_msg,
                        "latency_ms": latency_ms,
                    })
                except Exception:
                    pass

    def _emit(self, event: StreamEvent) -> None:
        """Emit event to callback, catching exceptions."""
        try:
            self._on_event(event)
        except Exception as e:
            logger.error(f"Stream event callback error: {e}")


def stream_generate(
    prompt: str,
    system_prompt: str = "",
    model: str = "",
    options: Optional[Dict[str, Any]] = None,
    timeout: float = 45.0,
    on_event: Optional[Callable[[StreamEvent], None]] = None,
) -> StreamingSession:
    """Convenience function to start a streaming session.

    Returns the StreamingSession for cancellation control.
    """
    session = StreamingSession(on_event=on_event or (lambda e: None))
    session.start(prompt, system_prompt, model, options, timeout)
    return session
