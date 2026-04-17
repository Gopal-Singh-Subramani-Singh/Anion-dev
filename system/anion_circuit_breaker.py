#!/usr/bin/env python3
"""
Anion Phase 8 Hardening: Circuit Breaker & Failure Resilience

Component-level isolation to prevent cascading failures:
  - CircuitBreaker: tracks failure counts and opens/closes circuits
  - ComponentGuard: named guard per subsystem with safe_call + fallback
  - SystemHealthRegistry: singleton aggregating all component health

States:
  - closed: healthy, calls pass through
  - open: broken, calls are short-circuited to fallback
  - half_open: testing recovery, limited calls allowed

Design rules:
  - Thread-safe
  - Fail-safe: circuit breaker failures never crash the caller
  - All state transitions are logged via events
  - No external dependencies
"""

import datetime as dt
import json
import os
import sys
import time
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from anion_ct import EventLogger


def _iso_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ── Circuit States ──

STATE_CLOSED = "closed"
STATE_OPEN = "open"
STATE_HALF_OPEN = "half_open"


class CircuitBreaker:
    """Circuit breaker for a single callable path.

    States:
      - closed: all calls pass through, failures are counted
      - open: all calls are rejected (use fallback), waits for recovery timeout
      - half_open: limited calls pass through to test recovery

    Transitions:
      closed → open: when failure_count >= failure_threshold
      open → half_open: after recovery_timeout_sec elapses
      half_open → closed: when a test call succeeds
      half_open → open: when a test call fails
    """

    def __init__(self, name: str, failure_threshold: int = 5,
                 recovery_timeout_sec: float = 60.0,
                 half_open_max_calls: int = 2):
        self.name = name
        self.failure_threshold = max(1, failure_threshold)
        self.recovery_timeout_sec = max(0.05, recovery_timeout_sec)
        self.half_open_max_calls = max(1, half_open_max_calls)

        self._state: str = STATE_CLOSED
        self._failure_count: int = 0
        self._success_count: int = 0
        self._last_failure_time: float = 0.0
        self._half_open_calls: int = 0
        self._lock = threading.Lock()

        # Stats
        self._total_calls: int = 0
        self._total_failures: int = 0
        self._total_fallbacks: int = 0

    @property
    def state(self) -> str:
        with self._lock:
            self._maybe_transition_to_half_open()
            return self._state

    def _maybe_transition_to_half_open(self):
        """Check if we should transition from open → half_open."""
        if self._state == STATE_OPEN:
            elapsed = time.time() - self._last_failure_time
            if elapsed >= self.recovery_timeout_sec:
                self._state = STATE_HALF_OPEN
                self._half_open_calls = 0

    def call(self, fn: Callable, *args, **kwargs) -> Tuple[Any, bool]:
        """Execute a function through the circuit breaker.

        Args:
            fn: The callable to execute
            *args, **kwargs: Arguments to pass to fn

        Returns:
            (result, success): The result and whether it succeeded.
            If circuit is open, raises CircuitOpenError.
        """
        with self._lock:
            self._total_calls += 1
            self._maybe_transition_to_half_open()

            if self._state == STATE_OPEN:
                self._total_fallbacks += 1
                raise CircuitOpenError(
                    f"Circuit '{self.name}' is open (failures={self._failure_count})"
                )

            if self._state == STATE_HALF_OPEN:
                if self._half_open_calls >= self.half_open_max_calls:
                    self._total_fallbacks += 1
                    raise CircuitOpenError(
                        f"Circuit '{self.name}' half-open limit reached"
                    )
                self._half_open_calls += 1

        # Execute outside lock
        try:
            result = fn(*args, **kwargs)
            self.record_success()
            return result, True
        except Exception as e:
            self.record_failure()
            raise

    def record_success(self):
        """Record a successful call."""
        with self._lock:
            self._success_count += 1
            if self._state == STATE_HALF_OPEN:
                # Recovery confirmed
                self._state = STATE_CLOSED
                self._failure_count = 0
                self._half_open_calls = 0
            elif self._state == STATE_CLOSED:
                # Reset failure count on success
                self._failure_count = 0

    def record_failure(self):
        """Record a failed call."""
        with self._lock:
            self._failure_count += 1
            self._total_failures += 1
            self._last_failure_time = time.time()

            if self._state == STATE_HALF_OPEN:
                # Recovery failed, reopen
                self._state = STATE_OPEN
                self._half_open_calls = 0
            elif self._state == STATE_CLOSED:
                if self._failure_count >= self.failure_threshold:
                    self._state = STATE_OPEN

    def reset(self):
        """Manually reset the circuit breaker to closed state."""
        with self._lock:
            self._state = STATE_CLOSED
            self._failure_count = 0
            self._half_open_calls = 0

    def get_stats(self) -> Dict:
        """Return circuit breaker statistics."""
        with self._lock:
            self._maybe_transition_to_half_open()
            return {
                "name": self.name,
                "state": self._state,
                "failure_count": self._failure_count,
                "failure_threshold": self.failure_threshold,
                "total_calls": self._total_calls,
                "total_failures": self._total_failures,
                "total_fallbacks": self._total_fallbacks,
                "recovery_timeout_sec": self.recovery_timeout_sec,
            }


