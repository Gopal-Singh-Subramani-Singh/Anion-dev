import logging
from difflib import SequenceMatcher

logger = logging.getLogger("anion.summary_engine")

class SummaryEngine:
    """
    Prevents Anion from generating redundant summaries.
    Uses semantic similarity to drop new summaries that are > 86% similar to the last one.
    """
    def __init__(self):
        # thread_id -> last_summary
        self._last_summaries: dict[str, str] = {}
        self.similarity_threshold = 0.86

    def _compute_similarity(self, s1: str, s2: str) -> float:
        """Compute basic sequence matching ratio."""
        if not s1 and not s2:
            return 1.0
        if not s1 or not s2:
            return 0.0
            
        return SequenceMatcher(None, s1.lower(), s2.lower()).ratio()

    def process_summary(self, thread_id: str, new_summary: str) -> str | None:
        """
        Process a candidate summary for a thread.
        Returns the summary if it is unique enough, or None if it's too similar to the last one.
        """
        if not thread_id or not new_summary:
            return None

        last_summary = self._last_summaries.get(thread_id, "")
        
        if last_summary:
            sim = self._compute_similarity(new_summary, last_summary)
            if sim > self.similarity_threshold:
                logger.debug(f"Summary dropped due to similarity ({sim:.2f} > {self.similarity_threshold}) for thread {thread_id}")
                return None
                
        # Update history
        self._last_summaries[thread_id] = new_summary
        return new_summary

    def get_last_summary(self, thread_id: str) -> str:
        return self._last_summaries.get(thread_id, "")

    def clear(self, thread_id: str):
        if thread_id in self._last_summaries:
            del self._last_summaries[thread_id]
