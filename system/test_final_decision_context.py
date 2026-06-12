def test_decision_context_includes_goal_memory_thread():
    from assistant.decision_context import DecisionContextBuilder
    builder = DecisionContextBuilder()
    ctx = builder.build("test")
    assert "active_goal" in ctx
    assert "relevant_memories" in ctx
    assert "active_thread" in ctx
