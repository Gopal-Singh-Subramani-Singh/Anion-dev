#!/usr/bin/env python3
"""
assistant/browser_actions.py — Phase ARIA-ACTION: Browser actions

Safe wrappers around opening URLs, web searches, and known sites. Risky
actions (clicks, form submission, downloads, account/payment ops) are
returned as approval plans, never executed directly here.

Public API
----------
BrowserActionEngine.open_url(url) -> dict
BrowserActionEngine.search_web(query, engine="duckduckgo") -> dict
BrowserActionEngine.open_site(site_name) -> dict
BrowserActionEngine.summarize_current_page(context) -> dict
BrowserActionEngine.is_safe_url(url) -> bool
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)


_KNOWN_SITES: dict[str, str] = {
    "github": "https://github.com",
    "youtube": "https://youtube.com",
    "google": "https://www.google.com",
    "duckduckgo": "https://duckduckgo.com",
    "stackoverflow": "https://stackoverflow.com",
    "stack overflow": "https://stackoverflow.com",
    "hacker news": "https://news.ycombinator.com",
    "hn": "https://news.ycombinator.com",
    "wikipedia": "https://en.wikipedia.org",
    "reddit": "https://reddit.com",
    "twitter": "https://twitter.com",
    "x": "https://x.com",
    "openai": "https://openai.com",
    "huggingface": "https://huggingface.co",
    "hugging face": "https://huggingface.co",
    "anthropic": "https://www.anthropic.com",
    "ollama": "https://ollama.com",
    "model hub": "https://huggingface.co/models",
}

# Risky URL fragments that require approval rather than direct open
_RISKY_FRAGMENTS = (
    "/checkout",
    "/payment",
    "/billing",
    "/admin",
    "/delete",
    "/logout",
    "/signout",
    "/transfer",
    "/withdraw",
)

_SEARCH_URLS = {
    "duckduckgo": "https://duckduckgo.com/?q={q}",
    "google": "https://www.google.com/search?q={q}",
    "bing": "https://www.bing.com/search?q={q}",
}


class BrowserActionEngine:
    def __init__(self, opener: Callable[[str], int] | None = None):
        """
        Parameters
        ----------
        opener : callable | None
            Custom URL opener. Defaults to xdg-open / open / start. Tests
            inject a stub.
        """
        self._opener = opener or self._default_open

    # ── Public ──

    def is_safe_url(self, url: str) -> bool:
        if not url or not isinstance(url, str):
            return False
        u = url.lower()
        if not (u.startswith("http://") or u.startswith("https://")):
            return False
        for risky in _RISKY_FRAGMENTS:
            if risky in u:
                return False
        return True

    def open_url(self, url: str) -> dict[str, Any]:
        if not url:
            return self._fail("No URL provided.")
        url = self._normalize(url)
        if not self._url_well_formed(url):
            return self._fail("Invalid URL.", risk="medium")
        if not self.is_safe_url(url):
            return {
                "ok": False,
                "handled": True,
                "action_type": "browser",
                "risk": "high",
                "requires_approval": True,
                "url": url,
                "message": "That link looks risky. I'll show a plan first.",
                "source_engine": "browser",
                "truth": "real",
            }
        rc = self._safe_open(url)
        return {
            "ok": rc == 0,
            "handled": True,
            "action_type": "browser",
            "risk": "low",
            "requires_approval": False,
            "url": url,
            "message": f"Opening {self._friendly(url)}." if rc == 0 else "Couldn't open the browser.",
            "source_engine": "browser",
            "truth": "real",
        }

    def search_web(self, query: str, engine: str = "duckduckgo") -> dict[str, Any]:
        if not query or not query.strip():
            return self._fail("No search query provided.")
        engine = (engine or "duckduckgo").lower()
        if re.search(r"\b(images?|photos?|pictures?|pics)\b", query, re.I):
            url = "https://www.google.com/search?tbm=isch&q=" + urllib.parse.quote_plus(query.strip())
        else:
            url_template = _SEARCH_URLS.get(engine, _SEARCH_URLS["duckduckgo"])
            url = url_template.format(q=urllib.parse.quote_plus(query.strip()))
        rc = self._safe_open(url)
        return {
            "ok": rc == 0,
            "handled": True,
            "action_type": "browser",
            "risk": "low",
            "requires_approval": False,
            "url": url,
            "query": query.strip(),
            "message": f"Searching for {query.strip()}." if rc == 0 else "Couldn't open the browser.",
            "source_engine": "browser",
            "truth": "real",
        }

    def play_media(
        self,
        query: str,
        platform: str = "youtube",
        launch_browser: bool = True,
    ) -> dict[str, Any]:
        """Play the first matching video for ``query`` on ``platform``.

        Currently only YouTube is supported. We scrape the public search
        results page for the first ``videoId`` and open
        ``/watch?v=<id>&autoplay=1`` so the browser actually starts the
        video instead of dropping the user on a search page.

        On any scrape failure we fall back to YouTube's search URL so the
        user still ends up on a results page they can click. We never
        raise — the result dict's ``ok`` flag tells the caller whether
        we got a direct video URL or just a search URL.
        """
        if not query or not query.strip():
            return self._fail("No song or video specified.")
        platform = (platform or "youtube").strip().lower()
        if platform != "youtube":
            # Future: spotify / netflix could plug in here.
            return self._fail(f"I don't know how to play on {platform} yet.")

        q = query.strip()
        video_url = self._youtube_first_video_url(q)
        if video_url is not None:
            url = video_url
            played = True
        else:
            url = (
                "https://www.youtube.com/results?search_query="
                + urllib.parse.quote_plus(q)
            )
            played = False

        rc = self._safe_open(url) if launch_browser else 0
        if rc != 0:
            return {
                "ok": False,
                "handled": True,
                "action_type": "media",
                "risk": "low",
                "requires_approval": False,
                "url": url,
                "query": q,
                "platform": platform,
                "message": "Couldn't open the browser.",
                "source_engine": "browser",
                "truth": "real",
            }

        if played:
            message = f"Playing '{q}' on YouTube."
        else:
            # We couldn't scrape — be honest that we landed on results.
            message = (
                f"Couldn't auto-play '{q}' (scrape failed); "
                f"opened YouTube search results instead."
            )
        return {
            "ok": True,
            "handled": True,
            "action_type": "media",
            "risk": "low",
            "requires_approval": False,
            "url": url,
            "query": q,
            "platform": platform,
            "played": played,
            "message": message,
            "source_engine": "browser",
            "truth": "real",
        }

    def _youtube_first_video_url(self, query: str) -> str | None:
        """Return ``https://www.youtube.com/watch?v=<id>&autoplay=1`` for the
        first video in YouTube's search results for ``query``, or None on
        any failure (network, parse, throttling). Never raises.
        """
        try:
            search_url = (
                "https://www.youtube.com/results?search_query="
                + urllib.parse.quote_plus(query)
            )
            req = urllib.request.Request(
                search_url,
                headers={
                    # YouTube serves a much simpler results HTML to
                    # plain Mozilla-style UAs that still embeds the
                    # initial videoId list, which is what we want.
                    "User-Agent": (
                        "Mozilla/5.0 (X11; Linux x86_64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/120.0 Safari/537.36"
                    ),
                    "Accept-Language": "en-US,en;q=0.9",
                },
            )
            with urllib.request.urlopen(req, timeout=4) as resp:  # noqa: S310 — we built the URL
                html = resp.read().decode("utf-8", errors="replace")
            # Target 'videoRenderer' to ensure we grab an actual search result, not a channel or metadata ID.
            m = re.search(r'"videoRenderer":\s*\{\s*"videoId":\s*"([a-zA-Z0-9_-]{11})"', html)
            if not m:
                return None
            return (
                f"https://www.youtube.com/watch?v={m.group(1)}&autoplay=1"
            )
        except Exception as exc:  # pragma: no cover — network paths
            logger.debug("YouTube scrape failed for %r: %s", query, exc)
            return None

    def open_site(self, site_name: str) -> dict[str, Any]:
        if not site_name:
            return self._fail("No site provided.")
        key = site_name.strip().lower()
        url = _KNOWN_SITES.get(key)
        if not url:
            # Treat as search if not a known alias
            return self.search_web(site_name)
        return self.open_url(url)

    def summarize_current_page(self, context: dict[str, Any]) -> dict[str, Any]:
        """Summarize the current page using deep context. No cloud by default."""
        text = (
            context.get("page_text")
            or context.get("selected_text")
            or (context.get("deep_context", {}) or {}).get("visible_task", "")
        )
        if not text:
            return {
                "ok": False,
                "handled": True,
                "action_type": "screen",
                "risk": "low",
                "requires_approval": False,
                "message": "I can't see any page text right now. Make sure Deep Context is on.",
                "source_engine": "browser",
                "truth": "empty",
            }
        # Local deterministic summary: take first 2 sentences capped at 280 chars.
        sentences = re.split(r"(?<=[.!?])\s+", text.strip())
        summary = " ".join(sentences[:2])[:280]
        return {
            "ok": True,
            "handled": True,
            "action_type": "screen",
            "risk": "low",
            "requires_approval": False,
            "message": summary or "(empty page)",
            "summary": summary,
            "source_engine": "browser",
            "truth": "real",
        }

    # ── Helpers ──

    def _safe_open(self, url: str) -> int:
        try:
            return self._opener(url)
        except Exception:
            return 1

    def _default_open(self, url: str) -> int:
        for cmd in ("xdg-open", "open", "start"):
            if shutil.which(cmd):
                try:
                    return subprocess.run(
                        [cmd, url],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        check=False,
                        timeout=10,
                    ).returncode
                except Exception:
                    return 1
        return 1

    def _normalize(self, url: str) -> str:
        u = url.strip()
        if "://" not in u:
            # Bare domain like "github.com" -> https://github.com
            if "." in u and " " not in u:
                u = "https://" + u
            else:
                # Free-form text — turn into search? Caller decides.
                return u
        return u

    def _url_well_formed(self, url: str) -> bool:
        try:
            p = urllib.parse.urlparse(url)
            return bool(p.scheme in ("http", "https") and p.netloc)
        except Exception:
            return False

    def _friendly(self, url: str) -> str:
        try:
            host = urllib.parse.urlparse(url).netloc
            return host.replace("www.", "") if host else url
        except Exception:
            return url

    def _fail(self, msg: str, risk: str = "low") -> dict[str, Any]:
        return {
            "ok": False,
            "handled": True,
            "action_type": "browser",
            "risk": risk,
            "requires_approval": False,
            "message": msg,
            "source_engine": "browser",
            "truth": "real",
        }
