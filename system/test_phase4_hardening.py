#!/usr/bin/env python3
"""
test_phase4_hardening.py — Phase 4 AI Layer Hardening Test Suite

Tests cover:
  - Model lifecycle management (load/unload/state tracking)
  - Inference timeout handling
  - Fallback triggering and determinism
  - Concurrency limits and queue behavior
  - Input normalization and output validation
  - Caching (embed + generate)
  - Security enforcement (localhost-only)
  - Observability event emission
  - Resource management
  - System stability under repeated failures

All tests use mocking — no live Ollama required.
"""

import hashlib
import json
import os
import sys
import threading
import time
import unittest
from unittest.mock import MagicMock, patch, PropertyMock
from typing import Any, Dict, List, Optional

# Ensure system/ is on path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from anion_ollama import (
    OllamaGateway,
    ModelManager,
    ModelState,
    ModelInfo,
    InferenceResult,
    TTLLRUCache,
    SecurityError,
    sanitize_input,
    deterministic_fallback_embed,
    deterministic_fallback_generate,
    _validate_localhost_url,
    get_gateway,
    reset_gateway,
    FALLBACK_VECTOR_DIM,
)


# ═══════════════════════════════════════════════════════════════════════════
# Helpers
# ═══════════════════════════════════════════════════════════════════════════

class MockEventLogger:
    """Captures events for assertion."""
    def __init__(self):
        self.events: List[Dict[str, Any]] = []
        self._lock = threading.Lock()

    def log_event(self, source: str, event: str, metadata: Optional[Dict] = None):
        with self._lock:
            self.events.append({
                "source": source,
                "event": event,
                "metadata": metadata or {},
            })

    def get_events(self, event_name: str) -> List[Dict]:
        with self._lock:
            return [e for e in self.events if e["event"] == event_name]

    def has_event(self, event_name: str) -> bool:
        return len(self.get_events(event_name)) > 0

    def clear(self):
        with self._lock:
            self.events.clear()


def make_gateway(event_logger=None) -> OllamaGateway:
    """Create a fresh gateway for testing."""
    reset_gateway()
    return OllamaGateway(event_logger=event_logger)


# ═══════════════════════════════════════════════════════════════════════════
# PART 1: Model Lifecycle Tests
# ═══════════════════════════════════════════════════════════════════════════

