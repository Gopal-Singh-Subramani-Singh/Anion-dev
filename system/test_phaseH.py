import pytest
from unittest.mock import MagicMock, patch
from assistant.anticipation import AnticipationEngine

def test_anticipation_resume_flow():
    engine = AnticipationEngine()
    context = {
        "active_file": "auth.py",
    }
    desktop_state = {
        "workspace": "frontend-dev",
        "active_app": "editor"
    }
    memory = {
        "recent_session": {
            "workspace": "frontend-dev",
            "unfinished_work": True,
            "files": ["auth.py", "login.tsx"]
        }
    }
    
    # Engine should predict resume flow since active file was in recent_session
    prediction = engine.predict(context, memory, [], desktop_state)
    assert prediction is not None
    assert prediction["prediction_kind"] == "resume_flow"
    assert "resume auth work" in prediction["suggestion_label"].lower()

def test_anticipation_debugging_continuation():
    engine = AnticipationEngine()
    context = {
        "active_file": "user.py",
    }
    desktop_state = {
        "workspace": "backend-dev"
    }
    memory = {
        "recent_errors": [{"error": "KeyError"}],
        "last_error_file": "user.py"
    }
    
    prediction = engine.predict(context, memory, [])
    assert prediction is not None
    assert prediction["prediction_kind"] == "debugging_continuation"
    assert "trace the failing path" in prediction["suggestion_label"].lower()

def test_anticipation_app_sequence():
    engine = AnticipationEngine()
    context = {}
    desktop_state = {
        "active_app": "editor"
    }
    memory = {
        "app_patterns": [
            {"from": "editor", "to": "terminal", "confidence": 0.8}
        ]
    }
    
    prediction = engine.predict(context, memory, [], desktop_state)
    assert prediction is not None
    assert prediction["prediction_kind"] == "app_sequence"
    assert "open terminal" in prediction["suggestion_label"].lower()

def test_anticipation_idle_resume():
    engine = AnticipationEngine()
    context = {}
    desktop_state = {
        "idle_recovery": True
    }
    memory = {
        "active_unfinished_work": True
    }
    
    prediction = engine.predict(context, memory, [], desktop_state)
    assert prediction is not None
    assert prediction["prediction_kind"] == "idle_resume"

def test_anticipation_build():
    engine = AnticipationEngine()
    context = {}
    desktop_state = {
        "cpu_spike": True,
        "active_app": "terminal"
    }
    memory = {}
    
    prediction = engine.predict(context, memory, [], desktop_state)
    assert prediction is not None
    assert prediction["prediction_kind"] == "build_anticipation"

def test_anticipation_focus_mode():
    engine = AnticipationEngine()
    context = {}
    desktop_state = {
        "rapid_switching": True,
        "window_count": 6
    }
    memory = {}
    
    prediction = engine.predict(context, memory, [], desktop_state)
    assert prediction is not None
    assert prediction["prediction_kind"] == "focus_mode"

def test_suppress_during_typing():
    engine = AnticipationEngine()
    context = {
        "active_file": "auth.py",
    }
    desktop_state = {
        "workspace": "frontend-dev",
        "active_app": "editor",
        "is_typing": True # Should suppress weak confidence
    }
    memory = {
        "recent_session": {
            "workspace": "frontend-dev",
            "unfinished_work": True,
            "files": ["auth.py"]
        }
    }
    
    # Resume flow has 0.85 confidence. If is_typing is true, we suppress if < 0.8
    # 0.85 is > 0.8, so it might not suppress. Let's test app sequence with 0.75 confidence.
    context2 = {}
    desktop_state2 = {
        "active_app": "editor",
        "is_typing": True
    }
    memory2 = {
        "app_patterns": [
            {"from": "editor", "to": "terminal", "confidence": 0.75}
        ]
    }
    
    prediction = engine.predict(context2, memory2, [], desktop_state2)
    assert prediction is None # Suppressed because 0.75 < 0.8 and typing

def test_cooldown():
    engine = AnticipationEngine()
    context = {}
    desktop_state = {
        "cpu_spike": True,
        "active_app": "terminal"
    }
    
    pred1 = engine.predict(context, {}, [], desktop_state)
    assert pred1 is not None
    
    pred2 = engine.predict(context, {}, [], desktop_state)
    assert pred2 is None # Cooldown kicks in

