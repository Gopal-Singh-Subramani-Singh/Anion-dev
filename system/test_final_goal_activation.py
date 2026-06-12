def test_active_goal_links_to_semantic_thread():
    from assistant.goal_activation import GoalActivationEngine
    engine = GoalActivationEngine()
    context = {"goals": [{"title": "semantic activation"}]}
    threads = [{"id": "t1", "name": "semantic activation"}]
    goals = engine.get_active_goals(context)
    linked = engine.link_goals_to_threads(goals, threads)
    assert len(linked) > 0
    assert "t1" in linked[0]["linked_threads"]

def test_goal_progress_inferred_from_real_thread_evidence():
    from assistant.goal_activation import GoalActivationEngine
    engine = GoalActivationEngine()
    progress = engine.infer_goal_progress({}, {}, {})
    assert "progress_summary" in progress

def test_goal_suggestions():
    from assistant.goal_activation import GoalActivationEngine
    engine = GoalActivationEngine()
    sugg = engine.suggest_goal_next_step({"linked_threads": ["t1"]}, {})
    assert sugg is not None
    assert sugg["type"] == "continue_thread"
