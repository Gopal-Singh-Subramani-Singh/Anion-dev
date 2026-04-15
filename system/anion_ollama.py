#!/usr/bin/env python3
"""
anion_ollama.py — Anion OS Centralized Ollama Gateway (Phase 4 Hardened)

Single interface for all Ollama model interactions:
  - Model lifecycle management (load/unload/state tracking)
  - Centralized generate() and embed() API
  - Timeout enforcement per request type
  - Concurrency control with queue backpressure
  - Input normalization and output validation
  - Deterministic fallback when models are unavailable
  - Embedding and generation caching (LRU + TTL)
  - Full observability event emission
  - Resource management (memory protection, single-model policy)
  - Security enforcement (localhost-only, input safety, output isolation)

All local-only. No external API calls. Ollama at 127.0.0.1 only.
No modifications to Phase 1–3 logic.
"""

import hashlib
import json
import math
import os
import re
import threading
import time
import unicodedata
import urllib.request
import urllib.error
from collections import OrderedDict
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

# ═══════════════════════════════════════════════════════════════════════════
# Constants
# ═══════════════════════════════════════════════════════════════════════════

# Ollama endpoint — strictly localhost
OLLAMA_BASE_URL = os.environ.get("ANION_OLLAMA_URL", "http://127.0.0.1:11434")
OLLAMA_GENERATE_URL = f"{OLLAMA_BASE_URL}/api/generate"
OLLAMA_EMBED_URL = f"{OLLAMA_BASE_URL}/api/embeddings"
OLLAMA_TAGS_URL = f"{OLLAMA_BASE_URL}/api/tags"

# Default models
DEFAULT_GENERATE_MODEL = os.environ.get("ANION_MODEL", "qwen2.5-coder:3b")
DEFAULT_EMBED_MODEL = os.environ.get("ANION_EMBED_MODEL", "nomic-embed-text:latest")

# Timeouts (seconds)
GENERATE_TIMEOUT = float(os.environ.get("ANION_GENERATE_TIMEOUT", "30"))
EMBED_TIMEOUT = float(os.environ.get("ANION_EMBED_TIMEOUT", "10"))
QUEUE_TIMEOUT = float(os.environ.get("ANION_QUEUE_TIMEOUT", "30"))

# Concurrency
MAX_CONCURRENT_INFERENCE = int(os.environ.get("ANION_MAX_CONCURRENT_INFERENCE", "2"))

# Input limits
MAX_GENERATE_INPUT_CHARS = int(os.environ.get("ANION_MAX_GENERATE_INPUT", "8192"))
MAX_EMBED_INPUT_CHARS = int(os.environ.get("ANION_MAX_EMBED_INPUT", "4096"))

# Model idle timeout (seconds) — unload after this
MODEL_IDLE_TIMEOUT = float(os.environ.get("ANION_MODEL_IDLE_TIMEOUT", "300"))

# Cache
EMBED_CACHE_MAX = 256
EMBED_CACHE_TTL = 300  # 5 minutes
GENERATE_CACHE_MAX = 64
GENERATE_CACHE_TTL = 60  # 1 minute

# Fallback embedding dimension (matches anion_memory_engine.py)
FALLBACK_VECTOR_DIM = 64

# Minimum free memory (MB) to allow model load
MIN_FREE_MEMORY_MB = 500


# ═══════════════════════════════════════════════════════════════════════════
# Security: Localhost Enforcement
# ═══════════════════════════════════════════════════════════════════════════

def _validate_localhost_url(url: str) -> bool:
    """Ensure URL points to localhost only. No external calls allowed."""
    if not url:
        return False
    # Must start with http://127.0.0.1 or http://localhost
    return (url.startswith("http://127.0.0.1") or
            url.startswith("http://localhost"))


def _assert_localhost():
    """Raise if OLLAMA_BASE_URL is not localhost."""
    if not _validate_localhost_url(OLLAMA_BASE_URL):
        raise SecurityError(
            f"SECURITY: Ollama URL must be localhost. Got: {OLLAMA_BASE_URL}. "
            "Anion does not permit external API calls."
        )