class TestModelLifecycle(unittest.TestCase):
    """Tests for model load/unload behavior, state transitions, and failure recovery."""

    def setUp(self):
        self.logger = MockEventLogger()
        self.manager = ModelManager(event_logger=self.logger)

    def test_initial_state_is_unloaded(self):
        """Unknown models start in UNLOADED state."""
        state = self.manager.get_state("nonexistent-model")
        self.assertEqual(state, ModelState.UNLOADED)

    def test_get_info_returns_none_for_unknown(self):
        """get_info returns None for untracked models."""
        self.assertIsNone(self.manager.get_info("unknown"))

    @patch("anion_ollama.urllib.request.urlopen")
    def test_load_transitions_to_ready(self, mock_urlopen):
        """Model transitions: unloaded → loading → ready."""
        mock_resp = MagicMock()
        mock_resp.read.return_value = json.dumps({"models": [{"name": "test-model"}]}).encode()
        mock_resp.__enter__ = lambda s: s
        mock_resp.__exit__ = MagicMock(return_value=False)
        mock_urlopen.return_value = mock_resp

        result = self.manager.ensure_loaded("test-model")
        self.assertTrue(result)
        self.assertEqual(self.manager.get_state("test-model"), ModelState.READY)

    @patch("anion_ollama.urllib.request.urlopen")
    def test_load_emits_events(self, mock_urlopen):
        """Loading emits model.loading and model.ready events."""
        mock_resp = MagicMock()
        mock_resp.read.return_value = json.dumps({"models": []}).encode()
        mock_resp.__enter__ = lambda s: s
        mock_resp.__exit__ = MagicMock(return_value=False)
        mock_urlopen.return_value = mock_resp

        self.manager.ensure_loaded("test-model")

        self.assertTrue(self.logger.has_event("model.loading"))
        # Model.ready is emitted since Ollama is reachable (returns True even with empty models list)
        self.assertTrue(self.logger.has_event("model.ready"))

    @patch("anion_ollama.urllib.request.urlopen")
    def test_load_failure_marks_failed(self, mock_urlopen):
        """If Ollama is unreachable, model transitions to FAILED."""
        mock_urlopen.side_effect = Exception("Connection refused")

        result = self.manager.ensure_loaded("fail-model")
        self.assertFalse(result)
        self.assertEqual(self.manager.get_state("fail-model"), ModelState.FAILED)
        self.assertTrue(self.logger.has_event("model.error"))

    @patch("anion_ollama.urllib.request.urlopen")
    def test_retry_after_failure(self, mock_urlopen):
        """A failed model can be retried and succeed."""
        # First call fails
        mock_urlopen.side_effect = Exception("Connection refused")
        self.manager.ensure_loaded("retry-model")
        self.assertEqual(self.manager.get_state("retry-model"), ModelState.FAILED)

        # Second call succeeds
        mock_resp = MagicMock()
        mock_resp.read.return_value = json.dumps({"models": [{"name": "retry-model"}]}).encode()
        mock_resp.__enter__ = lambda s: s
        mock_resp.__exit__ = MagicMock(return_value=False)
        mock_urlopen.side_effect = None
        mock_urlopen.return_value = mock_resp

        result = self.manager.ensure_loaded("retry-model")
        self.assertTrue(result)
        self.assertEqual(self.manager.get_state("retry-model"), ModelState.READY)

    def test_unload_transitions_to_unloaded(self):
        """Unloading a model transitions it to UNLOADED."""
        # Set up a ready model
        with self.manager._lock:
            self.manager._models["loaded-model"] = ModelInfo(
                name="loaded-model", state=ModelState.READY,
                last_used=time.time(),
            )
        self.assertEqual(self.manager.get_state("loaded-model"), ModelState.READY)

        self.manager.unload("loaded-model", reason="test")
        self.assertEqual(self.manager.get_state("loaded-model"), ModelState.UNLOADED)
        self.assertTrue(self.logger.has_event("model.unloaded"))

    def test_mark_busy_and_ready(self):
        """State transitions for busy/ready during inference."""
        with self.manager._lock:
            self.manager._models["m"] = ModelInfo(name="m", state=ModelState.READY)

        self.manager.mark_busy("m")
        self.assertEqual(self.manager.get_state("m"), ModelState.BUSY)

        self.manager.mark_ready("m")
        self.assertEqual(self.manager.get_state("m"), ModelState.READY)

    def test_mark_failed_emits_error(self):
        """mark_failed emits model.error event."""
        with self.manager._lock:
            self.manager._models["m"] = ModelInfo(name="m", state=ModelState.READY)

        self.manager.mark_failed("m", "test error")
        self.assertEqual(self.manager.get_state("m"), ModelState.FAILED)
        self.assertTrue(self.logger.has_event("model.error"))

    def test_idle_timeout_unloads_model(self):
        """Models idle beyond timeout are unloaded."""
        with self.manager._lock:
            self.manager._models["idle-model"] = ModelInfo(
                name="idle-model", state=ModelState.READY,
                last_used=time.time() - 1000,  # long ago
            )

        unloaded = self.manager.check_idle_models()
        self.assertIn("idle-model", unloaded)
        self.assertEqual(self.manager.get_state("idle-model"), ModelState.UNLOADED)

    def test_active_model_not_unloaded(self):
        """Recently used models are NOT unloaded."""
        with self.manager._lock:
            self.manager._models["active-model"] = ModelInfo(
                name="active-model", state=ModelState.READY,
                last_used=time.time(),  # just now
            )

        unloaded = self.manager.check_idle_models()
        self.assertNotIn("active-model", unloaded)
        self.assertEqual(self.manager.get_state("active-model"), ModelState.READY)

    def test_get_all_states(self):
        """get_all_states returns all tracked models."""
        with self.manager._lock:
            self.manager._models["a"] = ModelInfo(name="a", state=ModelState.READY)
            self.manager._models["b"] = ModelInfo(name="b", state=ModelState.FAILED)

        states = self.manager.get_all_states()
        self.assertEqual(states["a"], "ready")
        self.assertEqual(states["b"], "failed")

    def test_single_instance_policy(self):
        """ensure_loaded for an already-ready model just updates last_used, doesn't reload."""
        with self.manager._lock:
            self.manager._models["m"] = ModelInfo(
                name="m", state=ModelState.READY,
                last_used=100.0,
            )

        result = self.manager.ensure_loaded("m")
        self.assertTrue(result)
        with self.manager._lock:
            self.assertGreater(self.manager._models["m"].last_used, 100.0)


# ═══════════════════════════════════════════════════════════════════════════
# PART 2: Inference Timeout Tests
# ═══════════════════════════════════════════════════════════════════════════

