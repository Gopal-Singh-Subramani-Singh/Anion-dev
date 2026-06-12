"""test_aria_browser_actions.py — Phase ARIA-ACTION browser tests."""

from __future__ import annotations

import pytest


@pytest.fixture
def fake_opener():
    """Track URLs the opener was asked to open."""
    opened = []

    def opener(url: str) -> int:
        opened.append(url)
        return 0

    opener.opened = opened  # type: ignore[attr-defined]
    return opener


def test_open_url_known_safe(aria_isolated, fake_opener):
    from assistant.browser_actions import BrowserActionEngine

    eng = BrowserActionEngine(opener=fake_opener)
    res = eng.open_url("github.com")
    assert res["ok"] is True
    assert res["risk"] == "low"
    assert any("github.com" in u for u in fake_opener.opened)


def test_open_url_risky_fragment_escalates(aria_isolated, fake_opener):
    from assistant.browser_actions import BrowserActionEngine

    eng = BrowserActionEngine(opener=fake_opener)
    res = eng.open_url("https://example.com/checkout/cart")
    assert res["risk"] == "high"
    assert res["requires_approval"] is True
    assert fake_opener.opened == []  # never opened


def test_search_web_uses_opener(aria_isolated, fake_opener):
    from assistant.browser_actions import BrowserActionEngine

    eng = BrowserActionEngine(opener=fake_opener)
    res = eng.search_web("local AI news")
    assert res["ok"] is True
    assert "duckduckgo.com" in fake_opener.opened[0]
    assert "local%20AI%20news" in fake_opener.opened[0] or "local+AI+news" in fake_opener.opened[0]


def test_open_known_site(aria_isolated, fake_opener):
    from assistant.browser_actions import BrowserActionEngine

    eng = BrowserActionEngine(opener=fake_opener)
    res = eng.open_site("youtube")
    assert res["ok"] is True
    assert any("youtube.com" in u for u in fake_opener.opened)


def test_summarize_uses_deep_context(aria_isolated):
    from assistant.browser_actions import BrowserActionEngine

    eng = BrowserActionEngine(opener=lambda u: 1)
    res = eng.summarize_current_page(
        {
            "page_text": (
                "Anion is a local AI operating layer. It supports semantic "
                "filesystem and live assistance. Phase ARIA-ACTION adds "
                "everyday actions like reminders and timers."
            )
        }
    )
    assert res["ok"] is True
    assert "Anion" in res["summary"]


def test_summarize_empty_state(aria_isolated):
    from assistant.browser_actions import BrowserActionEngine

    eng = BrowserActionEngine(opener=lambda u: 1)
    res = eng.summarize_current_page({})
    assert res["ok"] is False
    assert res["truth"] == "empty"


# ── play_media ────────────────────────────────────────────────────────


def test_play_media_autoplay_when_scrape_succeeds(aria_isolated, fake_opener, monkeypatch):
    """When the scrape finds a videoId, we open the watch URL with
    autoplay=1 — not a search results page."""
    from assistant.browser_actions import BrowserActionEngine

    monkeypatch.setattr(
        BrowserActionEngine,
        "_youtube_first_video_url",
        lambda self, q: "https://www.youtube.com/watch?v=Zi_XLOBDo_Y&autoplay=1",
    )

    eng = BrowserActionEngine(opener=fake_opener)
    res = eng.play_media("billie jean")
    assert res["ok"] is True
    assert res["played"] is True
    assert res["action_type"] == "media"
    assert res["query"] == "billie jean"
    assert res["platform"] == "youtube"
    assert "watch?v=" in fake_opener.opened[0]
    assert "autoplay=1" in fake_opener.opened[0]
    assert "Playing" in res["message"]
    assert "billie jean" in res["message"].lower()


def test_play_media_falls_back_to_search_when_scrape_fails(
    aria_isolated, fake_opener, monkeypatch
):
    """If the scrape returns None we still open *something* — the
    YouTube search results page — and report played=False so the
    caller knows it isn't actually auto-playing."""
    from assistant.browser_actions import BrowserActionEngine

    monkeypatch.setattr(
        BrowserActionEngine,
        "_youtube_first_video_url",
        lambda self, q: None,
    )

    eng = BrowserActionEngine(opener=fake_opener)
    res = eng.play_media("billie jean")
    assert res["ok"] is True
    assert res["played"] is False
    assert "results?search_query=" in fake_opener.opened[0]
    assert "billie" in fake_opener.opened[0].lower()
    assert "couldn't auto-play" in res["message"].lower()


def test_play_media_rejects_empty_query(aria_isolated, fake_opener):
    from assistant.browser_actions import BrowserActionEngine

    eng = BrowserActionEngine(opener=fake_opener)
    res = eng.play_media("")
    assert res["ok"] is False
    assert fake_opener.opened == []
    assert "no song" in res["message"].lower() or "no video" in res["message"].lower()


def test_play_media_rejects_unknown_platform(aria_isolated, fake_opener):
    from assistant.browser_actions import BrowserActionEngine

    eng = BrowserActionEngine(opener=fake_opener)
    res = eng.play_media("billie jean", platform="netflix")
    assert res["ok"] is False
    assert fake_opener.opened == []
    assert "netflix" in res["message"].lower()


def test_play_media_never_raises_when_scrape_throws(
    aria_isolated, fake_opener, monkeypatch
):
    """Scrape must not propagate exceptions — they would crash the
    voice/chat round-trip."""
    from assistant.browser_actions import BrowserActionEngine

    def boom(self, q):
        raise RuntimeError("network down")

    # Patch the urlopen path so the inner _youtube_first_video_url
    # exercises its real except-clause.
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("network down")),
    )

    eng = BrowserActionEngine(opener=fake_opener)
    res = eng.play_media("anything")
    # Falls back to search URL — still ok=True because the *open* succeeded.
    assert res["ok"] is True
    assert res["played"] is False
    assert "results?search_query=" in fake_opener.opened[0]
