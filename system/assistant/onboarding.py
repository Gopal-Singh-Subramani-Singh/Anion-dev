import json
import os
from pathlib import Path
from datetime import datetime

CONFIG_DIR = Path.home() / ".config" / "anion"
ONBOARDING_FILE = CONFIG_DIR / "onboarding.json"

def _ensure_dir():
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)

def get_onboarding_state() -> dict:
    if ONBOARDING_FILE.exists():
        try:
            with open(ONBOARDING_FILE, "r") as f:
                return json.load(f)
        except Exception:
            pass
    return {
        "welcome_seen": False,
        "onboarding_completed": False,
        "completed_at": None,
        "app_version": "1.0.0",
        "last_shown_version": "0.0.0"
    }

def _save_state(state: dict):
    _ensure_dir()
    with open(ONBOARDING_FILE, "w") as f:
        json.dump(state, f, indent=2)

def mark_welcome_seen():
    state = get_onboarding_state()
    state["welcome_seen"] = True
    state["onboarding_completed"] = True
    state["completed_at"] = datetime.utcnow().isoformat() + "Z"
    state["last_shown_version"] = state["app_version"]
    _save_state(state)

def mark_onboarding_completed():
    state = get_onboarding_state()
    state["onboarding_completed"] = True
    state["completed_at"] = datetime.utcnow().isoformat() + "Z"
    _save_state(state)

def reset_onboarding():
    state = get_onboarding_state()
    state["welcome_seen"] = False
    state["onboarding_completed"] = False
    state["completed_at"] = None
    state["last_shown_version"] = "0.0.0"
    _save_state(state)

def should_show_welcome_card() -> bool:
    state = get_onboarding_state()
    if not state.get("welcome_seen", False):
        return True
    if not state.get("onboarding_completed", False):
        return True
    
    required_migration_version = "1.0.0"
    last_shown = state.get("last_shown_version", "0.0.0")
    
    def version_tuple(v):
        try:
            return tuple(map(int, (v.split("."))))
        except Exception:
            return (0,0,0)
            
    if version_tuple(required_migration_version) > version_tuple(last_shown):
        return True
        
    return False