class TestInferenceTimeout(unittest.TestCase):
    """Tests for timeout enforcement on generate and embed calls."""

    def setUp(self):
        self.logger = MockEventLogger()
        self.gw = make_gateway(self.logger)

    def tearDown(self):
        reset_gateway()

    @patch.object(OllamaGateway, '_do_generate')
    @patch.object(ModelManager, 'ensure_loaded', return_value=True)
    def test_generate_timeout_returns_fallback(self, mock_load, mock_gen):
        """Generate timeout returns structured fallback."""
        mock_gen.return_value = InferenceResult(ok=False, error="timeout", model="test")

        result = self.gw.generate("test prompt", model="test", timeout=1)
        self.assertTrue(result.ok)  # Fallback is ok=True
        self.assertTrue(result.fallback_used)
        self.assertEqual(result.fallback_reason, "timeout")

    @patch.object(OllamaGateway, '_do_embed')
    @patch.object(ModelManager, 'ensure_loaded', return_value=True)
    def test_embed_timeout_returns_fallback(self, mock_load, mock_embed):
        """Embed timeout returns deterministic fallback vector."""
        mock_embed.return_value = InferenceResult(ok=False, error="timeout", model="test")

        result = self.gw.embed("test text", model="test", timeout=1)
        self.assertTrue(result.ok)
        self.assertTrue(result.fallback_used)
        self.assertIsNotNone(result.vector)
        self.assertEqual(len(result.vector), FALLBACK_VECTOR_DIM)

    @patch.object(OllamaGateway, '_do_generate')
    @patch.object(ModelManager, 'ensure_loaded', return_value=True)
    def test_timeout_emits_fallback_event(self, mock_load, mock_gen):
        """Timeout triggers model.fallback_used event."""
        mock_gen.return_value = InferenceResult(ok=False, error="timeout", model="test")

        self.gw.generate("test", model="test")
        self.assertTrue(self.logger.has_event("model.fallback_used"))


# ═══════════════════════════════════════════════════════════════════════════
# PART 3: Fallback System Tests
# ═══════════════════════════════════════════════════════════════════════════

class TestFallbackSystem(unittest.TestCase):
    """Tests for deterministic fallback behavior."""

    def test_fallback_embed_deterministic(self):
        """Same input always produces same fallback embedding."""
        text = "hello world test input"
        v1 = deterministic_fallback_embed(text)
        v2 = deterministic_fallback_embed(text)
        self.assertEqual(v1, v2)

    def test_fallback_embed_correct_dim(self):
        """Fallback embedding has correct dimension."""
        vec = deterministic_fallback_embed("test")
        self.assertEqual(len(vec), FALLBACK_VECTOR_DIM)

    def test_fallback_embed_normalized(self):
        """Fallback embedding is L2-normalized."""
        vec = deterministic_fallback_embed("some words here")
        import math
        norm = math.sqrt(sum(x * x for x in vec))
        self.assertAlmostEqual(norm, 1.0, places=5)

    def test_fallback_embed_empty_input(self):
        """Empty input returns zero vector."""
        vec = deterministic_fallback_embed("")
        self.assertEqual(vec, [0.0] * FALLBACK_VECTOR_DIM)

    def test_fallback_embed_no_randomness(self):
        """Multiple calls with same input produce identical output."""
        results = set()
        text = "determinism test"
        for _ in range(10):
            vec = deterministic_fallback_embed(text)
            results.add(tuple(vec))
        self.assertEqual(len(results), 1, "Fallback embedding must be deterministic")

    def test_fallback_generate_deterministic(self):
        """Same prompt always produces same fallback output."""
        prompt = "What is the weather?"
        r1 = deterministic_fallback_generate(prompt)
        r2 = deterministic_fallback_generate(prompt)
        self.assertEqual(r1, r2)

    def test_fallback_generate_valid_json(self):
        """Fallback generation returns valid JSON."""
        result = deterministic_fallback_generate("test prompt")
        parsed = json.loads(result)
        self.assertEqual(parsed["status"], "fallback")
        self.assertEqual(parsed["source"], "deterministic")

    def test_fallback_generate_empty_input(self):
        """Empty prompt returns valid fallback."""
        result = deterministic_fallback_generate("")
        parsed = json.loads(result)
        self.assertEqual(parsed["status"], "fallback")

    def setUp(self):
        self.logger = MockEventLogger()
        self.gw = make_gateway(self.logger)

    def tearDown(self):
        reset_gateway()

    @patch.object(ModelManager, 'ensure_loaded', return_value=False)
    def test_unavailable_model_triggers_embed_fallback(self, mock_load):
        """Unavailable model → embed fallback with deterministic vector."""
        result = self.gw.embed("test text")
        self.assertTrue(result.ok)
        self.assertTrue(result.fallback_used)
        self.assertEqual(result.fallback_reason, "unavailable")
        self.assertIsNotNone(result.vector)
        self.assertEqual(len(result.vector), FALLBACK_VECTOR_DIM)

    @patch.object(ModelManager, 'ensure_loaded', return_value=False)
    def test_unavailable_model_triggers_generate_fallback(self, mock_load):
        """Unavailable model → generate fallback with structured response."""
        result = self.gw.generate("test prompt")
        self.assertTrue(result.ok)
        self.assertTrue(result.fallback_used)
        self.assertEqual(result.fallback_reason, "unavailable")
        parsed = json.loads(result.output)
        self.assertEqual(parsed["source"], "deterministic")

    @patch.object(OllamaGateway, '_do_embed')
    @patch.object(ModelManager, 'ensure_loaded', return_value=True)
    def test_invalid_output_triggers_embed_fallback(self, mock_load, mock_embed):
        """Invalid output from Ollama triggers embed fallback."""
        mock_embed.return_value = InferenceResult(ok=False, error="invalid_output", model="test")

        result = self.gw.embed("test", model="test")
        self.assertTrue(result.ok)
        self.assertTrue(result.fallback_used)

    @patch.object(ModelManager, 'ensure_loaded', return_value=False)
    def test_fallback_emits_event(self, mock_load):
        """Fallback usage emits model.fallback_used event."""
        self.gw.embed("test")
        self.assertTrue(self.logger.has_event("model.fallback_used"))
        events = self.logger.get_events("model.fallback_used")
        self.assertIn("reason", events[0]["metadata"])


