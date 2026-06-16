import json
import os
import stat
from pathlib import Path

# Fallback session file
CONFIG_DIR = Path.home() / ".config" / "anion"
SESSION_FILE = CONFIG_DIR / "session.json"

class SessionManager:
    """Manages secure session persistence for Anion."""
    
    def __init__(self):
        self._session_cache = None

    def _ensure_dir(self):
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)

    def save_session(self, session: dict) -> dict:
        self._session_cache = session
        self._ensure_dir()
        
        # Write securely
        with open(SESSION_FILE, "w") as f:
            json.dump(session, f, indent=2)
            
        # Ensure 0600 permissions
        os.chmod(SESSION_FILE, stat.S_IRUSR | stat.S_IWUSR)
        return session

    def load_session(self) -> dict | None:
        if self._session_cache:
            return self._session_cache
            
        if not SESSION_FILE.exists():
            return None
            
        try:
            with open(SESSION_FILE, "r") as f:
                self._session_cache = json.load(f)
            return self._session_cache
        except Exception:
            return None

    def is_session_valid(self) -> bool:
        session = self.load_session()
        if not session:
            return False
            
        # In a real implementation we would check access_token_expires_at
        # For now, we assume if we have a refresh_token or token it's valid
        if session.get("refresh_token_available", False):
            return True
            
        # Fallback simplistic check
        return "user_id" in session or "email" in session

    def refresh_session_if_needed(self) -> dict:
        session = self.load_session()
        if not session:
            return {}
            
        # Simulated refresh logic
        # In a real scenario, check token expiry and use refresh_token
        session["last_validated"] = "refreshed"
        self.save_session(session)
        return session

    def clear_session(self) -> dict:
        self._session_cache = None
        if SESSION_FILE.exists():
            try:
                os.remove(SESSION_FILE)
            except OSError:
                pass
        return {}
