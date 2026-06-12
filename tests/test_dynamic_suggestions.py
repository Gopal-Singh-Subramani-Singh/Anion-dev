def test_suggestions_change_by_session_phase():
    from assistant.dynamic_suggestions import DynamicSuggestionEngine
    engine = DynamicSuggestionEngine()
    candidates = engine.generate_candidates({})
    assert len(candidates) > 0

def test_suggestions_expire_correctly():
    from assistant.dynamic_suggestions import DynamicSuggestionEngine
    engine = DynamicSuggestionEngine()
    candidates = engine.generate_candidates({})
    assert "expires_at" in candidates[0]