# ═══════════════════════════════════════════════════════════════════════════
# PART 4: Concurrency Control Tests
# ═══════════════════════════════════════════════════════════════════════════

class TestConcurrencyControl(unittest.TestCase):
    """Tests for concurrency limits and queue behavior."""

    def setUp(self):
        self.logger = MockEventLogger()

    def tearDown(self):
        reset_gateway()

    @patch.object(OllamaGateway, '_do_generate')
    @patch.object(ModelManager, 'ensure_loaded', return_value=True)
    def test_concurrent_calls_limited(self, mock_load, mock_gen):
        """Concurrency is limited by semaphore."""
        # Track concurrent call count
        max_concurrent = [0]
        current = [0]
        lock = threading.Lock()

        def slow_generate(*args, **kwargs):
            with lock:
                current[0] += 1
                max_concurrent[0] = max(max_concurrent[0], current[0])
            time.sleep(0.1)
            with lock:
                current[0] -= 1
            return InferenceResult(ok=True, output="test", model="test", output_size=4)

        mock_gen.side_effect = slow_generate

        gw = make_gateway(self.logger)
        # Override semaphore to max=2 for testing
        gw._semaphore = threading.Semaphore(2)

        threads = []
        for _ in range(5):
            t = threading.Thread(target=lambda: gw.generate("test", model="test", use_cache=False))
            threads.append(t)
            t.start()

        for t in threads:
            t.join(timeout=10)

        self.assertLessEqual(max_concurrent[0], 2, "Should not exceed concurrency limit")

    @patch.object(ModelManager, 'ensure_loaded', return_value=True)
    def test_queue_timeout_returns_fallback(self, mock_load):
        """If queue is full and times out, fallback is returned."""
        gw = make_gateway(self.logger)
        # Block the semaphore entirely
        gw._semaphore = threading.Semaphore(0)

        # This should time out waiting for semaphore
        import anion_ollama
        original_timeout = anion_ollama.QUEUE_TIMEOUT
        anion_ollama.QUEUE_TIMEOUT = 0.1  # Very short for testing

        try:
            result = gw.generate("test", model="test")
            self.assertTrue(result.ok)
            self.assertTrue(result.fallback_used)
            self.assertEqual(result.fallback_reason, "queue_timeout")
        finally:
            anion_ollama.QUEUE_TIMEOUT = original_timeout


# ═══════════════════════════════════════════════════════════════════════════
# PART 5: Input Normalization Tests
# ═══════════════════════════════════════════════════════════════════════════

class TestInputNormalization(unittest.TestCase):
    """Tests for input sanitization and normalization."""

    def test_strip_control_chars(self):
        """Control characters are removed (except \\n, \\t)."""
        text = "hello\x00world\x01test\n\ttab"
        result = sanitize_input(text, 1000)
        self.assertNotIn("\x00", result)
        self.assertNotIn("\x01", result)
        self.assertIn("\n", result)
        self.assertIn("\t", result)

    def test_max_length_enforced(self):
        """Input is truncated to max length."""
        text = "a" * 10000
        result = sanitize_input(text, 100)
        self.assertEqual(len(result), 100)

    def test_unicode_normalized(self):
        """Unicode is NFC-normalized."""
        # é as two codepoints (e + combining accent)
        decomposed = "e\u0301"
        result = sanitize_input(decomposed, 1000)
        # Should be NFC normalized to single codepoint
        self.assertEqual(result, "é")

    def test_whitespace_collapsed(self):
        """Multiple spaces are collapsed to one."""
        text = "hello     world"
        result = sanitize_input(text, 1000)
        self.assertEqual(result, "hello world")

    def test_empty_input(self):
        """Empty string input returns empty string."""
        self.assertEqual(sanitize_input("", 1000), "")
        self.assertEqual(sanitize_input(None, 1000), "")

    def test_stripped(self):
        """Leading/trailing whitespace is stripped."""
        result = sanitize_input("  hello  ", 1000)
        self.assertEqual(result, "hello")


