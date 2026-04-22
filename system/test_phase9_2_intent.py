import json
import sqlite3
import pytest
from unittest.mock import MagicMock, patch

from anion_intent import AnionIntentService

class DummyBus:
    def get(self, name):
        mock = MagicMock()
        if name == "org.anion.v1.Context":
            mock.GetRecentContexts.return_value = ""
        elif name == "org.anion.v1.Search":
            mock.Search.return_value = ""
        elif name == "org.anion.v1.Workspace":
            mock.GetActiveWorkspace.return_value = "{}"
        elif name == "org.anion.v1.Memory":
            mock.GetRelevantFacts.return_value = "[]"
        return mock

@pytest.fixture
def intent_service():
    # Use in-memory DB for tests
    with patch('anion_intent.DB_PATH', ':memory:'):
        bus = DummyBus()
        service = AnionIntentService(bus)
        yield service

def test_normalization_and_mapping(intent_service):
    # Testing "open vs code" -> "open code" via mapping and fast path
    plan_json = intent_service.CreatePlan("open vs code")
    plan = json.loads(plan_json)
    
    # Due to APP_MAPPING, "vs code" becomes "code"
    # Fast path matches "open code" -> app_name="code"
    assert "code" in plan["intent"]
    assert plan["intent_class"] == "system"
    assert len(plan["steps"]) == 1
    assert plan["steps"][0]["tool"] == "system.run_safe_command"
    assert plan["steps"][0]["args"]["command"] == "code"

    # Testing whitespace normalization
    plan_json2 = intent_service.CreatePlan("  open   browser  ")
    plan2 = json.loads(plan_json2)
    assert plan2["steps"][0]["tool"] == "system.run_safe_command"
    assert plan2["steps"][0]["args"]["command"] == "xdg-open http://"

def test_fastpath_matching_variations(intent_service):
    commands = ["launch terminal", "start terminal", "run terminal"]
    for cmd in commands:
        plan = json.loads(intent_service.CreatePlan(cmd))
        assert plan["steps"][0]["tool"] == "system.run_safe_command"
        assert plan["steps"][0]["args"]["command"] == "gnome-terminal"

def test_llm_fallback_valid(intent_service):
    # Mock gateway to return valid structured output
    with patch('anion_ollama.get_gateway') as mock_get_gateway:
        mock_gw = MagicMock()
        mock_result = MagicMock()
        mock_result.ok = True
        mock_result.fallback_used = False
        mock_result.output = '''{
            "intent": "Read a file",
            "intent_class": "filesystem",
            "steps": [{"tool": "fs.open_file", "args": {"path": "/tmp/test.txt"}}]
        }'''
        mock_gw.generate.return_value = mock_result
        mock_get_gateway.return_value = mock_gw

        plan = json.loads(intent_service.CreatePlan("read the test file"))
        assert plan["intent"] == "Read a file"
        assert plan["steps"][0]["tool"] == "fs.open_file"
        assert plan["steps"][0]["args"]["path"] == "/tmp/test.txt"

def test_llm_fallback_invalid_schema(intent_service):
    # Mock gateway to return invalid schema
    with patch('anion_ollama.get_gateway') as mock_get_gateway:
        mock_gw = MagicMock()
        mock_result = MagicMock()
        mock_result.ok = True
        mock_result.fallback_used = False
        mock_result.output = '''{
            "some_key": "some_value"
        }''' # Missing intent and steps
        mock_gw.generate.return_value = mock_result
        mock_get_gateway.return_value = mock_gw

        plan = json.loads(intent_service.CreatePlan("do something weird"))
        assert plan["intent"] == "I couldn't determine how to perform that action."
        assert len(plan["steps"]) == 0

def test_plan_validation_empty_plan(intent_service):
    with patch('anion_ollama.get_gateway') as mock_get_gateway:
        mock_gw = MagicMock()
        mock_result = MagicMock()
        mock_result.ok = True
        mock_result.fallback_used = False
        mock_result.output = '''{
            "intent": "Empty action",
            "intent_class": "system",
            "steps": []
        }'''
        mock_gw.generate.return_value = mock_result
        mock_get_gateway.return_value = mock_gw

        plan = json.loads(intent_service.CreatePlan("empty plan test"))
        assert plan["intent"] == "I couldn't determine how to perform that action."
        assert len(plan["steps"]) == 0

def test_plan_validation_invalid_tool(intent_service):
    with patch('anion_ollama.get_gateway') as mock_get_gateway:
        mock_gw = MagicMock()
        mock_result = MagicMock()
        mock_result.ok = True
        mock_result.fallback_used = False
        mock_result.output = '''{
            "intent": "Invalid tool test",
            "intent_class": "system",
            "steps": [{"tool": "system.do_magic", "args": {}}]
        }'''
        mock_gw.generate.return_value = mock_result
        mock_get_gateway.return_value = mock_gw

        plan = json.loads(intent_service.CreatePlan("use magic"))
        # Due to invalid tool "system.do_magic", it should be blocked and return safe fallback
        assert plan["intent"] == "I couldn't determine how to perform that action."
        assert len(plan["steps"]) == 0
