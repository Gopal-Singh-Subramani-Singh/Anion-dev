#!/usr/bin/env python3
"""
anion_auth.py — Optional Google sign-in for Anion (desktop loopback OAuth).

Sign-in is **optional but advised**: the app works fully signed-out. When
the user signs in we store an OAuth refresh token under ~/.anion/auth/, and
they can later push their current Anion state to Google Drive (see
``anion_drive.py``).

Design notes:
  * Stdlib-only. We deliberately avoid pulling in
    ``google-auth-oauthlib`` because Anion's footprint is already heavy.
  * Bundled OAuth client_id (Anion-Desktop type). For "installed" / "desktop"
    OAuth clients Google explicitly supports embedding the client_id and
    its (non-secret) client_secret. Power users can override via env
    ``ANION_GOOGLE_CLIENT_ID`` / ``ANION_GOOGLE_CLIENT_SECRET``.
  * Loopback redirect: we don't run our own listener. Google redirects to
    ``http://127.0.0.1:<bridge-port>/api/auth/google/callback`` which the
    Anion HTTP bridge already serves; that endpoint forwards the
    ``code``+``state`` here via :meth:`AnionAuth.complete_pending`.
  * Token store is plain JSON with mode 0600. Adequate for a personal
    desktop tool; if you ship to multi-user systems wire in OS keyring.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from typing import Any
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from system.auth.session_manager import SessionManager

logger = logging.getLogger("anion.auth")

# ── Paths ────────────────────────────────────────────────────────────────

_AUTH_DIR = os.path.expanduser("~/.anion/auth")
_TOKEN_PATH = os.path.join(_AUTH_DIR, "google_token.json")
_PENDING_PATH = os.path.join(_AUTH_DIR, "google_pending.json")

# ── OAuth client (bundled placeholder — override via env in production) ──

# A bundled Google "Desktop" OAuth client. For desktop OAuth clients the
# client_secret is not actually treated as secret by Google; it's merely a
# weak identifier. Real builds should ship their own from Google Cloud
# Console and bake them in here, or set the env vars below.
_DEFAULT_CLIENT_ID = (
    os.environ.get("ANION_GOOGLE_CLIENT_ID")
    or "ANION_PLACEHOLDER.apps.googleusercontent.com"
)
_DEFAULT_CLIENT_SECRET = (
    os.environ.get("ANION_GOOGLE_CLIENT_SECRET")
    or "ANION_PLACEHOLDER_SECRET"
)

# Loopback redirect URI — must match what is registered in Google Cloud
# Console for the bundled client. We default to the Anion HTTP bridge's
# normal port, but allow override.
_BRIDGE_PORT = int(os.environ.get("ANION_HTTP_PORT", "9120"))
_REDIRECT_URI = os.environ.get(
    "ANION_GOOGLE_REDIRECT_URI",
    f"http://127.0.0.1:{_BRIDGE_PORT}/api/auth/google/callback",
)

# Scopes — keep minimal. Drive's appdata scope writes to a per-app hidden
# folder and never sees the user's main Drive content.
_DEFAULT_SCOPES = [
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/userinfo.profile",
    "https://www.googleapis.com/auth/drive.appdata",
]

_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
_TOKEN_URL = "https://oauth2.googleapis.com/token"
_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
_REVOKE_URL = "https://oauth2.googleapis.com/revoke"


# ── Helpers ──────────────────────────────────────────────────────────────


def _ensure_auth_dir() -> None:
    os.makedirs(_AUTH_DIR, exist_ok=True)
    try:
        os.chmod(_AUTH_DIR, 0o700)
    except Exception:
        pass


def _read_json(path: str) -> dict[str, Any]:
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return {}


def _write_json_secure(path: str, data: dict[str, Any]) -> None:
    _ensure_auth_dir()
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    try:
        os.chmod(tmp, 0o600)
    except Exception:
        pass
    os.replace(tmp, path)


def _clear_file(path: str) -> None:
    try:
        if os.path.exists(path):
            os.remove(path)
    except Exception:
        pass


def _http_post_form(url: str, fields: dict[str, str], timeout: float = 15.0) -> dict[str, Any]:
    body = urllib.parse.urlencode(fields).encode("utf-8")
    req = urllib.request.Request(
        url, data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _http_get_json(url: str, headers: dict[str, str] | None = None,
                   timeout: float = 10.0) -> dict[str, Any]:
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _client_configured() -> bool:
    """Whether the bundled or env-provided OAuth client looks real."""
    return (
        _DEFAULT_CLIENT_ID
        and "PLACEHOLDER" not in _DEFAULT_CLIENT_ID.upper()
        and _DEFAULT_CLIENT_SECRET
    )


# ── Engine ───────────────────────────────────────────────────────────────


class AnionAuth:
    """Google OAuth state for Anion. Singleton-ish via :func:`get_auth`."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._session_manager = SessionManager()

    # ── Public surface ──────────────────────────────────────────────────

    def status(self) -> dict[str, Any]:
        """Return the current sign-in state for ``GET /api/auth/me``."""
        token = self._session_manager.load_session()
        if not token:
            return {
                "signed_in": False,
                "client_configured": _client_configured(),
                "redirect_uri": _REDIRECT_URI,
            }
        return {
            "signed_in": True,
            "client_configured": _client_configured(),
            "email": token.get("email", ""),
            "name": token.get("name", ""),
            "picture": token.get("picture", ""),
            "scopes": token.get("scopes", []),
            "expires_at": token.get("expires_at", 0),
            "expired": token.get("expires_at", 0) and token["expires_at"] < time.time(),
            "redirect_uri": _REDIRECT_URI,
        }

    def start_flow(self) -> dict[str, Any]:
        """Begin OAuth — returns the URL the user should be sent to.

        We also try to open the system browser so the user doesn't have to
        click anything. The Anion HTTP bridge already accepts the loopback
        redirect at ``/api/auth/google/callback``.
        """
        if not _client_configured():
            return {
                "ok": False,
                "error": (
                    "Google OAuth client is not configured. Set "
                    "ANION_GOOGLE_CLIENT_ID and ANION_GOOGLE_CLIENT_SECRET, "
                    "or ship a bundled client."
                ),
            }

        state = secrets.token_urlsafe(24)
        params = {
            "client_id": _DEFAULT_CLIENT_ID,
            "redirect_uri": _REDIRECT_URI,
            "response_type": "code",
            "scope": " ".join(_DEFAULT_SCOPES),
            "access_type": "offline",
            "include_granted_scopes": "true",
            "prompt": "consent",
            "state": state,
        }
        auth_url = _AUTH_URL + "?" + urllib.parse.urlencode(params)

        # Persist the in-flight state so the callback can validate it even
        # if a different process serves the redirect.
        _write_json_secure(_PENDING_PATH, {
            "state": state,
            "started_at": time.time(),
            "scopes": _DEFAULT_SCOPES,
        })

        # Best effort — don't fail if we're headless.
        try:
            webbrowser.open_new_tab(auth_url)
        except Exception:
            pass

        return {
            "ok": True,
            "auth_url": auth_url,
            "redirect_uri": _REDIRECT_URI,
            "state": state,
        }

    def complete_pending(self, code: str, state: str) -> dict[str, Any]:
        """Called by the loopback handler with the freshly-issued code."""
        if not code:
            return {"ok": False, "error": "missing code"}
        pending = _read_json(_PENDING_PATH)
        if not pending or pending.get("state") != state:
            # Clear any stale pending state but reject the response.
            _clear_file(_PENDING_PATH)
            return {"ok": False, "error": "state mismatch — replay or stale"}

        try:
            tok = _http_post_form(_TOKEN_URL, {
                "code": code,
                "client_id": _DEFAULT_CLIENT_ID,
                "client_secret": _DEFAULT_CLIENT_SECRET,
                "redirect_uri": _REDIRECT_URI,
                "grant_type": "authorization_code",
            })
        except Exception as exc:
            logger.exception("token exchange failed")
            _clear_file(_PENDING_PATH)
            return {"ok": False, "error": f"token exchange failed: {exc}"}

        if "error" in tok:
            _clear_file(_PENDING_PATH)
            return {"ok": False, "error": tok.get("error_description") or tok["error"]}

        access = tok.get("access_token", "")
        refresh = tok.get("refresh_token", "")
        scope = tok.get("scope", "")
        expires_in = int(tok.get("expires_in", 0) or 0)

        # Get user info
        info = {}
        if access:
            try:
                info = _http_get_json(
                    _USERINFO_URL,
                    headers={"Authorization": f"Bearer {access}"},
                )
            except Exception:
                info = {}

        record = {
            "provider": "google",
            "access_token": access,
            "refresh_token": refresh,
            "scopes": scope.split() if isinstance(scope, str) else scope,
            "expires_at": time.time() + max(0, expires_in - 30),
            "access_token_expires_at": time.time() + max(0, expires_in - 30),
            "refresh_token_available": bool(refresh),
            "email": info.get("email", ""),
            "name": info.get("name", ""),
            "picture": info.get("picture", ""),
            "saved_at": time.time(),
        }
        self._session_manager.save_session(record)
        _clear_file(_PENDING_PATH)
        return {"ok": True, "email": record["email"], "name": record["name"]}

    def fail_pending(self, err: str) -> dict[str, Any]:
        """Called when the OAuth screen returned an ``error=...``."""
        _clear_file(_PENDING_PATH)
        return {"ok": False, "error": err}

    def access_token(self) -> str | None:
        """Return a valid access token, refreshing if needed.

        Used by ``anion_drive.py`` and any future Google API caller.
        """
        with self._lock:
            token = self._session_manager.load_session()
            if not token:
                return None
            if token.get("expires_at", 0) > time.time() + 10:
                return token.get("access_token") or None
            refresh = token.get("refresh_token", "")
            if not refresh:
                return token.get("access_token") or None
            try:
                tok = _http_post_form(_TOKEN_URL, {
                    "client_id": _DEFAULT_CLIENT_ID,
                    "client_secret": _DEFAULT_CLIENT_SECRET,
                    "refresh_token": refresh,
                    "grant_type": "refresh_token",
                })
            except Exception as exc:
                logger.warning("token refresh failed: %s", exc)
                return token.get("access_token") or None

            if "error" in tok:
                logger.warning("token refresh error: %s", tok.get("error"))
                return token.get("access_token") or None

            token["access_token"] = tok.get("access_token", token.get("access_token", ""))
            expires_in = int(tok.get("expires_in", 0) or 0)
            token["expires_at"] = time.time() + max(0, expires_in - 30)
            token["access_token_expires_at"] = token["expires_at"]
            self._session_manager.save_session(token)
            return token.get("access_token") or None

    def logout(self) -> dict[str, Any]:
        """Revoke and clear the local token store."""
        token = self._session_manager.load_session() or {}
        revoked = False
        if token.get("refresh_token") or token.get("access_token"):
            try:
                _http_post_form(_REVOKE_URL, {
                    "token": token.get("refresh_token") or token.get("access_token", ""),
                })
                revoked = True
            except Exception as exc:
                logger.debug("revoke failed: %s", exc)
        self._session_manager.clear_session()
        _clear_file(_PENDING_PATH)
        return {"ok": True, "revoked": revoked}


# ── Singleton accessor ───────────────────────────────────────────────────

_singleton: AnionAuth | None = None
_singleton_lock = threading.Lock()


def get_auth() -> AnionAuth:
    global _singleton
    with _singleton_lock:
        if _singleton is None:
            _singleton = AnionAuth()
        return _singleton


__all__ = ["AnionAuth", "get_auth"]