# ═══════════════════════════════════════════════════════════════════════════
# PART 6: Output Validation Tests
# ═══════════════════════════════════════════════════════════════════════════

class TestOutputValidation(unittest.TestCase):
    """Tests for output validation of inference results."""

    def setUp(self):
        self.logger = MockEventLogger()
        self.gw = make_gateway(self.logger)

    def tearDown(self):
        reset_gateway()

    @patch.object(OllamaGateway, '_do_generate')
    @patch.object(ModelManager, 'ensure_loaded', return_value=True)
    def test_empty_output_triggers_fallback(self, mock_load, mock_gen):
        """Empty LLM output triggers fallback."""
        mock_gen.return_value = InferenceResult(ok=False, error="empty_output", model="test")

        result = self.gw.generate("test", model="test")
        self.assertTrue(result.fallback_used)

    @patch.object(OllamaGateway, '_do_embed')
    @patch.object(ModelManager, 'ensure_loaded', return_value=True)
    def test_invalid_embed_output_triggers_fallback(self, mock_load, mock_embed):
        """Invalid embedding output (no vector) triggers fallback."""
        mock_embed.return_value = InferenceResult(ok=False, error="invalid_output", model="test")

        result = self.gw.embed("test", model="test")
        self.assertTrue(result.fallback_used)
        self.assertIsNotNone(result.vector)

    def test_inference_result_to_dict(self):
        """InferenceResult.to_dict() returns complete record."""
        r = InferenceResult(
            ok=True, output="test", model="m",
            latency_ms=42, input_size=10, output_size=4,
            fallback_used=True, fallback_reason="timeout",
        )
        d = r.to_dict()
        self.assertTrue(d["ok"])
        self.assertEqual(d["latency_ms"], 42)
        self.assertEqual(d["fallback_reason"], "timeout")


# ═══════════════════════════════════════════════════════════════════════════
# PART 7: Caching Tests
# ═══════════════════════════════════════════════════════════════════════════

class TestCaching(unittest.TestCase):
    """Tests for TTL LRU cache behavior."""

    def test_cache_hit(self):
        """Cached value is returned on hit."""
        cache = TTLLRUCache(max_entries=10, ttl_seconds=60)
        cache.put("key1", "value1")
        self.assertEqual(cache.get("key1"), "value1")

    def test_cache_miss(self):
        """Missing key returns None."""
        cache = TTLLRUCache(max_entries=10, ttl_seconds=60)
        self.assertIsNone(cache.get("missing"))

    def test_cache_ttl_expiry(self):
        """Expired entries return None."""
        cache = TTLLRUCache(max_entries=10, ttl_seconds=1.0)
        cache.put("key1", "value1")
        time.sleep(1.1)
        self.assertIsNone(cache.get("key1"))

    def test_cache_lru_eviction(self):
        """LRU eviction when capacity exceeded."""
        cache = TTLLRUCache(max_entries=3, ttl_seconds=60)
        cache.put("a", 1)
        cache.put("b", 2)
        cache.put("c", 3)
        cache.put("d", 4)  # Should evict "a"
        self.assertIsNone(cache.get("a"))
        self.assertEqual(cache.get("d"), 4)

    def test_cache_invalidation(self):
        """Explicit invalidation removes entry."""
        cache = TTLLRUCache(max_entries=10, ttl_seconds=60)
        cache.put("key1", "value1")
        cache.invalidate("key1")
        self.assertIsNone(cache.get("key1"))

    def test_cache_clear(self):
        """clear() removes all entries."""
        cache = TTLLRUCache(max_entries=10, ttl_seconds=60)
        cache.put("a", 1)
        cache.put("b", 2)
        cache.clear()
        self.assertEqual(cache.size(), 0)

    def test_cache_thread_safety(self):
        """Cache is safe under concurrent access."""
        cache = TTLLRUCache(max_entries=100, ttl_seconds=60)
        errors = []

        def writer():
            for i in range(50):
                try:
                    cache.put(f"key{i}", i)
                except Exception as e:
                    errors.append(e)

        def reader():
            for i in range(50):
                try:
                    cache.get(f"key{i}")
                except Exception as e:
                    errors.append(e)

        threads = [threading.Thread(target=writer) for _ in range(4)]
        threads += [threading.Thread(target=reader) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5)

        self.assertEqual(len(errors), 0, f"Thread safety errors: {errors}")

    def setUp(self):
        self.logger = MockEventLogger()
        self.gw = make_gateway(self.logger)

    def tearDown(self):
        reset_gateway()

    @patch.object(OllamaGateway, '_do_embed')
    @patch.object(ModelManager, 'ensure_loaded', return_value=True)
    def test_embed_cache_hit(self, mock_load, mock_embed):
        """Second embed call with same input returns cached result."""
        mock_embed.return_value = InferenceResult(
            ok=True, vector=[1.0, 2.0, 3.0], model="test", output_size=3,
        )

        r1 = self.gw.embed("test text", model="test")
        self.assertFalse(r1.cached)

        r2 = self.gw.embed("test text", model="test")
        self.assertTrue(r2.cached)
        self.assertEqual(r2.vector, [1.0, 2.0, 3.0])

        # Only one actual call
        self.assertEqual(mock_embed.call_count, 1)

    @patch.object(OllamaGateway, '_do_generate')
    @patch.object(ModelManager, 'ensure_loaded', return_value=True)
    def test_generate_cache_hit(self, mock_load, mock_gen):
        """Second generate call with same input returns cached result."""
        mock_gen.return_value = InferenceResult(
            ok=True, output="generated text", model="test", output_size=14,
        )

        r1 = self.gw.generate("test prompt", model="test")
        self.assertFalse(r1.cached)

        r2 = self.gw.generate("test prompt", model="test")
        self.assertTrue(r2.cached)
        self.assertEqual(r2.output, "generated text")
        self.assertEqual(mock_gen.call_count, 1)


