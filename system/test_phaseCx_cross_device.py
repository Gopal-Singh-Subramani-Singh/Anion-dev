import os
import sys
import sqlite3
import time
import json
import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from assistant.cross_device import CrossDeviceEngine
from assistant.suggestions_v2 import SuggestionEngineV2, SuggestionV2
from semantic_threads import SemanticThreadEngine

@pytest.fixture
def conn():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    yield c
    c.close()

def test_resume_detection(conn):
    engine = CrossDeviceEngine(conn)
    # mock different device ID
    original_device_id = engine.device_id
    engine.device_id = "device_laptop"
    
    # log activity on laptop
    engine.record_thread_activity("thread_1", {
        "files": ["main.py"],
        "confidence": 0.9
    })
    
    # switch back to desktop
    engine.device_id = "device_desktop"
    
    # detect resume
    resume = engine.detect_cross_device_resume({"thread_id": "thread_1", "confidence": 0.8})
    assert resume is not None
    assert resume["thread"] == "thread_1"
    assert resume["files"] == ["main.py"]

def test_conflict_detection(conn):
    engine = CrossDeviceEngine(conn)
    
    # laptop activity
    engine.device_id = "device_laptop"
    engine.record_thread_activity("thread_1", {"files": ["laptop_only.py"]})
    
    # desktop activity
    engine.device_id = "device_desktop"
    engine.record_thread_activity("thread_1", {"files": ["desktop_only.py"]})
    
    conflict = engine.detect_cross_device_conflict("thread_1")
    assert conflict is not None
    assert "laptop_only.py" in conflict["other_files"]
    assert "desktop_only.py" in conflict["local_files"]
    
def test_confidence_gating(conn):
    engine = CrossDeviceEngine(conn)
    engine.device_id = "device_laptop"
    
    # Record activity very long ago to trigger confidence suppression
    now = time.time()
    # Manual insert to fake time
    with conn:
        conn.execute(
            "INSERT INTO cross_device_activity (thread_id, device_id, last_active, files, actions, confidence) VALUES (?, ?, ?, ?, ?, ?)",
            ("thread_weak", "device_laptop", now - 3600*24, json.dumps(["main.py"]), "[]", 0.1)
        )
        
    engine.device_id = "device_desktop"
    resume = engine.detect_cross_device_resume({"thread_id": "thread_weak", "confidence": 0.1})
    assert resume is None

def test_suggestion_boosting():
    engine = SuggestionEngineV2()
    # Build a cross-device candidate
    candidate = SuggestionV2(
        label="Continue test",
        action_type="prefill",
        payload="Continue test",
        score=0.5,
        source="activation_cross_device",
        relevance=0.5,
        recency=0.5,
        repetition=0.5
    )
    score = engine._compute_score(candidate)
    # base score (0.5*0.4 + 0.5*0.2 + 0.5*0.2) = 0.2 + 0.1 + 0.1 = 0.4
    # Boost is +0.3 => 0.7
    assert score > 0.65

def test_resume_flow_prioritization(conn):
    # Need event logger mock
    import threading
    lock = threading.RLock()
    thread_engine = SemanticThreadEngine(conn, lock)
    
    now = time.time()
    thread_engine._create_thread_from_files(["file1"], {"file1": "/path/to/file1"}, {}, now)
    threads = thread_engine.list_threads()
    assert len(threads) > 0
    t_id = threads[0]["thread_id"]
    
    # Inject cross-device activity
    cd_engine = CrossDeviceEngine(conn)
    cd_engine.device_id = "device_laptop"
    cd_engine.record_thread_activity(t_id, {"files": ["/path/to/file1"]})
    cd_engine.device_id = "device_desktop"
    
    active = thread_engine.get_active_thread({"workspace": ""})
    assert active is not None
    assert active["thread_id"] == t_id
