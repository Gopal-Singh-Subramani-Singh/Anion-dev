#!/usr/bin/env python3
"""
assistant/smart_hub.py — Phase AVATAR: Smart Hub / Personalized News Engine

A local-first personalized information hub based on user interests,
goals, semantic threads, and reading patterns.

Feels like Google Discover / Google News but:
- Local-first
- Personalized to the user's actual work
- Explains WHY items are relevant
- Respects privacy settings

Sources:
- RSS feeds (configurable)
- User-selected topics
- Active goals / semantic threads
- GitHub repo updates (if configured)
- arXiv / HN / Dev.to RSS (if configured)

Privacy:
- Default: user-selected topics only
- Optional: use local memory/goals/threads
- Cloud summarization only after redaction
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger("anion.smart_hub")


@dataclass
class FeedItem:
    """A single feed item."""
    id: str
    title: str
    source: str
    summary: str = ""
    why_relevant: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    freshness: str = ""
    url: str = ""
    read_status: str = "unread"  # unread | saved | dismissed
    published_at: float = 0.0
    relevance_score: float = 0.5

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "source": self.source,
            "summary": self.summary,
            "why_relevant": self.why_relevant,
            "tags": self.tags,
            "freshness": self.freshness,
            "url": self.url,
            "read_status": self.read_status,
            "published_at": self.published_at,
            "relevance_score": round(self.relevance_score, 3),
        }


@dataclass
class InterestTopic:
    """A tracked user interest topic."""
    topic: str
    weight: float = 0.5
    source: str = "explicit"  # explicit | goal | thread | reading | feedback

    def to_dict(self) -> dict[str, Any]:
        return {
            "topic": self.topic,
            "weight": round(self.weight, 3),
            "source": self.source,
        }


# Default RSS feed sources
DEFAULT_SOURCES = [
    {"id": "hn", "name": "Hacker News", "url": "https://hnrss.org/frontpage",
     "category": "tech", "tags": ["tech", "startups", "programming"]},
    {"id": "devto", "name": "DEV.to", "url": "https://dev.to/feed",
     "category": "dev", "tags": ["dev", "programming", "webdev"]},
    {"id": "arxiv_ai", "name": "arXiv AI", "url": "http://export.arxiv.org/rss/cs.AI",
     "category": "research", "tags": ["AI", "research", "ML"]},
    {"id": "lobsters", "name": "Lobsters", "url": "https://lobste.rs/rss",
     "category": "tech", "tags": ["tech", "linux", "programming"]},
]


class SmartHubEngine:
    """
    Personalized feed engine for Anion's Smart Hub.

    Fetches, ranks, and serves content personalized to:
    - User's explicit interests
    - Active semantic threads and goals
    - Reading/feedback patterns
    """

    def __init__(self, config_path: str | None = None):
        self._config_path = config_path or os.path.expanduser("~/.anion/smart_hub_config.json")
        self._data_path = os.path.expanduser("~/.anion/smart_hub_data.json")
        self._lock = threading.Lock()

        # Configuration
        self._enabled = True
        self._sources: list[dict[str, Any]] = list(DEFAULT_SOURCES)
        self._interests: list[InterestTopic] = []
        self._items: list[FeedItem] = []
        self._last_fetch: float = 0.0
        self._fetch_interval: float = 1800  # 30 minutes

        self._load_config()
        self._load_data()

    def _load_config(self):
        """Load hub configuration."""
        if os.path.exists(self._config_path):
            try:
                with open(self._config_path) as f:
                    data = json.load(f)
                self._enabled = data.get("enabled", True)
                self._sources = data.get("sources", DEFAULT_SOURCES)
                self._interests = [
                    InterestTopic(**i) for i in data.get("interests", [])
                ]
                self._fetch_interval = data.get("fetch_interval", 1800)
            except Exception as e:
                logger.warning(f"Failed to load smart hub config: {e}")

    def _save_config(self):
        """Persist hub configuration."""
        os.makedirs(os.path.dirname(self._config_path), exist_ok=True)
        try:
            with open(self._config_path, "w") as f:
                json.dump({
                    "enabled": self._enabled,
                    "sources": self._sources,
                    "interests": [i.to_dict() for i in self._interests],
                    "fetch_interval": self._fetch_interval,
                }, f, indent=2)
        except Exception as e:
            logger.error(f"Failed to save smart hub config: {e}")

    def _load_data(self):
        """Load cached feed items."""
        if os.path.exists(self._data_path):
            try:
                with open(self._data_path) as f:
                    data = json.load(f)
                self._items = [FeedItem(**item) for item in data.get("items", [])]
                self._last_fetch = data.get("last_fetch", 0)
            except Exception:
                pass

    def _save_data(self):
        """Persist feed items."""
        os.makedirs(os.path.dirname(self._data_path), exist_ok=True)
        try:
            with open(self._data_path, "w") as f:
                json.dump({
                    "items": [i.to_dict() for i in self._items[-200:]],
                    "last_fetch": self._last_fetch,
                }, f, indent=2)
        except Exception:
            pass

    def get_interests(self) -> list[dict[str, Any]]:
        """Get current interest topics."""
        return [i.to_dict() for i in sorted(self._interests, key=lambda x: -x.weight)]

    def add_interest(self, topic: str, source: str = "explicit",
                     weight: float = 0.7) -> None:
        """Add or boost an interest topic."""
        with self._lock:
            # Check if topic exists
            for i in self._interests:
                if i.topic.lower() == topic.lower():
                    i.weight = min(1.0, i.weight + 0.1)
                    self._save_config()
                    return

            self._interests.append(InterestTopic(
                topic=topic, weight=weight, source=source))
            self._save_config()

    def remove_interest(self, topic: str) -> None:
        """Remove an interest topic."""
        with self._lock:
            self._interests = [i for i in self._interests if i.topic.lower() != topic.lower()]
            self._save_config()

    def update_interests_from_activity(self, context: dict[str, Any]) -> None:
        """
        Update interest weights based on current activity.

        Extracts topics from:
        - Active semantic thread name/tags
        - Active goal title
        - Recent work context
        """
        thread = context.get("active_thread", "")
        goal = context.get("active_goal", "")

        if thread:
            # Extract keywords from thread name
            words = re.findall(r'\w+', thread.lower())
            for w in words:
                if len(w) > 3:
                    self.add_interest(w, source="thread", weight=0.5)

        if goal:
            words = re.findall(r'\w+', goal.lower())
            for w in words:
                if len(w) > 3:
                    self.add_interest(w, source="goal", weight=0.6)

    def fetch_sources(self) -> list[dict[str, Any]]:
        """
        Fetch content from configured RSS sources.

        Non-blocking, with timeout and error handling.
        Only fetches if fetch interval has elapsed.
        """
        now = time.time()
        if (now - self._last_fetch) < self._fetch_interval and self._items:
            return [i.to_dict() for i in self._items]

        new_items = []
        for source in self._sources:
            try:
                items = self._fetch_rss(source)
                new_items.extend(items)
            except Exception as e:
                logger.debug(f"Failed to fetch {source.get('name')}: {e}")

        if new_items:
            # Deduplicate by ID
            existing_ids = {i.id for i in self._items}
            for item in new_items:
                if item.id not in existing_ids:
                    self._items.append(item)

            # Keep only last 200 items
            self._items = self._items[-200:]
            self._last_fetch = now
            self._save_data()

        return [i.to_dict() for i in self._items]

    def _fetch_rss(self, source: dict[str, Any]) -> list[FeedItem]:
        """Fetch and parse an RSS feed."""
        url = source.get("url", "")
        if not url:
            return []

        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Anion/1.0"})
            resp = urllib.request.urlopen(req, timeout=10)
            xml_data = resp.read().decode("utf-8", errors="replace")
        except Exception as e:
            logger.debug(f"RSS fetch failed for {url}: {e}")
            return []

        items = []
        try:
            root = ET.fromstring(xml_data)

            # Standard RSS 2.0
            for item in root.findall(".//item"):
                title = (item.findtext("title") or "").strip()
                link = (item.findtext("link") or "").strip()
                desc = (item.findtext("description") or "").strip()
                pub_date = (item.findtext("pubDate") or "").strip()

                if not title:
                    continue

                item_id = hashlib.md5(f"{title}:{link}".encode(), usedforsecurity=False).hexdigest()[:12]

                # Clean description (remove HTML tags)
                desc_clean = re.sub(r"<[^>]+>", "", desc)[:300]

                items.append(FeedItem(
                    id=item_id,
                    title=title,
                    source=source.get("name", "RSS"),
                    summary=desc_clean,
                    tags=source.get("tags", []),
                    url=link,
                    freshness=self._format_freshness(pub_date),
                    published_at=time.time(),
                ))

            # Atom format
            ns = {"atom": "http://www.w3.org/2005/Atom"}
            for entry in root.findall(".//atom:entry", ns):
                title = (entry.findtext("atom:title", namespaces=ns) or "").strip()
                link_el = entry.find("atom:link", ns)
                link = link_el.get("href", "") if link_el is not None else ""
                summary = (entry.findtext("atom:summary", namespaces=ns) or "").strip()

                if not title:
                    continue

                item_id = hashlib.md5(f"{title}:{link}".encode(), usedforsecurity=False).hexdigest()[:12]
                summary_clean = re.sub(r"<[^>]+>", "", summary)[:300]

                items.append(FeedItem(
                    id=item_id,
                    title=title,
                    source=source.get("name", "RSS"),
                    summary=summary_clean,
                    tags=source.get("tags", []),
                    url=link,
                    freshness="recent",
                    published_at=time.time(),
                ))

        except ET.ParseError as e:
            logger.debug(f"RSS parse error for {url}: {e}")

        return items[:20]  # Max 20 per source

    def _format_freshness(self, date_str: str) -> str:
        """Format a date string as relative time."""
        if not date_str:
            return "recent"
        # Simple heuristic — just show "recent" for now
        return "recent"

    def rank_items(self, items: list[dict[str, Any]],
                   context: dict[str, Any]) -> list[dict[str, Any]]:
        """
        Rank feed items by relevance to user interests and context.

        Ranking signals:
        - Topic match with interests
        - Recency
        - Source preference
        - Active thread/goal relevance
        """
        interest_map = {i.topic.lower(): i.weight for i in self._interests}
        active_thread = context.get("active_thread", "").lower()
        active_goal = context.get("active_goal", "").lower()

        ranked = []
        for item in items:
            score = 0.3  # Base score

            title_lower = item.get("title", "").lower()
            summary_lower = item.get("summary", "").lower()
            text = f"{title_lower} {summary_lower}"
            tags = [t.lower() for t in item.get("tags", [])]

            # Interest matching
            why = []
            for topic, weight in interest_map.items():
                if topic in text or topic in tags:
                    score += weight * 0.3
                    why.append(f"Matches interest: {topic}")

            # Thread/goal relevance
            if active_thread and active_thread in text:
                score += 0.25
                why.append("Related to active thread")

            if active_goal and active_goal in text:
                score += 0.2
                why.append("Relates to current goal")

            # AI/local computing boost (common interest for Anion users)
            ai_keywords = {"ai", "llm", "local", "model", "neural", "machine learning", "linux"}
            if any(kw in text for kw in ai_keywords):
                score += 0.1
                if not why:
                    why.append("Relevant to local AI")

            item_copy = dict(item)
            item_copy["relevance_score"] = min(1.0, score)
            item_copy["why_relevant"] = why or ["General tech news"]
            ranked.append(item_copy)

        # Sort by relevance
        ranked.sort(key=lambda x: -x.get("relevance_score", 0))
        return ranked

    def summarize_item(self, item: dict[str, Any]) -> dict[str, Any]:
        """
        Summarize a feed item. Stub — would use LLM in full implementation.
        """
        return {
            "id": item.get("id", ""),
            "title": item.get("title", ""),
            "summary": item.get("summary", "No summary available."),
            "key_points": [],
        }

    def build_feed(self, context: dict[str, Any]) -> dict[str, Any]:
        """
        Build the complete feed for the Smart Hub UI.

        Returns categorized sections:
        - for_you: personalized picks
        - local_ai: AI/ML content
        - linux: Linux/systems
        - projects: related to user's projects
        - saved: saved items
        - dismissed: dismissed items
        """
        # Fetch latest items if interval has passed
        self.fetch_sources()

        # Fetch/rank items
        all_items = [i.to_dict() for i in self._items]
        ranked = self.rank_items(all_items, context)

        # Categorize
        for_you = [i for i in ranked if i.get("read_status") == "unread"][:10]
        local_ai = [i for i in ranked if any(t in i.get("tags", []) for t in ["AI", "ML", "local models"]) and i.get("read_status") == "unread"][:8]
        linux = [i for i in ranked if any(t in i.get("tags", []) for t in ["linux", "systems"]) and i.get("read_status") == "unread"][:8]
        saved = [i.to_dict() for i in self._items if i.read_status == "saved"]
        dismissed = [i.to_dict() for i in self._items if i.read_status == "dismissed"]

        return {
            "sections": {
                "for_you": for_you,
                "local_ai": local_ai,
                "linux": linux,
                "your_projects": [],
                "saved": saved[-20:],
                "dismissed": dismissed[-10:],
            },
            "total_items": len(self._items),
            "last_updated": self._last_fetch,
            "interests": self.get_interests(),
        }

    def save_item(self, item_id: str) -> bool:
        """Save an item — boosts related topics."""
        with self._lock:
            for item in self._items:
                if item.id == item_id:
                    item.read_status = "saved"
                    # Boost interest in related tags
                    for tag in item.tags:
                        self.add_interest(tag, source="feedback", weight=0.6)
                    self._save_data()
                    return True
        return False

    def dismiss_item(self, item_id: str) -> bool:
        """Dismiss an item — reduces related topic weight."""
        with self._lock:
            for item in self._items:
                if item.id == item_id:
                    item.read_status = "dismissed"
                    # Reduce interest weight
                    for tag in item.tags:
                        for interest in self._interests:
                            if interest.topic.lower() == tag.lower():
                                interest.weight = max(0.1, interest.weight - 0.05)
                    self._save_data()
                    self._save_config()
                    return True
        return False

    def open_item(self, item_id: str) -> bool:
        """Mark item as opened — boosts topic."""
        with self._lock:
            for item in self._items:
                if item.id == item_id:
                    # Boost interest
                    for tag in item.tags:
                        self.add_interest(tag, source="reading", weight=0.55)
                    return True
        return False

    def get_state(self) -> dict[str, Any]:
        """Get full hub state."""
        return {
            "enabled": self._enabled,
            "total_items": len(self._items),
            "interests_count": len(self._interests),
            "sources": [s.get("name", "") for s in self._sources],
            "last_fetch": self._last_fetch,
        }

    def set_enabled(self, enabled: bool) -> None:
        """Enable/disable the smart hub."""
        self._enabled = enabled
        self._save_config()