# ═══════════════════════════════════════════════════════════════════════════
# PART 8: Security Tests
# ═══════════════════════════════════════════════════════════════════════════

class TestSecurity(unittest.TestCase):
    """Tests for localhost-only enforcement and input safety."""

    def test_localhost_127_valid(self):
        """127.0.0.1 URLs are valid."""
        self.assertTrue(_validate_localhost_url("http://127.0.0.1:11434"))

    def test_localhost_name_valid(self):
        """localhost URLs are valid."""
        self.assertTrue(_validate_localhost_url("http://localhost:11434"))

    def test_external_url_invalid(self):
        """External URLs are rejected."""
        self.assertFalse(_validate_localhost_url("http://api.openai.com"))
        self.assertFalse(_validate_localhost_url("https://cloud.google.com"))

    def test_empty_url_invalid(self):
        self.assertFalse(_validate_localhost_url(""))
        self.assertFalse(_validate_localhost_url(None))

    @patch.dict(os.environ, {"ANION_OLLAMA_URL": "http://evil.com:11434"})
    def test_external_url_raises_security_error(self):
        """External base URL raises SecurityError on gateway construction."""
        # Need to reimport to pick up new env
        import importlib
        import anion_ollama
        importlib.reload(anion_ollama)

        with self.assertRaises(anion_ollama.SecurityError):
            anion_ollama.OllamaGateway()

        # Restore
        os.environ.pop("ANION_OLLAMA_URL", None)
        importlib.reload(anion_ollama)

    def test_input_sanitization_strips_nulls(self):
        """Null bytes are stripped from input."""
        result = sanitize_input("hello\x00world", 1000)
        self.assertNotIn("\x00", result)

    def test_fallback_output_is_data_only(self):
        """Fallback output is plain data, not executable."""
        output = deterministic_fallback_generate("run dangerous_command()")
        parsed = json.loads(output)
        self.assertEqual(parsed["status"], "fallback")
        # Output should not contain executable content
        self.assertNotIn("dangerous_command()", parsed.get("message", ""))


# ═══════════════════════════════════════════════════════════════════════════
# PART 9: Observability Tests
# ═══════════════════════════════════════════════════════════════════════════

