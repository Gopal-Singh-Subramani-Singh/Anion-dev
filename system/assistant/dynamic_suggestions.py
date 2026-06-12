import time


class DynamicSuggestionEngine:
    def __init__(self):
        self.shown = set()
        self.clicked = set()
        self.dismissed = set()

    def refresh(self, context: dict) -> list[dict]:
        candidates = self.generate_candidates(context)
        valid = [c for c in candidates if not self.suppress_candidate(c, context)]
        for c in valid:
            c["confidence"] = self.score_candidate(c, context)
        valid.sort(key=lambda x: x["confidence"], reverse=True)
        return self.rotate_suggestions(valid)

    def generate_candidates(self, context: dict) -> list[dict]:
        return [
            {
                "id": f"sugg_{int(time.time())}",
                "type": "continue_thread",
                "label": "Continue semantic-thread-ux",
                "reason": "Active goal + last unfinished thread",
                "source": ["goal", "memory", "semantic_thread"],
                "created_at": str(time.time()),
                "expires_at": str(time.time() + 3600),
                "cooldown_key": "continue_semantic_thread_ux",
                "confidence": 0.84,
                "priority": 0.78,
                "state": "new"
            }
        ]

    def score_candidate(self, candidate: dict, context: dict) -> float:
        return candidate.get("confidence", 0.5)

    def suppress_candidate(self, candidate: dict, context: dict) -> bool:
        if candidate.get("cooldown_key") in self.dismissed:
            return True
        return False

    def rotate_suggestions(self, candidates: list[dict]) -> list[dict]:
        return candidates[:3]

    def mark_shown(self, suggestion_id: str):
        self.shown.add(suggestion_id)

    def mark_clicked(self, suggestion_id: str):
        self.clicked.add(suggestion_id)

    def mark_dismissed(self, suggestion_id: str):
        self.dismissed.add(suggestion_id)
