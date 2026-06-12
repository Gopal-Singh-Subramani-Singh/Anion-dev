"""test_aria_actions.py — Phase ARIA-ACTION dispatcher tests."""

from __future__ import annotations

import pytest


@pytest.fixture
def aria_engine(aria_isolated):
    from assistant.aria_actions import AriaActionEngine
    from assistant.browser_actions import BrowserActionEngine

    opened = []
    eng = AriaActionEngine(
        browser=BrowserActionEngine(opener=lambda u: opened.append(u) or 0)
    )
    eng._opened_urls = opened  # type: ignore[attr-defined]
    return eng


def test_handle_reminder_low_risk(aria_engine):
    res = aria_engine.handle("remind me about laundry in 5 minutes")
    assert res["handled"] is True
    assert res["risk"] == "low"
    assert res["requires_approval"] is False
    assert "laundry" in res["message"].lower()


def test_handle_timer_low_risk(aria_engine):
    res = aria_engine.handle("set a 1 minute timer")
    assert res["risk"] == "low"
    assert "timer" in res["message"].lower()
    assert res["metadata"]["id"]


def test_handle_todo_add_links_thread(aria_engine):
    res = aria_engine.handle(
        "add todo finish phase aria",
        context={"active_thread": "aria-action"},
    )
    assert res["risk"] == "low"
    assert res["metadata"]["linked_thread"] == "aria-action"


def test_handle_weather_unconfigured(aria_engine):
    res = aria_engine.handle("what is the weather today?")
    assert res["action_type"] == "weather"
    # In CI we don't have weather configured; engine must say so honestly
    if not res.get("ok"):
        assert "configured" in res["message"].lower()


def test_handle_browser_search(aria_engine):
    res = aria_engine.handle("search browser for local AI news")
    assert res["risk"] == "low"
    assert res["action_type"] == "browser"
    assert any("duckduckgo" in u for u in aria_engine._opened_urls)


def test_handle_browser_open(aria_engine):
    res = aria_engine.handle("open YouTube")
    assert res["risk"] == "low"
    assert res["action_type"] in {"browser", "app"}


def test_handle_destructive_requires_approval(aria_engine):
    res = aria_engine.handle("delete all old downloads")
    assert res["risk"] == "high"
    assert res["requires_approval"] is True
    assert res["ok"] is False


def test_classify_action_no_side_effects(aria_engine):
    from assistant.timers import TimerEngine

    before = TimerEngine().list_timers()
    aria_engine.classify_action("set a 5 minute timer", {})
    after = TimerEngine().list_timers()
    # classify must not start a timer
    assert len(before) == len(after)


def test_action_history_logged(aria_engine):
    from assistant.aria_db import list_action_history

    aria_engine.handle("set a 1 minute timer")
    aria_engine.handle("add todo X")
    rows = list_action_history()
    types = {r["action_type"] for r in rows}
    assert {"timer", "todo"}.issubset(types)


def test_summarize_routes_to_screen(aria_engine):
    res = aria_engine.handle(
        "summarize this page",
        context={"page_text": "Anion makes work visible. It supports phases."},
    )
    assert res["action_type"] == "screen"
    assert res["risk"] == "low"
    assert "Anion" in res.get("summary", res.get("message", ""))


# ── play_media routing ────────────────────────────────────────────────


@pytest.mark.parametrize(
    "utterance,expected_query,expected_platform",
    [
        ("open youtube and play billie jean", "billie jean", "youtube"),
        ("open YT and play hotel california", "hotel california", "youtube"),
        ("youtube play smooth criminal", "smooth criminal", "youtube"),
        ("play thriller on youtube", "thriller", "youtube"),
        ("play despacito",            "despacito",         "youtube"),
        ("watch interstellar trailer on youtube", "interstellar trailer", "youtube"),
        ("listen to bohemian rhapsody", "bohemian rhapsody", "youtube"),
        ("listen to imagine on spotify", "imagine", "spotify"),
    ],
)
def test_classify_play_intent_variants(aria_engine, utterance, expected_query, expected_platform):
    """All these phrasings should classify as the new play_media kind,
    NOT browser_open or browser_search."""
    action = aria_engine.classify_action(utterance, {})
    assert action["kind"] == "play_media", (
        f"{utterance!r} classified as {action['kind']!r}, not play_media"
    )
    assert action["action_type"] == "media"
    assert action["risk"] == "low"
    assert action["requires_approval"] is False
    assert action["parsed"]["query"] == expected_query
    assert action["parsed"]["platform"] == expected_platform


def test_play_intent_routes_to_browser_play_media(aria_engine, monkeypatch):
    """The aria_engine.handle() pipeline must call BrowserActionEngine.play_media,
    not search_web. This is the regression guard for "open youtube and play
    billie jean" ending up as a duckduckgo search."""
    calls = {"play_media": [], "search_web": []}

    def fake_play(query, platform="youtube"):
        calls["play_media"].append((query, platform))
        return {
            "ok": True,
            "handled": True,
            "action_type": "media",
            "risk": "low",
            "requires_approval": False,
            "url": "https://www.youtube.com/watch?v=AAAAAAAAAAA&autoplay=1",
            "query": query,
            "platform": platform,
            "played": True,
            "message": f"Playing '{query}' on YouTube.",
            "source_engine": "browser",
            "truth": "real",
        }

    def fake_search(query, engine="duckduckgo"):
        calls["search_web"].append(query)
        return {"ok": True, "handled": True, "action_type": "browser",
                "risk": "low", "requires_approval": False,
                "message": f"Searching for {query}.",
                "source_engine": "browser", "truth": "real"}

    monkeypatch.setattr(aria_engine.browser, "play_media", fake_play)
    monkeypatch.setattr(aria_engine.browser, "search_web", fake_search)

    res = aria_engine.handle("open youtube and play billie jean")

    # Must have played, never searched.
    assert calls["play_media"] == [("billie jean", "youtube")]
    assert calls["search_web"] == []
    assert res["action_type"] == "media"
    assert res["played"] is True
    assert "billie jean" in res["message"].lower()


def test_bare_play_excludes_noise_words(aria_engine):
    """'play music' shouldn't auto-play 'music' as a song title — fall
    through to chat/search instead."""
    action = aria_engine.classify_action("play music", {})
    assert action["kind"] != "play_media"


def test_open_youtube_alone_still_opens_site(aria_engine, monkeypatch):
    """Plain "open youtube" must keep its existing behavior (open the
    site) and NOT get hijacked by the new play tier."""
    seen = []
    monkeypatch.setattr(
        aria_engine.browser,
        "open_site",
        lambda site: (seen.append(site) or
                      {"ok": True, "handled": True, "action_type": "browser",
                       "risk": "low", "requires_approval": False,
                       "message": f"Opening {site}.",
                       "source_engine": "browser", "truth": "real"}),
    )

    res = aria_engine.handle("open youtube")
    assert seen == ["youtube"]
    assert res["action_type"] in {"browser", "app"}
