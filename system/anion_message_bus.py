#!/usr/bin/env python3
"""
anion_message_bus.py — Coordinate: in-process inter-agent pub/sub.

Agents currently coordinate by polling shared SQLite / D-Bus signals. This is
the missing primitive: topic-based publish/subscribe so an agent can *react*
to events instead of polling, with a bounded replay buffer so a late
subscriber can catch up on what it missed.

Stdlib only, thread-safe, fail-safe (a bad subscriber never breaks publish or
other subscribers). Topics support a single trailing ``*`` wildcard
(``aria.*`` matches ``aria.tool.done``).
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

Handler = Callable[["Message"], None]


@dataclass
class Message:
    topic: str
    payload: Any
    ts: float = field(default_factory=time.time)
    seq: int = 0


def _topic_matches(pattern: str, topic: str) -> bool:
    if pattern == topic or pattern == "*":
        return True
    if pattern.endswith(".*"):
        return topic == pattern[:-2] or topic.startswith(pattern[:-1])
    return False


class MessageBus:
    def __init__(self, replay_size: int = 256):
        self._lock = threading.RLock()
        self._subs: dict[str, list[Handler]] = {}
        self._replay: deque[Message] = deque(maxlen=max(1, replay_size))
        self._seq = 0

    def subscribe(self, pattern: str, handler: Handler, *, replay: bool = False) -> Callable[[], None]:
        """Register ``handler`` for ``pattern``. Returns an unsubscribe fn.

        With ``replay=True`` the handler is immediately fed matching messages
        still in the replay buffer (catch-up), oldest first.
        """
        with self._lock:
            self._subs.setdefault(pattern, []).append(handler)
            backlog = [m for m in self._replay if _topic_matches(pattern, m.topic)] if replay else []
        for m in backlog:
            self._safe_call(handler, m)

        def _unsub() -> None:
            with self._lock:
                lst = self._subs.get(pattern)
                if lst and handler in lst:
                    lst.remove(handler)
        return _unsub

    def publish(self, topic: str, payload: Any = None) -> Message:
        with self._lock:
            self._seq += 1
            msg = Message(topic=topic, payload=payload, seq=self._seq)
            self._replay.append(msg)
            handlers = [h for pat, hs in self._subs.items()
                        if _topic_matches(pat, topic) for h in hs]
        for h in handlers:
            self._safe_call(h, msg)
        return msg

    def history(self, pattern: str = "*", limit: int = 50) -> list[Message]:
        with self._lock:
            matched = [m for m in self._replay if _topic_matches(pattern, m.topic)]
        return matched[-limit:]

    @staticmethod
    def _safe_call(handler: Handler, msg: Message) -> None:
        try:
            handler(msg)
        except Exception:
            pass


_global_bus: MessageBus | None = None
_global_lock = threading.Lock()


def get_bus() -> MessageBus:
    global _global_bus
    with _global_lock:
        if _global_bus is None:
            _global_bus = MessageBus()
        return _global_bus


def reset_bus() -> None:
    """For tests."""
    global _global_bus
    with _global_lock:
        _global_bus = None
