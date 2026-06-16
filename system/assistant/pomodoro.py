import json
import os
import time
from pathlib import Path

DATA_DIR = Path.home() / ".local" / "share" / "anion"
STATE_FILE = DATA_DIR / "pomodoro_state.json"

CONFIG_DIR = Path.home() / ".config" / "anion"
CONFIG_FILE = CONFIG_DIR / "pomodoro.json"

class PomodoroEngine:
    def __init__(self):
        self._config = self._load_config()
        self._state = self._load_state()

    def _ensure_dirs(self):
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)

    def _load_config(self):
        default = {
            "work_minutes": 25,
            "short_break_minutes": 5,
            "long_break_minutes": 15,
            "rounds_before_long_break": 4,
            "auto_start_breaks": False,
            "auto_start_focus": False,
            "sound_enabled": True,
            "voice_enabled": False,
            "link_to_current_work": True
        }
        if CONFIG_FILE.exists():
            try:
                with open(CONFIG_FILE, "r") as f:
                    data = json.load(f)
                    default.update(data)
            except Exception:
                pass
        return default

    def _save_config(self):
        self._ensure_dirs()
        with open(CONFIG_FILE, "w") as f:
            json.dump(self._config, f, indent=2)

    def _load_state(self):
        default = {
            "running": False,
            "paused": False,
            "phase": "focus",
            "remaining_seconds": self._config["work_minutes"] * 60,
            "current_round": 1,
            "total_rounds": self._config["rounds_before_long_break"],
            "linked_thread": "",
            "linked_goal": "",
            "last_tick": time.time()
        }
        if STATE_FILE.exists():
            try:
                with open(STATE_FILE, "r") as f:
                    data = json.load(f)
                    # Adjust remaining time if running
                    if data.get("running") and not data.get("paused"):
                        elapsed = time.time() - data.get("last_tick", time.time())
                        data["remaining_seconds"] = max(0, data.get("remaining_seconds", 0) - elapsed)
                    default.update(data)
            except Exception:
                pass
        default["last_tick"] = time.time()
        return default

    def _save_state(self):
        self._ensure_dirs()
        self._state["last_tick"] = time.time()
        with open(STATE_FILE, "w") as f:
            json.dump(self._state, f, indent=2)

    def start(self, config: dict | None = None) -> dict:
        if config:
            self.update_config(config)
            
        self._state["running"] = True
        self._state["paused"] = False
        self._state["last_tick"] = time.time()
        self._save_state()
        return self.status()

    def pause(self) -> dict:
        self.tick() # update remaining
        self._state["paused"] = True
        self._state["running"] = True
        self._save_state()
        return self.status()

    def resume(self) -> dict:
        self._state["paused"] = False
        self._state["running"] = True
        self._state["last_tick"] = time.time()
        self._save_state()
        return self.status()

    def reset(self) -> dict:
        self._state = {
            "running": False,
            "paused": False,
            "phase": "focus",
            "remaining_seconds": self._config["work_minutes"] * 60,
            "current_round": 1,
            "total_rounds": self._config["rounds_before_long_break"],
            "linked_thread": self._state.get("linked_thread", ""),
            "linked_goal": self._state.get("linked_goal", ""),
            "last_tick": time.time()
        }
        self._save_state()
        return self.status()

    def skip(self) -> dict:
        self._transition_phase()
        return self.status()

    def _transition_phase(self):
        phase = self._state["phase"]
        if phase == "focus":
            if self._state["current_round"] >= self._state["total_rounds"]:
                self._state["phase"] = "long_break"
                self._state["remaining_seconds"] = self._config["long_break_minutes"] * 60
                self._state["current_round"] = 1
            else:
                self._state["phase"] = "short_break"
                self._state["remaining_seconds"] = self._config["short_break_minutes"] * 60
            
            if not self._config["auto_start_breaks"]:
                self._state["paused"] = True
        else:
            self._state["phase"] = "focus"
            self._state["remaining_seconds"] = self._config["work_minutes"] * 60
            if phase == "short_break":
                self._state["current_round"] += 1
                
            if not self._config["auto_start_focus"]:
                self._state["paused"] = True

        self._state["last_tick"] = time.time()
        self._save_state()

    def status(self) -> dict:
        self.tick()
        status_dict = dict(self._state)
        # remove internal last_tick
        status_dict.pop("last_tick", None)
        status_dict["remaining_seconds"] = int(status_dict["remaining_seconds"])
        return status_dict

    def update_config(self, config: dict) -> dict:
        self._config.update(config)
        self._save_config()
        # Update total rounds if changed and we are before it
        self._state["total_rounds"] = self._config["rounds_before_long_break"]
        return self.status()

    def tick(self) -> dict:
        if not self._state["running"] or self._state["paused"]:
            return self._state

        now = time.time()
        elapsed = now - self._state["last_tick"]
        self._state["last_tick"] = now
        
        self._state["remaining_seconds"] -= elapsed
        if self._state["remaining_seconds"] <= 0:
            self._state["remaining_seconds"] = 0
            self._transition_phase()

        self._save_state()
        return self._state
