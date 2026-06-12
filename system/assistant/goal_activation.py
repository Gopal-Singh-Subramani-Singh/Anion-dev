
class GoalActivationEngine:
    def __init__(self):
        pass

    def get_active_goals(self, context: dict) -> list[dict]:
        return context.get("goals", [])

    def link_goals_to_threads(self, goals: list[dict], threads: list[dict]) -> list[dict]:
        linked = []
        for goal in goals:
            g = dict(goal)
            g["linked_threads"] = [t["id"] for t in threads if t.get("name") in g.get("title", "")]
            linked.append(g)
        return linked

    def infer_goal_progress(self, goal: dict, thread_state: dict, memory: dict) -> dict:
        return {
            "progress_summary": "Inferred progress based on activity.",
            "current_blocker": "None detected.",
            "confidence": 0.8
        }

    def suggest_goal_next_step(self, goal: dict, context: dict) -> dict | None:
        if "linked_threads" in goal and goal["linked_threads"]:
            return {"type": "continue_thread", "label": f"Continue {goal['linked_threads'][0]}"}
        return None

    def build_goal_context_block(self, context: dict) -> dict:
        goals = self.get_active_goals(context)
        if not goals:
            return {}
        return {"active_goal": goals[0]}