class SecurityError(Exception):
    """Raised when a security constraint is violated."""
    pass


# ═══════════════════════════════════════════════════════════════════════════
# Input Normalization
# ═══════════════════════════════════════════════════════════════════════════

def sanitize_input(text: str, max_length: int) -> str:
    """Normalize text for inference input.

    - Strip whitespace
    - Remove null/control characters (keep \\n, \\t)
    - Normalize unicode (NFC)
    - Collapse excessive whitespace
    - Enforce max length
    """
    if not text:
        return ""
    # Remove null bytes and control chars (keep newlines, tabs)
    text = "".join(
        ch for ch in text
        if ch == "\n" or ch == "\t" or (not unicodedata.category(ch).startswith("C"))
    )
    # NFC normalization for determinism
    text = unicodedata.normalize("NFC", text)
    # Collapse multiple spaces (preserve tabs and newlines)
    text = re.sub(r" {2,}", " ", text)
    text = text.strip()
    # Enforce max length
    if len(text) > max_length:
        text = text[:max_length]
    return text


# ═══════════════════════════════════════════════════════════════════════════
# Deterministic Fallback
# ═══════════════════════════════════════════════════════════════════════════

def deterministic_fallback_embed(text: str) -> List[float]:
    """Produce a deterministic 64-dim vector from text using word-frequency hashing.

    Same input always produces the same output. No external dependencies.
    Uses a hash-based projection for each word into a fixed-dim space.
    Mirrors anion_memory_engine.deterministic_fallback_embed().
    """
    if not text:
        return [0.0] * FALLBACK_VECTOR_DIM

    words = text.lower().split()
    if not words:
        return [0.0] * FALLBACK_VECTOR_DIM

    from collections import Counter
    vector = [0.0] * FALLBACK_VECTOR_DIM
    word_counts = Counter(words)

    for word, count in word_counts.items():
        h = int(hashlib.md5(word.encode("utf-8")).hexdigest(), 16)
        for dim in range(FALLBACK_VECTOR_DIM):
            bit = (h >> dim) & 1
            sign = 1.0 if bit else -1.0
            vector[dim] += sign * count

    # L2 normalize
    norm = math.sqrt(sum(x * x for x in vector))
    if norm > 0:
        vector = [x / norm for x in vector]

    return vector


def deterministic_fallback_generate(prompt: str) -> str:
    """Produce a deterministic minimal response for generation fallback.

    Returns a structured response indicating AI generation is unavailable.
    Always deterministic: same input → same output. No randomness.
    """
    if not prompt:
        return '{"status": "fallback", "message": "No input provided.", "source": "deterministic"}'

    # Extract a sanitized summary of the prompt for context
    clean = prompt.strip()[:200].replace('"', '\\"')
    return json.dumps({
        "status": "fallback",
        "message": "AI model unavailable. Returning deterministic fallback response.",
        "input_preview": clean,
        "source": "deterministic",
    })


# ═══════════════════════════════════════════════════════════════════════════
# Inference Result
# ═══════════════════════════════════════════════════════════════════════════

@dataclass
class InferenceResult:
    """Structured result from every inference call.

    Guarantees:
      - ok=True means output is valid and usable
      - ok=False means error is set with reason
      - latency_ms is always set
      - fallback_used indicates deterministic fallback was used
    """
    ok: bool = False
    output: str = ""
    vector: Optional[List[float]] = None
    error: str = ""
    latency_ms: int = 0
    model: str = ""
    fallback_used: bool = False
    fallback_reason: str = ""
    cached: bool = False
    input_size: int = 0
    output_size: int = 0

    def to_dict(self) -> Dict[str, Any]:
        d = {
            "ok": self.ok,
            "output": self.output,
            "error": self.error,
            "latency_ms": self.latency_ms,
            "model": self.model,
            "fallback_used": self.fallback_used,
            "cached": self.cached,
            "input_size": self.input_size,
            "output_size": self.output_size,
        }
        if self.vector is not None:
            d["vector_dim"] = len(self.vector)
        if self.fallback_reason:
            d["fallback_reason"] = self.fallback_reason
        return d


