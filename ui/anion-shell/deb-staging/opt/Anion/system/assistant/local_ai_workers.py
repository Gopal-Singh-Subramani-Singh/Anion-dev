
class LocalAIWorkerPool:
    def __init__(self):
        pass

    def classify_intent(self, text: str, context: dict) -> dict:
        return {"intent": "unknown", "confidence": 0.5}

    def summarize_session(self, events: list[dict]) -> dict:
        return {"summary": f"Session with {len(events)} events."}

    def summarize_thread(self, thread: dict) -> dict:
        return {"summary": f"Summary for thread {thread.get('name')}"}

    def summarize_goal_progress(self, goal: dict) -> dict:
        return {"progress": "Goal progress summary"}

    def classify_sensitivity(self, context: dict) -> dict:
        return {"is_sensitive": False}

    def extract_task_name(self, text: str) -> dict:
        return {"task": "Extracted task"}

    def generate_short_suggestion(self, context: dict) -> dict | None:
        return {"type": "local_suggestion", "label": "Local AI Suggestion"}
