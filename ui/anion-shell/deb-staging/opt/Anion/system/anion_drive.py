#!/usr/bin/env python3
"""
anion_drive.py — Manual "push current state to Drive" for Anion.

Single button, single file: bundles the user's current Anion state
(vault notes, memory DB, role assignments) into a tar.gz and uploads it
to Google Drive's hidden ``appDataFolder``. The folder is per-app and
invisible from the user's main Drive UI, so this never clutters anything.

Usage from the HTTP bridge::

    from anion_drive import get_drive
    get_drive().push_state(note="end of day")

Authentication is delegated entirely to ``anion_auth.AnionAuth`` (Google
sign-in is optional but advised; ``push_state`` returns a clear error if
the user isn't signed in).
"""

from __future__ import annotations

import json
import logging
import os
import tarfile
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from typing import Any

logger = logging.getLogger("anion.drive")

# ── Snapshot inputs ──────────────────────────────────────────────────────

# Directories / files to include in the snapshot. Missing paths are
# skipped silently so the call never fails just because a user hasn't
# created their vault yet.
def _candidate_paths() -> list[str]:
    home = os.path.expanduser("~")
    here = os.path.dirname(os.path.abspath(__file__))
    repo_root = os.path.dirname(here)
    return [
        os.path.expanduser("~/.anion/model_roles.json"),
        os.path.expanduser("~/.anion/google_token.json"),  # NOT included — explicit skip below
        os.path.join(repo_root, "aria", "vault"),
        os.path.join(repo_root, "aria", "data", "aria.sqlite"),
    ]


_TOKEN_LIKE = ("google_token.json", "google_pending.json")


# ── Drive API helpers ────────────────────────────────────────────────────

_DRIVE_UPLOAD = "https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart"
_DRIVE_LIST = "https://www.googleapis.com/drive/v3/files"
_DRIVE_ABOUT = "https://www.googleapis.com/drive/v3/about?fields=user(emailAddress,displayName)"


def _multipart_body(metadata: dict[str, Any], data: bytes,
                    boundary: str = "anion_boundary_xyz") -> tuple[bytes, str]:
    """Build a tiny multipart/related body for the Drive multipart upload.

    Returns ``(body, content_type)``.
    """
    parts: list[bytes] = []
    parts.append(f"--{boundary}\r\n".encode())
    parts.append(b"Content-Type: application/json; charset=UTF-8\r\n\r\n")
    parts.append(json.dumps(metadata).encode("utf-8"))
    parts.append(b"\r\n")
    parts.append(f"--{boundary}\r\n".encode())
    parts.append(b"Content-Type: application/gzip\r\n\r\n")
    parts.append(data)
    parts.append(f"\r\n--{boundary}--\r\n".encode())
    body = b"".join(parts)
    return body, f"multipart/related; boundary={boundary}"


def _build_snapshot() -> tuple[str, int, dict[str, Any]]:
    """Bundle the candidate paths into a temp tar.gz.

    Returns ``(path, size_bytes, manifest)``.
    """
    fd, path = tempfile.mkstemp(prefix="anion-state-", suffix=".tar.gz")
    os.close(fd)

    manifest: dict[str, Any] = {
        "created_at": time.time(),
        "host": os.uname().nodename if hasattr(os, "uname") else "",
        "files": [],
    }

    with tarfile.open(path, "w:gz") as tar:
        for src in _candidate_paths():
            if any(src.endswith(banned) for banned in _TOKEN_LIKE):
                # Never push auth tokens to Drive.
                continue
            if not os.path.exists(src):
                continue
            try:
                arcname = os.path.relpath(src, os.path.expanduser("~")) \
                    if src.startswith(os.path.expanduser("~")) else os.path.basename(src)
                tar.add(src, arcname=arcname)
                manifest["files"].append({
                    "src": src,
                    "arcname": arcname,
                    "is_dir": os.path.isdir(src),
                })
            except Exception as exc:
                logger.warning("snapshot: skipped %s: %s", src, exc)

    size = os.path.getsize(path)
    return path, size, manifest


