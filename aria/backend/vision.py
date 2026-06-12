"""ARIA vision pipeline.

When ARIA's LLM emits ``[ACTION:VISION_SCREEN] question``, the server
orchestrates a screen-capture round-trip with the connected client:

1. Server creates a :class:`PendingVisionRequest` and emits a
   ``vision_capture_request`` event over the WebSocket sender.
2. Frontend captures the screen via ``getDisplayMedia`` (browser shows
   the standard screen-share permission prompt), encodes the frame to
   base64, and sends ``{type:"vision_image", id, image_b64, mime_type}``.
3. Server resolves the pending request; the :class:`VisionRegistry`
   future yields the image bytes.
4. :func:`query_vision_model` calls the configured Ollama vision model
   with ``messages=[{role:user, content:question, images:[b64]}]`` and
   returns the textual response.

Privacy: the captured image is held only in memory long enough to issue
the model call; it is never persisted to disk by ARIA itself.
"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import httpx

from .config import Settings, get_settings

log = logging.getLogger("aria.vision")


# Match llm.py's defaults; vision endpoints can be slow.
_VISION_TIMEOUT = httpx.Timeout(connect=10.0, read=120.0, write=30.0, pool=10.0)


@dataclass
class PendingVisionRequest:
    """A capture request awaiting an image from the frontend."""

    id: str
    prompt: str
    created_at: float = field(default_factory=time.time)
    future: asyncio.Future[dict[str, Any]] = field(
        default_factory=lambda: asyncio.get_event_loop().create_future()
    )


class VisionRegistry:
    """Process-wide registry of pending vision requests."""

    def __init__(self) -> None:
        self._pending: dict[str, PendingVisionRequest] = {}
        self._lock = asyncio.Lock()

    async def create(self, prompt: str) -> PendingVisionRequest:
        async with self._lock:
            req_id = uuid.uuid4().hex[:12]
            req = PendingVisionRequest(id=req_id, prompt=prompt or "")
            self._pending[req_id] = req
            return req

    async def resolve(
        self, req_id: str, image_b64: str, mime_type: str = "image/png"
    ) -> bool:
        """Frontend delivered an image. Returns True if the request was open."""
        async with self._lock:
            req = self._pending.pop(req_id, None)
        if req is None or req.future.done():
            return False
        req.future.set_result({"image_b64": image_b64, "mime_type": mime_type})
        return True

    async def cancel(self, req_id: str, reason: str = "cancelled") -> None:
        async with self._lock:
            req = self._pending.pop(req_id, None)
        if req is not None and not req.future.done():
            req.future.set_exception(asyncio.CancelledError(reason))

    async def wait(
        self, req: PendingVisionRequest, timeout: float = 30.0
    ) -> dict[str, Any]:
        try:
            return await asyncio.wait_for(req.future, timeout=timeout)
        except asyncio.TimeoutError:
            await self.cancel(req.id, reason="timeout")
            raise


_registry: VisionRegistry | None = None


def get_vision_registry() -> VisionRegistry:
    global _registry
    if _registry is None:
        _registry = VisionRegistry()
    return _registry


# ── vision model call ──────────────────────────────────────────────────


async def query_vision_model(
    prompt: str,
    image_b64: str,
    settings: Settings | None = None,
    *,
    temperature: float = 0.3,
    max_tokens: int = 350,
) -> str:
    """Send (prompt, image) to the configured vision model and return text."""
    settings = settings or get_settings()
    model = (settings.vision_model or "").strip()
    if not model:
        raise RuntimeError("VISION_MODEL is not configured.")

    url = f"{settings.ollama_base_url.rstrip('/')}/api/chat"
    payload = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": (prompt or "Describe this screen.").strip(),
                "images": [image_b64],
            }
        ],
        "stream": False,
        "options": {
            "temperature": float(temperature),
            "num_predict": int(max_tokens),
        },
    }
    headers: dict[str, str] = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "ARIA/0.1 (+ollama-vision)",
    }
    if settings.ollama_api_key:
        headers["Authorization"] = f"Bearer {settings.ollama_api_key}"

    async with httpx.AsyncClient(timeout=_VISION_TIMEOUT) as client:
        resp = await client.post(url, json=payload, headers=headers)
        if resp.status_code >= 400:
            body = resp.text[:512]
            log.error("vision model http_error status=%d body=%s",
                      resp.status_code, body.replace("\n", " "))
            raise RuntimeError(
                f"vision model returned {resp.status_code}: {body}"
            )
        data = resp.json()
    msg = data.get("message") or {}
    text = (msg.get("content") or "").strip()
    if not text:
        raise RuntimeError("vision model returned empty content")
    return text