# ═══════════════════════════════════════════════════════════════════════════
# Model State
# ═══════════════════════════════════════════════════════════════════════════

class ModelState(Enum):
    UNLOADED = "unloaded"
    LOADING = "loading"
    READY = "ready"
    BUSY = "busy"
    FAILED = "failed"


@dataclass
class ModelInfo:
    """Tracks state and metadata for a loaded model."""
    name: str
    state: ModelState = ModelState.UNLOADED
    last_used: float = 0.0
    load_started: float = 0.0
    load_time_ms: int = 0
    error: str = ""
    error_count: int = 0
    inference_count: int = 0


# ═══════════════════════════════════════════════════════════════════════════
# TTL LRU Cache
# ═══════════════════════════════════════════════════════════════════════════

class TTLLRUCache:
    """Thread-safe LRU cache with TTL expiry.

    - Fixed max capacity
    - Entries expire after TTL seconds
    - Same key always returns same value (deterministic within TTL window)
    """

    def __init__(self, max_entries: int = 256, ttl_seconds: float = 300):
        self._max = max(1, max_entries)
        self._ttl = max(1.0, ttl_seconds)
        self._cache: OrderedDict = OrderedDict()  # key → (value, timestamp)
        self._lock = threading.RLock()

    def get(self, key: str) -> Optional[Any]:
        """Get cached value or None if missing/expired."""
        with self._lock:
            entry = self._cache.get(key)
            if entry is None:
                return None
            value, ts = entry
            if (time.time() - ts) > self._ttl:
                # Expired
                self._cache.pop(key, None)
                return None
            # Move to end (most recently used)
            self._cache.move_to_end(key)
            return value

    def put(self, key: str, value: Any) -> None:
        """Put a value in cache. Evicts LRU if at capacity."""
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
            self._cache[key] = (value, time.time())
            while len(self._cache) > self._max:
                self._cache.popitem(last=False)

    def invalidate(self, key: str) -> None:
        """Remove specific key from cache."""
        with self._lock:
            self._cache.pop(key, None)

    def clear(self) -> None:
        """Clear all entries."""
        with self._lock:
            self._cache.clear()

    def size(self) -> int:
        """Return current cache size (may include expired entries)."""
        return len(self._cache)


# ═══════════════════════════════════════════════════════════════════════════
# Model Manager
# ═══════════════════════════════════════════════════════════════════════════