# ── Engine ───────────────────────────────────────────────────────────────


class AnionDrive:
    """Manual snapshot push to Drive's appDataFolder."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._last_push: dict[str, Any] | None = None

    # ── Public surface ──────────────────────────────────────────────────

    def status(self) -> dict[str, Any]:
        from anion_auth import get_auth
        auth_state = get_auth().status()
        out: dict[str, Any] = {
            "available": bool(auth_state.get("signed_in")),
            "signed_in": bool(auth_state.get("signed_in")),
            "email": auth_state.get("email", ""),
            "last_push": self._last_push,
        }
        if not out["signed_in"]:
            out["hint"] = "Sign in with Google to enable Drive push."
        return out

    def push_state(self, note: str = "") -> dict[str, Any]:
        """Bundle current state and upload to Drive's appDataFolder."""
        with self._lock:
            from anion_auth import get_auth
            auth = get_auth()
            token = auth.access_token()
            if not token:
                return {
                    "ok": False,
                    "error": "Not signed in to Google. Open Settings → Sign in.",
                }

            try:
                snap_path, size, manifest = _build_snapshot()
            except Exception as exc:
                logger.exception("snapshot build failed")
                return {"ok": False, "error": f"snapshot build failed: {exc}"}

            try:
                with open(snap_path, "rb") as f:
                    data = f.read()
            except Exception as exc:
                return {"ok": False, "error": f"snapshot read failed: {exc}"}
            finally:
                try:
                    os.remove(snap_path)
                except Exception:
                    pass

            ts = time.strftime("%Y%m%d-%H%M%S")
            filename = f"anion-state-{ts}.tar.gz"
            metadata = {
                "name": filename,
                "parents": ["appDataFolder"],
                "mimeType": "application/gzip",
                "description": (note or "Manual push from Anion"),
                "appProperties": {
                    "anion_version": "1",
                    "files_count": str(len(manifest["files"])),
                    "created_at": str(int(manifest["created_at"])),
                },
            }

            body, content_type = _multipart_body(metadata, data)
            req = urllib.request.Request(
                _DRIVE_UPLOAD, data=body,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": content_type,
                    "Content-Length": str(len(body)),
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=120) as resp:
                    resp_data = json.loads(resp.read().decode("utf-8", errors="replace"))
            except Exception as exc:
                logger.exception("drive upload failed")
                return {"ok": False, "error": f"drive upload failed: {exc}"}

            self._last_push = {
                "file_id": resp_data.get("id", ""),
                "filename": filename,
                "size_bytes": size,
                "files_count": len(manifest["files"]),
                "note": note,
                "uploaded_at": time.time(),
            }
            return {"ok": True, "data": dict(self._last_push)}

    def list_pushes(self, limit: int = 20) -> dict[str, Any]:
        """List previous pushes from the appDataFolder."""
        from anion_auth import get_auth
        token = get_auth().access_token()
        if not token:
            return {"ok": False, "error": "Not signed in to Google."}

        params = {
            "spaces": "appDataFolder",
            "fields": "files(id,name,size,createdTime,modifiedTime,description)",
            "pageSize": str(max(1, min(100, limit))),
            "orderBy": "createdTime desc",
        }
        url = _DRIVE_LIST + "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(
            url, headers={"Authorization": f"Bearer {token}"},
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            return {"ok": True, "data": data.get("files", [])}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}


# ── Singleton accessor ───────────────────────────────────────────────────

_singleton: AnionDrive | None = None
_singleton_lock = threading.Lock()


def get_drive() -> AnionDrive:
    global _singleton
    with _singleton_lock:
        if _singleton is None:
            _singleton = AnionDrive()
        return _singleton


__all__ = ["AnionDrive", "get_drive"]
