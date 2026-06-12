"""Stream-safe sentence chunker for ARIA.

While the LLM streams tokens, we want to emit speakable text chunks to the
user as soon as possible. But the model can also emit ``[ACTION:NAME]`` tags
anywhere in its output — and those must NEVER reach the spoken TTS layer.

:class:`StreamChunker` takes raw tokens one at a time and yields
sentence-bounded chunks that:

- Contain no complete ``[ACTION:...]`` tags (those are stripped).
- Never contain a *partial* unclosed ``[`` start, since such a prefix might
  turn out to be the beginning of an action tag once more tokens arrive.

The action parsing itself is still done from the full raw text, after the
stream completes, by ``backend.actions.parse_action``.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# Match a complete action tag: ``[ACTION:NAME] ... `` up to end-of-line.
_ACTION_COMPLETE_RE = re.compile(
    r"\[\s*ACTION\s*:\s*[A-Za-z0-9_]+\s*\]\s*[^\n\r]*",
    re.IGNORECASE,
)

# Sentence boundary: any of . ! ? followed by space/newline, or a newline.
# We use a non-empty lookbehind to keep the punctuation in the chunk.
_SENTENCE_END_RE = re.compile(r"(?<=[.!?])(?=\s)|\n+")


def _safe_view(raw: str) -> str:
    """Return the portion of ``raw`` that's safe to flush as spoken text.

    1. Remove any complete ``[ACTION:...]`` tags.
    2. Truncate at the first unclosed ``[`` (anything starting with ``[``
       could still grow into an action tag once more tokens arrive).
    """
    cleaned = _ACTION_COMPLETE_RE.sub(" ", raw)
    # Look for an unclosed [ in the cleaned view. We treat any '[' that
    # doesn't have a matching ']' before end-of-string as "in progress".
    open_idx = cleaned.rfind("[")
    if open_idx >= 0 and "]" not in cleaned[open_idx:]:
        cleaned = cleaned[:open_idx]
    return cleaned


def _last_sentence_end(text: str, after: int = 0) -> int:
    """Return the index *just past* the last sentence-end in ``text[after:]``.

    Returns ``after`` if no boundary is found.
    """
    if after >= len(text):
        return after
    last = after
    for m in _SENTENCE_END_RE.finditer(text, after):
        # m.end() points to the char *after* the boundary.
        last = m.end()
    return last


@dataclass
class StreamChunker:
    """Stateful chunker. Feed tokens, drain ``flush_ready`` chunks, then ``finalize``."""

    raw: str = ""
    flushed: int = 0  # index in safe-view that has already been yielded
    _safe_cache: str = field(default="", repr=False)

    def feed(self, token: str) -> list[str]:
        """Add a token. Return zero or more new speakable chunks."""
        if not token:
            return []
        self.raw += token
        self._safe_cache = _safe_view(self.raw)
        out: list[str] = []
        boundary = _last_sentence_end(self._safe_cache, self.flushed)
        if boundary > self.flushed:
            chunk = self._safe_cache[self.flushed:boundary].strip()
            self.flushed = boundary
            if chunk:
                out.append(chunk)
        return out

    def finalize(self) -> tuple[str, str]:
        """Return ``(remaining_chunk, full_clean_text)``.

        ``remaining_chunk`` is whatever clean text hasn't been yielded yet
        and should be spoken to close out the reply.
        ``full_clean_text`` is the entire raw output with action tags
        removed — useful for memory persistence and final ``aria_text_done``.
        """
        # Recompute safe view at end-of-stream — at this point any '[' that
        # never closed is dropped (treat as junk).
        clean = _safe_view(self.raw).strip()
        # Clean might be shorter than self.flushed if late tokens canceled
        # earlier ones (rare). Guard with max.
        remaining = clean[self.flushed:].strip() if self.flushed < len(clean) else ""
        # Also drop any complete-but-trailing action tag bytes that were
        # dropped via _ACTION_COMPLETE_RE; we just normalize whitespace.
        remaining = re.sub(r"[ \t]{2,}", " ", remaining)
        clean = re.sub(r"[ \t]{2,}", " ", clean)
        return remaining, clean