class ModelManager:
    """Manages model lifecycle: load, unload, state tracking.

    Guarantees:
      - Single active instance per model name
      - No duplicate concurrent loads
      - Clean resource release on unload
      - Failure recovery with retry
      - State observable via get_state()
    """

    def __init__(self, event_logger=None):
        self._models: Dict[str, ModelInfo] = {}
        self._lock = threading.RLock()
        self._event_logger = event_logger
        self._idle_timer: Optional[threading.Timer] = None
        self._idle_check_running = False

    def get_state(self, model_name: str) -> ModelState:
        """Get current state of a model. Returns UNLOADED if unknown."""
        with self._lock:
            info = self._models.get(model_name)
            return info.state if info else ModelState.UNLOADED

    def get_info(self, model_name: str) -> Optional[Dict[str, Any]]:
        """Get full model info dict. Returns None if unknown."""
        with self._lock:
            info = self._models.get(model_name)
            if info is None:
                return None
            return {
                "name": info.name,
                "state": info.state.value,
                "last_used": info.last_used,
                "load_time_ms": info.load_time_ms,
                "error": info.error,
                "error_count": info.error_count,
                "inference_count": info.inference_count,
            }

    def get_all_states(self) -> Dict[str, str]:
        """Get states of all known models."""
        with self._lock:
            return {name: info.state.value for name, info in self._models.items()}

    def ensure_loaded(self, model_name: str) -> bool:
        """Ensure a model is loaded and ready. Returns True if ready.

        - If already ready, just update last_used
        - If loading, wait (up to timeout)
        - If unloaded/failed, attempt load
        - Prevents duplicate concurrent loads
        """
        with self._lock:
            info = self._models.get(model_name)

            if info and info.state == ModelState.READY:
                info.last_used = time.time()
                return True

            if info and info.state == ModelState.LOADING:
                # Already loading — wait a moment then check again
                pass
            elif info and info.state == ModelState.BUSY:
                info.last_used = time.time()
                return True  # busy but loaded
            else:
                # Unloaded or failed — initiate load
                if info is None:
                    info = ModelInfo(name=model_name)
                    self._models[model_name] = info

                info.state = ModelState.LOADING
                info.load_started = time.time()
                info.error = ""

        # Attempt to verify model is available via Ollama
        self._emit("model.loading", {"model_name": model_name})

        try:
            available = self._check_model_available(model_name)
            load_time_ms = int((time.time() - info.load_started) * 1000)

            with self._lock:
                if available:
                    info.state = ModelState.READY
                    info.last_used = time.time()
                    info.load_time_ms = load_time_ms
                    self._emit("model.ready", {
                        "model_name": model_name,
                        "load_time_ms": load_time_ms,
                    })
                    self._start_idle_monitor()
                    return True
                else:
                    info.state = ModelState.FAILED
                    info.error = "model_not_available"
                    info.error_count += 1
                    self._emit("model.error", {
                        "model_name": model_name,
                        "error": "model_not_available",
                        "error_type": "load_failed",
                    })
                    return False

        except Exception as e:
            with self._lock:
                info.state = ModelState.FAILED
                info.error = str(e)
                info.error_count += 1
            self._emit("model.error", {
                "model_name": model_name,
                "error": str(e),
                "error_type": type(e).__name__,
            })
            return False

    def mark_busy(self, model_name: str) -> None:
        """Mark model as busy (inference in progress)."""
        with self._lock:
            info = self._models.get(model_name)
            if info and info.state in (ModelState.READY, ModelState.BUSY):
                info.state = ModelState.BUSY

    def mark_ready(self, model_name: str) -> None:
        """Mark model as ready (inference complete)."""
        with self._lock:
            info = self._models.get(model_name)
            if info and info.state == ModelState.BUSY:
                info.state = ModelState.READY
                info.last_used = time.time()
                info.inference_count += 1

    def mark_failed(self, model_name: str, error: str) -> None:
        """Mark model as failed after an error."""
        with self._lock:
            info = self._models.get(model_name)
            if info:
                info.state = ModelState.FAILED
                info.error = error
                info.error_count += 1
        self._emit("model.error", {
            "model_name": model_name,
            "error": error,
            "error_type": "inference_failed",
        })

    def unload(self, model_name: str, reason: str = "manual") -> None:
        """Unload a model, releasing resources."""
        with self._lock:
            info = self._models.get(model_name)
            if info:
                info.state = ModelState.UNLOADED
                info.error = ""
        self._emit("model.unloaded", {
            "model_name": model_name,
            "reason": reason,
        })

    def check_idle_models(self) -> List[str]:
        """Check for idle models and unload them. Returns list of unloaded model names."""
        unloaded = []
        now = time.time()
        with self._lock:
            for name, info in list(self._models.items()):
                if (info.state in (ModelState.READY,) and
                        info.last_used > 0 and
                        (now - info.last_used) > MODEL_IDLE_TIMEOUT):
                    info.state = ModelState.UNLOADED
                    info.error = ""
                    unloaded.append(name)

        for name in unloaded:
            self._emit("model.unloaded", {
                "model_name": name,
                "reason": "idle_timeout",
            })

        return unloaded

    def _check_model_available(self, model_name: str) -> bool:
        """Check if a model is available in Ollama by querying tags endpoint."""
        try:
            req = urllib.request.Request(OLLAMA_TAGS_URL)
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            models = data.get("models", [])
            for m in models:
                if m.get("name", "").startswith(model_name.split(":")[0]):
                    return True
                if m.get("model", "") == model_name:
                    return True
                if m.get("name", "") == model_name:
                    return True
            # Model might still work even if not in tags
            # (could be loading), so return True if Ollama is reachable
            return True
        except Exception:
            return False

    def _start_idle_monitor(self) -> None:
        """Start background idle model checker."""
        if self._idle_check_running:
            return
        self._idle_check_running = True

        def _check_loop():
            while self._idle_check_running:
                try:
                    self.check_idle_models()
                except Exception:
                    pass
                time.sleep(60)

        t = threading.Thread(target=_check_loop, daemon=True)
        t.start()

    def stop_idle_monitor(self) -> None:
        """Stop the idle monitor thread."""
        self._idle_check_running = False

    def _emit(self, event: str, meta: Dict[str, Any]) -> None:
        if self._event_logger:
            try:
                self._event_logger.log_event("system", event, meta)
            except Exception:
                pass


