def test_dismissed_suggestions_enter_cooldown():
    from assistant.dynamic_suggestions import DynamicSuggestionEngine
    engine = DynamicSuggestionEngine()
    engine.mark_dismissed("continue_semantic_thread_ux")
    cand = engine.generate_candidates({})
    suppressed = engine.suppress_candidate(cand[0], {})
    assert suppressed is True