class CircuitOpenError(Exception):
    """Raised when a circuit breaker is open and calls are rejected."""
    pass


class ComponentGuard:
    """Named guard wrapping a CircuitBreaker with fallback support.

    Each subsystem (e.g., 'ollama', 'dbus_workspace', 'semantic') gets
    its own ComponentGuard with independent failure tracking.
    """

    def __init__(self, name: str, logger: EventLogger,
                 failure_threshold: int = 5,
                 recovery_timeout_sec: float = 60.0):
        self.name = name
        self.logger = logger
        self.breaker = CircuitBreaker(
            name=name,
            failure_threshold=failure_threshold,
            recovery_timeout_sec=recovery_timeout_sec,
        )
        self._last_state: str = STATE_CLOSED

    def safe_call(self, fn: Callable, fallback: Any = None, *args, **kwargs) -> Any:
        """Execute fn through the circuit breaker with a fallback value.

        If the circuit is open or the call fails, returns the fallback value
        instead of raising an exception.

        Args:
            fn: The callable to execute
            fallback: Value to return on failure or circuit open
            *args, **kwargs: Arguments to pass to fn

        Returns:
            The result of fn, or fallback on failure
        """
        try:
            result, success = self.breaker.call(fn, *args, **kwargs)
            self._check_state_change()
            return result
        except CircuitOpenError:
            self._check_state_change()
            self.logger.log_event("system", "resilience.fallback_used", {
                "component": self.name,
                "reason": "circuit_open",
                "state": self.breaker.state,
            })
            return fallback
        except Exception as e:
            self._check_state_change()
            self.logger.log_event("system", "resilience.fallback_used", {
                "component": self.name,
                "reason": "call_failed",
                "error": str(e)[:200],
            })
            return fallback

    def _check_state_change(self):
        """Emit events on state transitions."""
        current = self.breaker.state
        if current != self._last_state:
            if current == STATE_OPEN:
                self.logger.log_event("system", "resilience.circuit_opened", {
                    "component": self.name,
                    "failure_count": self.breaker._failure_count,
                })
            elif current == STATE_CLOSED and self._last_state in (STATE_OPEN, STATE_HALF_OPEN):
                self.logger.log_event("system", "resilience.circuit_closed", {
                    "component": self.name,
                })
            self._last_state = current

    def get_health(self) -> Dict:
        """Return component health status."""
        stats = self.breaker.get_stats()
        state = stats["state"]
        return {
            "component": self.name,
            "healthy": state == STATE_CLOSED,
            "state": state,
            "failure_count": stats["failure_count"],
            "total_calls": stats["total_calls"],
            "total_failures": stats["total_failures"],
            "total_fallbacks": stats["total_fallbacks"],
        }


class SystemHealthRegistry:
    """Registry tracking all component guards for system-wide health visibility.

    Thread-safe singleton pattern for system-wide health aggregation.
    """

    _instance = None
    _init_lock = threading.Lock()

    def __new__(cls):
        with cls._init_lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._guards: Dict[str, ComponentGuard] = {}
                cls._instance._lock = threading.Lock()
            return cls._instance

    def register(self, guard: ComponentGuard):
        """Register a component guard."""
        with self._lock:
            self._guards[guard.name] = guard

    def unregister(self, name: str):
        """Unregister a component guard."""
        with self._lock:
            self._guards.pop(name, None)

    def get_guard(self, name: str) -> Optional[ComponentGuard]:
        """Get a registered guard by name."""
        with self._lock:
            return self._guards.get(name)

    def get_system_health(self) -> Dict:
        """Return aggregated health map for all registered components.

        Returns:
            {overall_healthy, components: {name: health_dict}, ts}
        """
        with self._lock:
            components = {}
            all_healthy = True
            for name, guard in self._guards.items():
                health = guard.get_health()
                components[name] = health
                if not health["healthy"]:
                    all_healthy = False

            return {
                "overall_healthy": all_healthy,
                "component_count": len(components),
                "components": components,
                "ts": _iso_now(),
            }

    def reset_all(self):
        """Reset all circuit breakers to closed state."""
        with self._lock:
            for guard in self._guards.values():
                guard.breaker.reset()

    @classmethod
    def reset_singleton(cls):
        """Reset the singleton (for testing only)."""
        with cls._init_lock:
            cls._instance = None