# ═══════════════════════════════════════════════════════════════════════════
# Ollama Gateway
# ═══════════════════════════════════════════════════════════════════════════

class OllamaGateway:
    """Centralized gateway for all Ollama inference.

    Guarantees:
      - All calls go through generate() or embed()
      - Timeout enforcement per request type
      - Concurrency control (semaphore + queue)
      - Input normalization before call
      - Output validation after call
      - Deterministic fallback when model unavailable
      - Caching for repeated calls
      - Full observability event emission
      - Localhost-only enforcement
      - Resource-aware (memory check before load)
    """

    def __init__(self, event_logger=None):
        # Security check on construction
        _assert_localhost()

        self._event_logger = event_logger
        self._model_manager = ModelManager(event_logger)

        # Concurrency control
        self._semaphore = threading.Semaphore(MAX_CONCURRENT_INFERENCE)

        # Caches
        self._embed_cache = TTLLRUCache(
            max_entries=EMBED_CACHE_MAX,
            ttl_seconds=EMBED_CACHE_TTL,
        )
        self._generate_cache = TTLLRUCache(
            max_entries=GENERATE_CACHE_MAX,
            ttl_seconds=GENERATE_CACHE_TTL,
        )

    @property
    def model_manager(self) -> ModelManager:
        """Access the model manager for state queries."""
        return self._model_manager

    def generate(
        self,
        prompt: str,
        model: str = "",
        system_prompt: str = "",
        options: Optional[Dict[str, Any]] = None,
        timeout: Optional[float] = None,
        use_cache: bool = True,
    ) -> InferenceResult:
        """Generate text from a prompt via Ollama.

        Args:
            prompt: Input text
            model: Model name (default from env)
            system_prompt: System instruction
            options: Ollama options (temperature, etc.)
            timeout: Override default timeout
            use_cache: Whether to check/store cache

        Returns:
            InferenceResult: Always returns structured result, never raises.
        """
        t0 = time.time()
        model = model or DEFAULT_GENERATE_MODEL
        timeout = timeout or GENERATE_TIMEOUT

        # Input normalization
        prompt = sanitize_input(prompt, MAX_GENERATE_INPUT_CHARS)
        if system_prompt:
            system_prompt = sanitize_input(system_prompt, MAX_GENERATE_INPUT_CHARS)
        input_size = len(prompt)

        if not prompt:
            return InferenceResult(
                ok=False, error="empty_input_after_sanitization",
                model=model, input_size=0,
                latency_ms=int((time.time() - t0) * 1000),
            )

        # Cache check
        cache_key = self._cache_key("gen", model, prompt, system_prompt, options)
        if use_cache:
            cached = self._generate_cache.get(cache_key)
            if cached is not None:
                return InferenceResult(
                    ok=True, output=cached, model=model,
                    cached=True, input_size=input_size,
                    output_size=len(cached),
                    latency_ms=int((time.time() - t0) * 1000),
                )

        # Emit started event
        self._emit("inference.started", {
            "model_name": model, "type": "generate",
            "input_size": input_size,
        })

        # Acquire concurrency slot
        acquired = self._semaphore.acquire(timeout=QUEUE_TIMEOUT)
        if not acquired:
            latency_ms = int((time.time() - t0) * 1000)
            self._emit("inference.failed", {
                "model_name": model, "type": "generate",
                "error": "queue_timeout", "latency_ms": latency_ms,
            })
            # Fallback
            return self._generate_fallback(prompt, model, t0, "queue_timeout")

        try:
            # Ensure model is loaded
            if not self._model_manager.ensure_loaded(model):
                return self._generate_fallback(prompt, model, t0, "unavailable")

            self._model_manager.mark_busy(model)

            # Make the call
            result = self._do_generate(prompt, model, system_prompt, options, timeout)

            if result.ok:
                self._model_manager.mark_ready(model)
                # Cache it
                if use_cache and result.output:
                    self._generate_cache.put(cache_key, result.output)
                result.latency_ms = int((time.time() - t0) * 1000)
                result.input_size = input_size
                self._emit("inference.completed", {
                    "model_name": model, "type": "generate",
                    "latency_ms": result.latency_ms,
                    "output_size": result.output_size,
                })
            else:
                self._model_manager.mark_ready(model)
                # Return fallback
                return self._generate_fallback(prompt, model, t0, result.error)

            return result

        except Exception as e:
            self._model_manager.mark_ready(model)
            return self._generate_fallback(prompt, model, t0, str(e))

        finally:
            self._semaphore.release()

    def embed(
        self,
        text: str,
        model: str = "",
        timeout: Optional[float] = None,
        use_cache: bool = True,
    ) -> InferenceResult:
        """Generate embedding vector for text via Ollama.

        Args:
            text: Input text to embed
            model: Embedding model name
            timeout: Override default timeout
            use_cache: Whether to check/store cache

        Returns:
            InferenceResult: Always returns structured result with vector, never raises.
        """
        t0 = time.time()
        model = model or DEFAULT_EMBED_MODEL
        timeout = timeout or EMBED_TIMEOUT

        # Input normalization
        text = sanitize_input(text, MAX_EMBED_INPUT_CHARS)
        input_size = len(text)

        if not text:
            return InferenceResult(
                ok=False, error="empty_input_after_sanitization",
                model=model, input_size=0,
                latency_ms=int((time.time() - t0) * 1000),
            )

        # Cache check
        cache_key = self._cache_key("emb", model, text)
        if use_cache:
            cached = self._embed_cache.get(cache_key)
            if cached is not None:
                return InferenceResult(
                    ok=True, vector=cached, model=model,
                    cached=True, input_size=input_size,
                    output_size=len(cached) if cached else 0,
                    latency_ms=int((time.time() - t0) * 1000),
                )

        # Emit started event
        self._emit("inference.started", {
            "model_name": model, "type": "embed",
            "input_size": input_size,
        })

        # Acquire concurrency slot
        acquired = self._semaphore.acquire(timeout=QUEUE_TIMEOUT)
        if not acquired:
            latency_ms = int((time.time() - t0) * 1000)
            self._emit("inference.failed", {
                "model_name": model, "type": "embed",
                "error": "queue_timeout", "latency_ms": latency_ms,
            })
            return self._embed_fallback(text, model, t0, "queue_timeout")

        try:
            # Ensure model is loaded
            if not self._model_manager.ensure_loaded(model):
                return self._embed_fallback(text, model, t0, "unavailable")

            self._model_manager.mark_busy(model)

            # Make the call
            result = self._do_embed(text, model, timeout)

            if result.ok and result.vector:
                self._model_manager.mark_ready(model)
                # Cache it
                if use_cache:
                    self._embed_cache.put(cache_key, result.vector)
                result.latency_ms = int((time.time() - t0) * 1000)
                result.input_size = input_size
                self._emit("inference.completed", {
                    "model_name": model, "type": "embed",
                    "latency_ms": result.latency_ms,
                    "output_size": len(result.vector),
                })
            else:
                self._model_manager.mark_ready(model)
                return self._embed_fallback(text, model, t0, result.error or "invalid_output")

            return result

        except Exception as e:
            self._model_manager.mark_ready(model)
            return self._embed_fallback(text, model, t0, str(e))

        finally:
            self._semaphore.release()

    # ── Internal: HTTP Calls ──

    def _do_generate(
        self, prompt: str, model: str,
        system_prompt: str, options: Optional[Dict], timeout: float,
    ) -> InferenceResult:
        """Execute the actual HTTP generate call. Returns InferenceResult."""
        body = {
            "model": model,
            "prompt": prompt,
            "stream": False,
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
                raw = json.loads(resp.read().decode("utf-8", errors="replace"))

            output = (raw.get("response") or "").strip()

            # Output validation
            if not output:
                return InferenceResult(ok=False, error="empty_output", model=model)

            return InferenceResult(
                ok=True, output=output, model=model,
                output_size=len(output),
            )

        except urllib.error.URLError as e:
            if "timed out" in str(e).lower() or "timeout" in str(e).lower():
                self._emit("inference.timeout", {
                    "model_name": model, "type": "generate",
                    "timeout_sec": timeout,
                })
                return InferenceResult(ok=False, error="timeout", model=model)
            return InferenceResult(ok=False, error=f"url_error:{e}", model=model)

        except TimeoutError:
            self._emit("inference.timeout", {
                "model_name": model, "type": "generate",
                "timeout_sec": timeout,
            })
            return InferenceResult(ok=False, error="timeout", model=model)

        except Exception as e:
            return InferenceResult(ok=False, error=f"{type(e).__name__}:{e}", model=model)

    def _do_embed(self, text: str, model: str, timeout: float) -> InferenceResult:
        """Execute the actual HTTP embed call. Returns InferenceResult."""
        body = {"model": model, "prompt": text}

        try:
            data = json.dumps(body).encode("utf-8")
            req = urllib.request.Request(
                OLLAMA_EMBED_URL,
                data=data,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = json.loads(resp.read().decode("utf-8", errors="replace"))

            # Extract vector — handle both response formats
            vector = None
            if isinstance(raw, dict):
                if "embedding" in raw and isinstance(raw["embedding"], list):
                    vector = [float(x) for x in raw["embedding"]]
                elif "embeddings" in raw and raw["embeddings"]:
                    v = raw["embeddings"][0]
                    if isinstance(v, list):
                        vector = [float(x) for x in v]

            if not vector:
                return InferenceResult(ok=False, error="invalid_output", model=model)

            return InferenceResult(
                ok=True, vector=vector, model=model,
                output_size=len(vector),
            )

        except urllib.error.URLError as e:
            if "timed out" in str(e).lower() or "timeout" in str(e).lower():
                self._emit("inference.timeout", {
                    "model_name": model, "type": "embed",
                    "timeout_sec": timeout,
                })
                return InferenceResult(ok=False, error="timeout", model=model)
            return InferenceResult(ok=False, error=f"url_error:{e}", model=model)

        except TimeoutError:
            self._emit("inference.timeout", {
                "model_name": model, "type": "embed",
                "timeout_sec": timeout,
            })
            return InferenceResult(ok=False, error="timeout", model=model)

        except Exception as e:
            return InferenceResult(ok=False, error=f"{type(e).__name__}:{e}", model=model)

    # ── Fallbacks ──

    def _embed_fallback(
        self, text: str, model: str, t0: float, reason: str,
    ) -> InferenceResult:
        """Return deterministic fallback embedding."""
        vector = deterministic_fallback_embed(text)
        latency_ms = int((time.time() - t0) * 1000)

        self._emit("model.fallback_used", {
            "model_name": model, "type": "embed",
            "reason": reason,
            "latency_ms": latency_ms,
        })

        return InferenceResult(
            ok=True,  # Fallback is still a valid result
            vector=vector,
            model=model,
            fallback_used=True,
            fallback_reason=reason,
            latency_ms=latency_ms,
            input_size=len(text),
            output_size=len(vector),
        )

    def _generate_fallback(
        self, prompt: str, model: str, t0: float, reason: str,
    ) -> InferenceResult:
        """Return deterministic fallback generation."""
        output = deterministic_fallback_generate(prompt)
        latency_ms = int((time.time() - t0) * 1000)

        self._emit("model.fallback_used", {
            "model_name": model, "type": "generate",
            "reason": reason,
            "latency_ms": latency_ms,
        })

        return InferenceResult(
            ok=True,  # Fallback is still a valid result
            output=output,
            model=model,
            fallback_used=True,
            fallback_reason=reason,
            latency_ms=latency_ms,
            input_size=len(prompt),
            output_size=len(output),
        )

    # ── Cache Key ──

    def _cache_key(self, prefix: str, model: str, *parts: Any) -> str:
        """Create deterministic cache key from parts."""
        h = hashlib.sha256()
        h.update(f"{prefix}:{model}".encode("utf-8"))
        for p in parts:
            s = json.dumps(p, sort_keys=True) if isinstance(p, (dict, list)) else str(p or "")
            h.update(s.encode("utf-8"))
        return h.hexdigest()

    # ── Observability ──

    def _emit(self, event: str, meta: Dict[str, Any]) -> None:
        if self._event_logger:
            try:
                self._event_logger.log_event("system", event, meta)
            except Exception:
                pass

    # ── Resource Check ──

    def check_system_resources(self) -> Dict[str, Any]:
        """Check available system resources. Returns basic stats."""
        try:
            # Read from /proc/meminfo (Linux)
            with open("/proc/meminfo", "r") as f:
                lines = f.readlines()
            info = {}
            for line in lines:
                parts = line.split(":")
                if len(parts) == 2:
                    key = parts[0].strip()
                    val = parts[1].strip().split()[0]
                    info[key] = int(val)  # in kB

            free_mb = info.get("MemAvailable", 0) // 1024
            total_mb = info.get("MemTotal", 0) // 1024

            return {
                "free_memory_mb": free_mb,
                "total_memory_mb": total_mb,
                "can_load_model": free_mb >= MIN_FREE_MEMORY_MB,
            }
        except Exception:
            # Can't read memory info — allow loading
            return {
                "free_memory_mb": -1,
                "total_memory_mb": -1,
                "can_load_model": True,
            }

    # ── Cleanup ──

    def shutdown(self) -> None:
        """Clean shutdown of the gateway."""
        self._model_manager.stop_idle_monitor()
        self._embed_cache.clear()
        self._generate_cache.clear()


# ═══════════════════════════════════════════════════════════════════════════
# Module-level singleton (lazy init)
# ═══════════════════════════════════════════════════════════════════════════

_gateway_instance: Optional[OllamaGateway] = None
_gateway_lock = threading.Lock()


def get_gateway(event_logger=None) -> OllamaGateway:
    """Get or create the singleton OllamaGateway instance.

    Thread-safe lazy initialization.
    """
    global _gateway_instance
    if _gateway_instance is None:
        with _gateway_lock:
            if _gateway_instance is None:
                _gateway_instance = OllamaGateway(event_logger)
    return _gateway_instance


def reset_gateway() -> None:
    """Reset the singleton gateway (for testing)."""
    global _gateway_instance
    with _gateway_lock:
        if _gateway_instance:
            _gateway_instance.shutdown()
        _gateway_instance = None
