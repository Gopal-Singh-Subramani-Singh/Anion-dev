"""ARIA LLM client — Ollama Cloud (Gemma 4 31B by default).

Supports two modes:
- Native Ollama-style ``/api/chat`` (default).
- OpenAI-compatible ``/v1/chat/completions`` when ``USE_OPENAI_COMPAT=true``.

Both modes also support **streaming** via ``chat_stream()`` so callers can
emit text deltas to the user as they arrive (used by ARIA's voice loop for
streaming TTS / barge-in).

Notes:
- ``httpx`` is used for async I/O.
- API key is sent via ``Authorization: Bearer <key>``.
- We never log secrets — only request timings and status.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx

from .config import Settings, get_settings

log = logging.getLogger("aria.llm")
if not log.handlers:
    log.setLevel(logging.INFO)


_DEFAULT_TIMEOUT = httpx.Timeout(connect=10.0, read=120.0, write=30.0, pool=10.0)


class LLMError(RuntimeError):
    """Raised when the model cannot produce a reply."""


class OllamaCloudClient:
    """Thin async client around Ollama Cloud chat endpoints."""

    def __init__(self, settings: Settings | None = None,
                 client: httpx.AsyncClient | None = None) -> None:
        self.settings = settings or get_settings()
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(timeout=_DEFAULT_TIMEOUT)

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def __aenter__(self) -> OllamaCloudClient:
        return self

    async def __aexit__(self, *_exc: Any) -> None:
        await self.aclose()

    # ── public API ──────────────────────────────────────────────────────────

    async def chat(
        self,
        messages: list[dict[str, str]],
        temperature: float = 0.4,
        max_tokens: int = 350,
        retries: int = 2,
    ) -> str:
        """Send a chat completion request and return the assistant's text.

        Retries transient failures (5xx, network errors) with exponential backoff.
        """
        if not messages:
            raise LLMError("messages must not be empty")

        last_err: Exception | None = None
        for attempt in range(retries + 1):
            try:
                started = time.perf_counter()
                if self.settings.use_openai_compat:
                    text = await self._chat_openai(messages, temperature, max_tokens)
                else:
                    text = await self._chat_native(messages, temperature, max_tokens)
                elapsed_ms = int((time.perf_counter() - started) * 1000)
                log.info(
                    "llm chat ok provider=%s model=%s mode=%s ms=%d msgs=%d out_chars=%d",
                    self.settings.llm_provider,
                    self.settings.model_name,
                    "openai_compat" if self.settings.use_openai_compat else "native",
                    elapsed_ms,
                    len(messages),
                    len(text),
                )
                return text
            except (httpx.HTTPStatusError, httpx.HTTPError, LLMError) as err:
                last_err = err
                # Only retry on connection errors / 5xx, not on auth/4xx.
                if isinstance(err, httpx.HTTPStatusError):
                    code = err.response.status_code
                    if code < 500 or attempt >= retries:
                        break
                elif attempt >= retries:
                    break
                wait = 0.5 * (2 ** attempt)
                log.warning("llm chat retry attempt=%d wait=%.1fs err=%s",
                            attempt + 1, wait, err.__class__.__name__)
                await asyncio.sleep(wait)
        raise LLMError(f"chat failed: {last_err}") from last_err

    # ── streaming API ───────────────────────────────────────────────────────

    async def chat_stream(
        self,
        messages: list[dict[str, str]],
        temperature: float = 0.4,
        max_tokens: int = 350,
    ) -> AsyncIterator[str]:
        """Yield text deltas as the model produces them.

        Unlike :meth:`chat`, this does not retry — streaming retries are
        complicated (you'd need to replay the prefix) and the caller
        typically falls back to ``chat()`` if the stream fails.
        """
        if not messages:
            raise LLMError("messages must not be empty")
        started = time.perf_counter()
        total_chars = 0
        try:
            if self.settings.use_openai_compat:
                gen = self._chat_openai_stream(messages, temperature, max_tokens)
            else:
                gen = self._chat_native_stream(messages, temperature, max_tokens)
            async for piece in gen:
                if not piece:
                    continue
                total_chars += len(piece)
                yield piece
        finally:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            log.info(
                "llm chat_stream done provider=%s model=%s mode=%s ms=%d msgs=%d out_chars=%d",
                self.settings.llm_provider,
                self.settings.model_name,
                "openai_compat" if self.settings.use_openai_compat else "native",
                elapsed_ms,
                len(messages),
                total_chars,
            )

    async def _chat_native_stream(
        self,
        messages: list[dict[str, str]],
        temperature: float,
        max_tokens: int,
    ) -> AsyncIterator[str]:
        url = f"{self.settings.ollama_base_url.rstrip('/')}/api/chat"
        payload = {
            "model": self.settings.model_name,
            "messages": messages,
            "stream": True,
            "options": {
                "temperature": float(temperature),
                "num_predict": int(max_tokens),
            },
        }
        async with self._client.stream(
            "POST", url, json=payload, headers=self._headers()
        ) as resp:
            if resp.status_code >= 400:
                body = (await resp.aread()).decode("utf-8", errors="replace")[:512]
                log.error("llm stream native http_error status=%d body=%s",
                          resp.status_code, body.replace("\n", " "))
                raise LLMError(f"native stream returned {resp.status_code}: {body}")
            async for line in resp.aiter_lines():
                if not line:
                    continue
                line = line.strip()
                if not line:
                    continue
                try:
                    data = json.loads(line)
                except json.JSONDecodeError:
                    # Some Ollama servers occasionally emit blank lines; skip.
                    continue
                msg = data.get("message") or {}
                content = msg.get("content") or ""
                if content:
                    yield content
                if data.get("done"):
                    return

    async def _chat_openai_stream(
        self,
        messages: list[dict[str, str]],
        temperature: float,
        max_tokens: int,
    ) -> AsyncIterator[str]:
        url = f"{self.settings.openai_compat_base().rstrip('/')}/chat/completions"
        payload = {
            "model": self.settings.model_name,
            "messages": messages,
            "temperature": float(temperature),
            "max_tokens": int(max_tokens),
            "stream": True,
        }
        async with self._client.stream(
            "POST", url, json=payload, headers=self._headers()
        ) as resp:
            if resp.status_code >= 400:
                body = (await resp.aread()).decode("utf-8", errors="replace")[:512]
                log.error("llm stream openai http_error status=%d body=%s",
                          resp.status_code, body.replace("\n", " "))
                raise LLMError(
                    f"openai-compat stream returned {resp.status_code}: {body}"
                )
            async for line in resp.aiter_lines():
                if not line:
                    continue
                if line.startswith("data:"):
                    line = line[5:].strip()
                if not line:
                    continue
                if line == "[DONE]":
                    return
                try:
                    data = json.loads(line)
                except json.JSONDecodeError:
                    continue
                choices = data.get("choices") or []
                if not choices:
                    continue
                delta = (choices[0] or {}).get("delta") or {}
                content = delta.get("content") or ""
                if content:
                    yield content

    # ── native Ollama mode ──────────────────────────────────────────────────

    async def _chat_native(
        self,
        messages: list[dict[str, str]],
        temperature: float,
        max_tokens: int,
    ) -> str:
        url = f"{self.settings.ollama_base_url.rstrip('/')}/api/chat"
        payload = {
            "model": self.settings.model_name,
            "messages": messages,
            "stream": False,
            "options": {
                "temperature": float(temperature),
                "num_predict": int(max_tokens),
            },
        }
        resp = await self._client.post(url, json=payload, headers=self._headers())
        if resp.status_code >= 400:
            self._raise_for_response(resp, "native")
        data = resp.json()
        message = data.get("message") or {}
        text = (message.get("content") or "").strip()
        if not text:
            # Some Ollama deployments stream chunks even with stream=false; try
            # a couple of fallbacks before giving up.
            text = (data.get("response") or "").strip()
        if not text:
            raise LLMError(f"empty response from native endpoint: {data!r}")
        return text

    # ── OpenAI-compatible mode ──────────────────────────────────────────────

    async def _chat_openai(
        self,
        messages: list[dict[str, str]],
        temperature: float,
        max_tokens: int,
    ) -> str:
        url = f"{self.settings.openai_compat_base().rstrip('/')}/chat/completions"
        payload = {
            "model": self.settings.model_name,
            "messages": messages,
            "temperature": float(temperature),
            "max_tokens": int(max_tokens),
            "stream": False,
        }
        resp = await self._client.post(url, json=payload, headers=self._headers())
        if resp.status_code >= 400:
            self._raise_for_response(resp, "openai")
        data = resp.json()
        choices = data.get("choices") or []
        if not choices:
            raise LLMError(f"no choices in openai-compat response: {data!r}")
        message = (choices[0] or {}).get("message") or {}
        text = (message.get("content") or "").strip()
        if not text:
            raise LLMError("empty content in openai-compat response")
        return text

    # ── helpers ─────────────────────────────────────────────────────────────

    def _headers(self) -> dict[str, str]:
        h = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "ARIA/0.1 (+ollama-cloud)",
        }
        if self.settings.ollama_api_key:
            h["Authorization"] = f"Bearer {self.settings.ollama_api_key}"
        return h

    def _raise_for_response(self, resp: httpx.Response, mode: str) -> None:
        # Read body but truncate so logs don't explode.
        body = (resp.text or "")[:512]
        log.error("llm chat http_error mode=%s status=%d body=%s",
                  mode, resp.status_code, body.replace("\n", " "))
        # Use httpx exception so retry logic above can branch on status code.
        raise httpx.HTTPStatusError(
            f"{mode} chat returned {resp.status_code}: {body}",
            request=resp.request,
            response=resp,
        )


# ── module-level helper ─────────────────────────────────────────────────────


_client: OllamaCloudClient | None = None


def get_llm() -> OllamaCloudClient:
    """Return a process-wide LLM client. Created lazily."""
    global _client
    if _client is None:
        _client = OllamaCloudClient()
    return _client


async def shutdown_llm() -> None:
    global _client
    if _client is not None:
        try:
            await _client.aclose()
        finally:
            _client = None