class TestObservability(unittest.TestCase):
    """Tests for event emission with correct fields."""

    def setUp(self):
        self.logger = MockEventLogger()
        self.gw = make_gateway(self.logger)

    def tearDown(self):
        reset_gateway()

    @patch.object(OllamaGateway, '_do_generate')
    @patch.object(ModelManager, 'ensure_loaded', return_value=True)
    def test_inference_started_event(self, mock_load, mock_gen):
        """inference.started event is emitted with model_name and type."""
        mock_gen.return_value = InferenceResult(ok=True, output="ok", model="test", output_size=2)

        self.gw.generate("test", model="test")
        events = self.logger.get_events("inference.started")
        self.assertTrue(len(events) > 0)
        self.assertEqual(events[0]["metadata"]["model_name"], "test")
        self.assertEqual(events[0]["metadata"]["type"], "generate")

    @patch.object(OllamaGateway, '_do_generate')
    @patch.object(ModelManager, 'ensure_loaded', return_value=True)
    def test_inference_completed_event(self, mock_load, mock_gen):
        """inference.completed event includes latency_ms and output_size."""
        mock_gen.return_value = InferenceResult(ok=True, output="result", model="test", output_size=6)

        self.gw.generate("test", model="test")
        events = self.logger.get_events("inference.completed")
        self.assertTrue(len(events) > 0)
        self.assertIn("latency_ms", events[0]["metadata"])
        self.assertIn("output_size", events[0]["metadata"])

    @patch.object(OllamaGateway, '_do_embed')
    @patch.object(ModelManager, 'ensure_loaded', return_value=True)
    def test_embed_events_emitted(self, mock_load, mock_embed):
        """Embed calls emit inference.started and inference.completed."""
        mock_embed.return_value = InferenceResult(
            ok=True, vector=[1.0, 2.0], model="test", output_size=2,
        )

        self.gw.embed("test", model="test")
        self.assertTrue(self.logger.has_event("inference.started"))
        self.assertTrue(self.logger.has_event("inference.completed"))
        started = self.logger.get_events("inference.started")[0]
        self.assertEqual(started["metadata"]["type"], "embed")

    @patch.object(ModelManager, 'ensure_loaded', return_value=False)
    def test_fallback_event_includes_reason(self, mock_load):
        """model.fallback_used event includes reason field."""
        self.gw.generate("test")
        events = self.logger.get_events("model.fallback_used")
        self.assertTrue(len(events) > 0)
        metadata = events[0]["metadata"]
        self.assertIn("reason", metadata)
        self.assertIn("model_name", metadata)
        self.assertIn("type", metadata)
        self.assertIn("latency_ms", metadata)


# ═══════════════════════════════════════════════════════════════════════════
# PART 10: Stability Tests
# ═══════════════════════════════════════════════════════════════════════════

class TestStability(unittest.TestCase):
    """Tests for system stability under repeated failures."""

    def setUp(self):
        self.logger = MockEventLogger()
        self.gw = make_gateway(self.logger)

    def tearDown(self):
        reset_gateway()

    def test_repeated_failures_dont_crash(self):
        """10 consecutive failures don't crash the system."""
        with patch.object(self.gw._model_manager, 'ensure_loaded', return_value=False):
            for i in range(10):
                result = self.gw.generate(f"test prompt {i}", use_cache=False)
                self.assertTrue(result.ok)  # Fallback always works
                self.assertTrue(result.fallback_used)

    def test_repeated_embed_failures_dont_crash(self):
        """10 consecutive embed failures return valid fallback vectors."""
        with patch.object(self.gw._model_manager, 'ensure_loaded', return_value=False):
            for i in range(10):
                result = self.gw.embed(f"test text {i}", use_cache=False)
                self.assertTrue(result.ok)
                self.assertTrue(result.fallback_used)
                self.assertEqual(len(result.vector), FALLBACK_VECTOR_DIM)

    @patch.object(OllamaGateway, '_do_generate')
    @patch.object(ModelManager, 'ensure_loaded', return_value=True)
    def test_exception_in_generate_returns_fallback(self, mock_load, mock_gen):
        """Unexpected exception in generate returns fallback, not crash."""
        mock_gen.side_effect = RuntimeError("unexpected crash")

        result = self.gw.generate("test", model="test")
        self.assertTrue(result.ok)
        self.assertTrue(result.fallback_used)

    @patch.object(OllamaGateway, '_do_embed')
    @patch.object(ModelManager, 'ensure_loaded', return_value=True)
    def test_exception_in_embed_returns_fallback(self, mock_load, mock_embed):
        """Unexpected exception in embed returns fallback, not crash."""
        mock_embed.side_effect = RuntimeError("unexpected crash")

        result = self.gw.embed("test", model="test")
        self.assertTrue(result.ok)
        self.assertTrue(result.fallback_used)

    def test_empty_input_handled_gracefully(self):
        """Empty input returns error result, not crash."""
        result = self.gw.generate("")
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "empty_input_after_sanitization")

        result = self.gw.embed("")
        self.assertFalse(result.ok)

    def test_gateway_shutdown_is_clean(self):
        """shutdown() doesn't crash even if called multiple times."""
        self.gw.shutdown()
        self.gw.shutdown()  # Second call is a no-op


# ═══════════════════════════════════════════════════════════════════════════
# PART 11: Singleton / Module-Level Tests
# ═══════════════════════════════════════════════════════════════════════════

class TestSingleton(unittest.TestCase):
    """Tests for gateway singleton management."""

    def tearDown(self):
        reset_gateway()

    def test_get_gateway_returns_same_instance(self):
        """get_gateway() returns the same instance on repeated calls."""
        g1 = get_gateway()
        g2 = get_gateway()
        self.assertIs(g1, g2)

    def test_reset_clears_singleton(self):
        """reset_gateway() creates new instance on next call."""
        g1 = get_gateway()
        reset_gateway()
        g2 = get_gateway()
        self.assertIsNot(g1, g2)


