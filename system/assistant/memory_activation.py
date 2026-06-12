
class MemoryActivationEngine:
    def __init__(self):
        pass

    def retrieve_relevant_memory(self, context: dict, query: str | None = None) -> list[dict]:
        return context.get("memories", [])

    def build_memory_context(self, context: dict) -> dict:
        memories = self.retrieve_relevant_memory(context)
        return {"relevant_memories": memories}

    def detect_recurring_pattern(self, context: dict) -> dict | None:
        return None

    def summarize_memory_for_prompt(self, memories: list[dict]) -> str:
        if not memories:
            return "No relevant memory."
        return "Relevant memory:\\n" + "\\n".join([f"- {m.get('content', '')}" for m in memories])

    def generate_memory_based_suggestion(self, context: dict) -> dict | None:
        memories = self.retrieve_relevant_memory(context)
        if memories:
            return {"type": "resume", "label": "Continue where you left off"}
        return None
