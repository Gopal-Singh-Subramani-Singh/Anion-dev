#!/usr/bin/env python3
"""
user_profile.py — Phase Cx-Cloud: User identity bridge

Stores the Firebase user profile locally so the Python backend knows
who is signed in. The frontend pushes profile data via POST /api/auth/sync.

The profile is persisted to ~/.anion/user_profile.json and cached in-process.

Offline-first: if no user is signed in, get_current_user() returns None
and the entire system continues to work — sync is simply disabled.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from typing import Any

logger = logging.getLogger("anion-user-profile")

_lock = threading.RLock()
_cached_profile: dict[str, Any] | None = None
_profile_loaded = False


def _profile_path() -> str:
    home = os.environ.get("ANION_HOME") or os.path.expanduser("~/.anion")
    os.makedirs(home, exist_ok=True)
    return os.path.join(home, "user_profile.json")


def get_current_user() -> dict[str, Any] | None:
    """Return the current Firebase user profile, or None if not signed in.

    Shape: { uid, email, display_name, photo_url, id_token, updated_at }
    """
    global _cached_profile, _profile_loaded
    with _lock:
        if _profile_loaded:
            return _cached_profile
        # Try loading from disk
        path = _profile_path()
        if os.path.exists(path):
            try:
                with open(path) as f:
                    _cached_profile = json.load(f)
                _profile_loaded = True
                return _cached_profile
            except Exception as e:
                logger.debug("Failed to load user profile: %s", e)
        _profile_loaded = True
        return None


def set_current_user(
    uid: str,
    email: str,
    display_name: str = "",
    photo_url: str = "",
    id_token: str = "",
) -> dict[str, Any]:
    """Store user profile from Firebase Auth (called by /api/auth/sync)."""
    global _cached_profile, _profile_loaded
    profile = {
        "uid": uid,
        "email": email,
        "display_name": display_name,
        "photo_url": photo_url,
        "id_token": id_token,
        "updated_at": time.time(),
    }
    with _lock:
        _cached_profile = profile
        _profile_loaded = True
        try:
            path = _profile_path()
            with open(path, "w") as f:
                json.dump(profile, f, indent=2)
        except Exception as e:
            logger.warning("Failed to persist user profile: %s", e)
    logger.info("User profile updated: %s (%s)", display_name or email, uid[:8])
    return profile


def update_id_token(id_token: str) -> None:
    """Refresh the cached ID token without rewriting the full profile."""
    global _cached_profile
    with _lock:
        if _cached_profile:
            _cached_profile["id_token"] = id_token
            _cached_profile["updated_at"] = time.time()
            try:
                path = _profile_path()
                with open(path, "w") as f:
                    json.dump(_cached_profile, f, indent=2)
            except Exception:
                pass


def clear_user() -> None:
    """Sign out — clear cached profile and delete persisted file."""
    global _cached_profile, _profile_loaded
    with _lock:
        _cached_profile = None
        _profile_loaded = True
        path = _profile_path()
        if os.path.exists(path):
            try:
                os.remove(path)
            except Exception:
                pass
    logger.info("User profile cleared (signed out)")


def is_signed_in() -> bool:
    """Quick check if a user is signed in."""
    user = get_current_user()
    return user is not None and bool(user.get("uid"))


def get_uid() -> str | None:
    """Convenience: return UID or None."""
    user = get_current_user()
    return user.get("uid") if user else None


def get_id_token() -> str | None:
    """Convenience: return the Firebase ID token for API calls."""
    user = get_current_user()
    return user.get("id_token") if user else None
