"""Tests for the streaming chunker (Feature 2)."""
from __future__ import annotations

import sys
from pathlib import Path

ARIA_ROOT = Path(__file__).resolve().parents[1] / "aria"
if str(ARIA_ROOT) not in sys.path:
    sys.path.insert(0, str(ARIA_ROOT))

from backend.stream_chunker import StreamChunker, _safe_view


def feed_all(text: str, *, chunk_size: int = 3) -> tuple[list[str], str, str]:
    """Feed ``text`` to a fresh chunker in small slices."""
    ch = StreamChunker()
    chunks: list[str] = []
    for i in range(0, len(text), chunk_size):
        chunks.extend(ch.feed(text[i:i + chunk_size]))
    rem, full = ch.finalize()
    if rem:
        chunks.append(rem)
    return chunks, full, ch.raw


def test_basic_streaming_yields_sentence_chunks():
    chunks, full, _ = feed_all("Hello there. How are you today? I'm fine.")
    # Either one chunk per sentence, or merged final — but full text must match.
    joined = " ".join(chunks)
    assert "Hello there" in joined
    assert "How are you today" in joined
    assert "I'm fine" in joined
    assert full.strip().endswith("I'm fine.")


def test_action_tag_never_appears_in_chunks():
    text = (
        "Got it. I'll add that task now. [ACTION:ADD_TASK] Call David ||| high ||| tomorrow"
    )
    chunks, full, _ = feed_all(text, chunk_size=2)
    joined = " ".join(chunks)
    # The spoken output must NOT contain the action tag or its arguments.
    assert "[ACTION" not in joined
    assert "ADD_TASK" not in joined
    assert "Call David" not in joined
    # The natural language part must still be there.
    assert "Got it" in joined
    assert "I'll add that task now" in joined


def test_partial_action_tag_held_until_complete():
    """Token-by-token feeding must not leak '[' or '[ACT' as spoken text."""
    text = "Sure thing. [ACTION:REMEMBER] User likes coffee ||| 7"
    ch = StreamChunker()
    leaks: list[str] = []
    # feed character by character to stress-test the buffering
    for ch_in in text:
        leaks.extend(ch.feed(ch_in))
    rem, full = ch.finalize()
    if rem:
        leaks.append(rem)
    joined = " ".join(leaks)
    assert "[" not in joined
    assert "ACTION" not in joined
    assert "REMEMBER" not in joined
    assert "Sure thing" in joined


def test_action_tag_at_end_of_reply_doesnt_truncate_speech():
    """Action tags typically appear at the END of the reply. The chunker
    must speak everything before the tag and drop everything from the tag
    to end-of-line (matching parse_action's payload-to-EOL behavior)."""
    text = "Done. You have three tasks pending. [ACTION:LIST_TASKS] active"
    chunks, _, _ = feed_all(text, chunk_size=4)
    joined = " ".join(chunks)
    assert "Done" in joined
    assert "three tasks pending" in joined
    assert "[ACTION" not in joined
    assert "LIST_TASKS" not in joined
    assert "active" not in joined  # part of action payload


def test_text_after_action_tag_on_new_line_is_spoken():
    """If the model puts spoken text on a new line AFTER an action tag, that
    text is outside the payload (which ends at \n) and must be spoken."""
    text = "Got it. [ACTION:REMEMBER] Loves coffee ||| 6\nAdded to memory."
    chunks, _, _ = feed_all(text, chunk_size=3)
    joined = " ".join(chunks)
    assert "Got it" in joined
    assert "Added to memory" in joined
    assert "[ACTION" not in joined


def test_no_text_before_first_sentence_yields_nothing_until_boundary():
    ch = StreamChunker()
    out = ch.feed("This is a half senten")
    # No sentence-ending punctuation yet -> nothing flushed.
    assert out == []
    out = ch.feed("ce. And this one is complete.")
    # Now we should get at least one chunk.
    assert any("complete" in c for c in out) or any("half sentence" in c for c in out)


def test_finalize_flushes_text_with_no_terminator():
    """Some replies end without final punctuation; finalize() must flush."""
    ch = StreamChunker()
    for piece in ["Sure", " thing", " here you", " go"]:
        ch.feed(piece)
    rem, full = ch.finalize()
    assert "Sure thing here you go" in (rem or full)


def test_brackets_outside_action_are_preserved_when_balanced():
    """Bracketed text not matching ACTION pattern should pass through."""
    text = "I read the doc [chapter 2] and it was fine. Great content."
    chunks, full, _ = feed_all(text, chunk_size=3)
    joined = " ".join(chunks)
    # Square-bracket content not matching the ACTION regex is allowed
    # through (matches the pre-streaming behavior of parse_action).
    assert "Great content" in joined
    # Note: '[chapter 2]' might be held until ']' arrives, which is fine.


def test_safe_view_drops_unclosed_open_bracket():
    assert _safe_view("Hello [ACT") == "Hello "
    assert _safe_view("Hello [ACTION") == "Hello "
    assert _safe_view("Hello [ACTION:RE") == "Hello "
    assert _safe_view("Hello [ACTION:RECALL] foo") == "Hello  "


def test_multiple_action_tags_all_stripped():
    # The streaming layer should at least strip the first; downstream parser
    # handles the canonical "first action wins" rule.
    text = "Okay. [ACTION:RECALL] coffee Reading that. [ACTION:REMEMBER] also tea ||| 3"
    chunks, _, _ = feed_all(text, chunk_size=5)
    joined = " ".join(chunks)
    assert "[ACTION" not in joined
    assert "Okay" in joined
