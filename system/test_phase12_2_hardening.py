import pytest
import json
import time
from pydbus import SessionBus

@pytest.fixture(scope="module")
def bus():
    return SessionBus()

def test_app_launch_normalization(bus):
    intent_srv = bus.get("org.anion.v1.Intent")
    
    # 1. "open vs code"
    res1 = json.loads(intent_srv.CreatePlan("open vs code"))
    assert res1.get("intent_class") == "system"
    assert res1["steps"][0]["tool"] == "system.run_safe_command"
    assert res1["steps"][0]["args"]["command"] == "code"
    assert res1.get("normalized_input") == "open code"

    # 2. "open code" (should work identically)
    res2 = json.loads(intent_srv.CreatePlan("open code"))
    assert res2["steps"][0]["args"]["command"] == "code"

    # 3. "open browser" -> xdg-open https://google.com
    res3 = json.loads(intent_srv.CreatePlan("open browser"))
    assert res3["steps"][0]["args"]["command"] == "xdg-open https://google.com"

def test_app_launch_missing_executable(bus):
    intent_srv = bus.get("org.anion.v1.Intent")
    # "open non_existent_app_1234"
    res = json.loads(intent_srv.CreatePlan("open non_existent_app_1234"))
    assert res.get("intent") == "I recognized the app, but I couldn't find a valid launcher."
    assert len(res.get("steps", [])) == 0

def test_semantic_query_routing(bus):
    # Chat method should intercept semantic queries without LLM dependency
    assistant_srv = bus.get("org.anion.v1.Assistant")
    res_str = assistant_srv.Chat("show related files")
    res = json.loads(res_str)
    
    # It should classify as query
    assert res.get("type") in ("query", "hybrid")
    # If no context is available, it might fallback to "I don't have enough context."
    # We just ensure it doesn't return LLM hallucination for this specific query
    content = res.get("content", "")
    assert "Here are the related files" in content or "I don't have enough context" in content

def test_hybrid_flow_splitting(bus):
    assistant_srv = bus.get("org.anion.v1.Assistant")
    res_str = assistant_srv.Chat("show related files and open them")
    res = json.loads(res_str)
    
    assert res.get("type") == "hybrid"
    content = res.get("content", "")
    assert "Here are the related files" in content or "I don't have enough context" in content
    
    # If it had context, it would generate an executable plan
    plan = res.get("plan")
    if plan:
        assert plan.get("intent") == "Open related files (Deterministic)"
        assert len(plan.get("steps", [])) > 0
        assert plan["steps"][0]["tool"] == "system.run_safe_command"

if __name__ == "__main__":
    pytest.main(["-v", "test_phase12_2_hardening.py"])
