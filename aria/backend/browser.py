"""Playwright-backed browsing for ARIA.

Used by the ``RESEARCH``, ``BROWSE``, and skill workflows. If Playwright isn't
installed or the browser can't launch (e.g. headless deps missing on a
freshly-cloned repo), we degrade gracefully to a stub message instead of
crashing.
"""
from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

from .config import Settings, get_settings

log = logging.getLogger("aria.browser")


@dataclass
class BrowserResult:
    ok: bool
    message: str
    data: Any = None

    def to_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "message": self.message, "data": self.data}


# Try once at import time so the failure is logged early.
try:
    from playwright.async_api import async_playwright  # type: ignore
    _PW_AVAILABLE = True
except Exception as err:  # pragma: no cover
    async_playwright = None  # type: ignore
    _PW_AVAILABLE = False
    _PW_IMPORT_ERROR = err
else:
    _PW_IMPORT_ERROR = None


class _SharedBrowser:
    """Lazily-initialised shared Playwright browser."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._pw: Any = None
        self._browser: Any = None

    async def get(self) -> Any:
        if not _PW_AVAILABLE:
            return None
        async with self._lock:
            if self._browser is not None:
                return self._browser
            try:
                self._pw = await async_playwright().start()
                self._browser = await self._pw.chromium.launch(headless=True)
            except Exception as err:
                log.warning("playwright launch failed: %s", err)
                self._browser = None
                self._pw = None
                return None
            return self._browser

    async def close(self) -> None:
        async with self._lock:
            try:
                if self._browser is not None:
                    await self._browser.close()
            finally:
                self._browser = None
            try:
                if self._pw is not None:
                    await self._pw.stop()
            finally:
                self._pw = None


_shared = _SharedBrowser()


async def shutdown_browser() -> None:
    await _shared.close()


def _unavailable() -> BrowserResult:
    detail = ""
    if not _PW_AVAILABLE:
        detail = f" Playwright import failed: {_PW_IMPORT_ERROR.__class__.__name__}."
    return BrowserResult(
        ok=False,
        message=(
            "Browsing is unavailable. Install Playwright and run "
            "`playwright install chromium`." + detail
        ),
    )


# ── public API ─────────────────────────────────────────────────────────────


async def search_web(query: str, limit: int = 5) -> BrowserResult:
    query = (query or "").strip()
    if not query:
        return BrowserResult(ok=False, message="Empty search query.")
    browser = await _shared.get()
    if browser is None:
        return _unavailable()
    url = f"https://duckduckgo.com/html/?q={quote_plus(query)}"
    try:
        ctx = await browser.new_context()
        page = await ctx.new_page()
        await page.goto(url, wait_until="domcontentloaded", timeout=20_000)
        anchors = await page.eval_on_selector_all(
            "a.result__a, a.result__url",
            "els => els.slice(0, 50).map(e => ({title: e.innerText, href: e.href}))",
        )
        await ctx.close()
    except Exception as err:
        log.warning("search_web error: %s", err)
        return BrowserResult(
            ok=False,
            message=f"Search failed: {err.__class__.__name__}.",
        )
    seen: set[str] = set()
    results: list[dict[str, str]] = []
    for item in anchors:
        href = (item.get("href") or "").strip()
        title = (item.get("title") or "").strip()
        if not href or href in seen:
            continue
        seen.add(href)
        results.append({"title": title or href, "url": href})
        if len(results) >= max(1, int(limit)):
            break
    return BrowserResult(
        ok=True,
        message=f"Found {len(results)} result(s) for \"{query}\".",
        data={"query": query, "results": results},
    )


async def visit_url(url: str) -> BrowserResult:
    url = (url or "").strip()
    if not url:
        return BrowserResult(ok=False, message="Empty URL.")
    browser = await _shared.get()
    if browser is None:
        return _unavailable()
    try:
        ctx = await browser.new_context()
        page = await ctx.new_page()
        await page.goto(url, wait_until="domcontentloaded", timeout=20_000)
        title = await page.title()
        body = await page.eval_on_selector(
            "body",
            "el => (el.innerText || '').slice(0, 4000)",
        )
        await ctx.close()
    except Exception as err:
        log.warning("visit_url error: %s", err)
        return BrowserResult(
            ok=False,
            message=f"Could not load {url}: {err.__class__.__name__}.",
        )
    return BrowserResult(
        ok=True,
        message=f"Loaded {url}.",
        data={"url": url, "title": title, "preview": body or ""},
    )


async def extract_text(url: str, max_chars: int = 8000) -> BrowserResult:
    res = await visit_url(url)
    if not res.ok or not res.data:
        return res
    body = (res.data.get("preview") or "")
    # The preview is already truncated; ensure we honour max_chars bound.
    if len(body) > max_chars:
        body = body[:max_chars]
    return BrowserResult(
        ok=True,
        message=f"Extracted {len(body)} char(s) from {url}.",
        data={
            "url": url,
            "title": res.data.get("title") or "",
            "text": _normalize_whitespace(body),
        },
    )


async def screenshot(url: str, out_dir: str | Path | None = None,
                     settings: Settings | None = None) -> BrowserResult:
    settings = settings or get_settings()
    url = (url or "").strip()
    if not url:
        return BrowserResult(ok=False, message="Empty URL.")
    browser = await _shared.get()
    if browser is None:
        return _unavailable()
    target_dir = Path(out_dir) if out_dir else (settings.database_abs().parent / "screenshots")
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        ctx = await browser.new_context()
        page = await ctx.new_page()
        await page.goto(url, wait_until="domcontentloaded", timeout=20_000)
        safe_name = re.sub(r"[^a-zA-Z0-9_-]+", "-", url)[:80] or "screenshot"
        path = target_dir / f"{safe_name}.png"
        await page.screenshot(path=str(path), full_page=False)
        await ctx.close()
    except Exception as err:
        log.warning("screenshot error: %s", err)
        return BrowserResult(
            ok=False,
            message=f"Could not screenshot {url}: {err.__class__.__name__}.",
        )
    return BrowserResult(
        ok=True,
        message=f"Saved screenshot of {url}.",
        data={"url": url, "path": str(path)},
    )


# ── helpers ────────────────────────────────────────────────────────────────


def _normalize_whitespace(text: str) -> str:
    if not text:
        return ""
    text = re.sub(r"\r\n", "\n", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()
