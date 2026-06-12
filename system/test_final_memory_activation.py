def test_memory_retrieved_for_relevant_context():
    from assistant.memory_activation import MemoryActivationEngine
    engine = MemoryActivationEngine()
    memories = engine.retrieve_relevant_memory({"memories": [{"content": "x"}]})
    assert len(memories) == 1

def test_memory_suggestions_generated():
    from assistant.memory_activation import MemoryActivationEngine
    engine = MemoryActivationEngine()
    sugg = engine.generate_memory_based_suggestion({"memories": [{"content": "x"}]})
    assert sugg is not None
    assert sugg["type"] == "resume"