# ═══════════════════════════════════════════════════════════════════════════
# PART 12: Resource Management Tests
# ═══════════════════════════════════════════════════════════════════════════

class TestResourceManagement(unittest.TestCase):
    """Tests for resource checks and backpressure."""

    def setUp(self):
        self.logger = MockEventLogger()
        self.gw = make_gateway(self.logger)

    def tearDown(self):
        reset_gateway()

    def test_check_system_resources_returns_dict(self):
        """check_system_resources returns a valid dict."""
        resources = self.gw.check_system_resources()
        self.assertIn("free_memory_mb", resources)
        self.assertIn("total_memory_mb", resources)
        self.assertIn("can_load_model", resources)
        self.assertIsInstance(resources["can_load_model"], bool)

    def test_model_error_count_tracked(self):
        """Error count is incremented on failures."""
        manager = ModelManager()
        manager._models["m"] = ModelInfo(name="m", state=ModelState.READY)
        manager.mark_failed("m", "error1")
        self.assertEqual(manager._models["m"].error_count, 1)
        manager.mark_failed("m", "error2")
        self.assertEqual(manager._models["m"].error_count, 2)


# ═══════════════════════════════════════════════════════════════════════════
# PART 13: Integration-style Tests (Mocked)
# ═══════════════════════════════════════════════════════════════════════════

class TestIntegration(unittest.TestCase):
    """Integration-style tests simulating full request lifecycle."""

    def setUp(self):
        self.logger = MockEventLogger()
        self.gw = make_gateway(self.logger)

    def tearDown(self):
        reset_gateway()

    @patch.object(OllamaGateway, '_do_generate')
    @patch.object(ModelManager, 'ensure_loaded', return_value=True)
    def test_full_generate_lifecycle(self, mock_load, mock_gen):
        """Full generate lifecycle: start → execute → complete → events."""
        mock_gen.return_value = InferenceResult(
            ok=True, output="Hello from LLM!", model="qwen2.5-coder:3b", output_size=15,
        )

        result = self.gw.generate(
            prompt="Say hello",
            model="qwen2.5-coder:3b",
            system_prompt="You are helpful",
        )

        self.assertTrue(result.ok)
        self.assertFalse(result.fallback_used)
        self.assertEqual(result.output, "Hello from LLM!")
        self.assertGreaterEqual(result.latency_ms, 0)
        self.assertEqual(result.input_size, len("Say hello"))

        # Events
        self.assertTrue(self.logger.has_event("inference.started"))
        self.assertTrue(self.logger.has_event("inference.completed"))

    @patch.object(OllamaGateway, '_do_embed')
    @patch.object(ModelManager, 'ensure_loaded', return_value=True)
    def test_full_embed_lifecycle(self, mock_load, mock_embed):
        """Full embed lifecycle: start → execute → complete → events."""
        test_vec = [0.1] * 64
        mock_embed.return_value = InferenceResult(
            ok=True, vector=test_vec, model="nomic-embed-text", output_size=64,
        )

        result = self.gw.embed("test document text", model="nomic-embed-text")

        self.assertTrue(result.ok)
        self.assertFalse(result.fallback_used)
        self.assertEqual(result.vector, test_vec)
        self.assertGreaterEqual(result.latency_ms, 0)

    @patch.object(ModelManager, 'ensure_loaded', return_value=False)
    def test_full_degraded_lifecycle(self, mock_load):
        """Full degraded lifecycle: model unavailable → fallback → events."""
        result = self.gw.generate("What is 2+2?")

        self.assertTrue(result.ok)
        self.assertTrue(result.fallback_used)

        # Verify deterministic output
        parsed = json.loads(result.output)
        self.assertEqual(parsed["source"], "deterministic")

        # Events
        self.assertTrue(self.logger.has_event("inference.started"))
        self.assertTrue(self.logger.has_event("model.fallback_used"))

    @patch.object(OllamaGateway, '_do_generate')
    @patch.object(ModelManager, 'ensure_loaded', return_value=True)
    def test_mixed_success_and_failure(self, mock_load, mock_gen):
        """System handles alternating successes and failures gracefully."""
        call_count = [0]

        def alternating(*args, **kwargs):
            call_count[0] += 1
            if call_count[0] % 2 == 0:
                return InferenceResult(ok=False, error="intermittent_error", model="test")
            return InferenceResult(ok=True, output="success", model="test", output_size=7)

        mock_gen.side_effect = alternating

        results = []
        for i in range(6):
            r = self.gw.generate(f"prompt {i}", model="test", use_cache=False)
            results.append(r)

        # All should return ok (either success or fallback)
        for r in results:
            self.assertTrue(r.ok)


if __name__ == "__main__":
    unittest.main(verbosity=2)
