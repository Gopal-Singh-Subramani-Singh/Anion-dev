def test_suggestions_use_active_goal_and_memory():
    from assistant.dynamic_suggestions import DynamicSuggestionEngine
    engine = DynamicSuggestionEngine()
    suggs = engine.refresh({"goals": [{"title": "test"}]})
    assert len(suggs) > 0
    assert "source" in suggs[0]
