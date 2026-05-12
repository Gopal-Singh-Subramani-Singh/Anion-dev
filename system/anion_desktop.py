#!/usr/bin/env python3
"""
anion_desktop.py — Phase G: Desktop State Model + Window Manager Abstraction

Core desktop environment layer that provides:
  1. Structured desktop state model (workspaces, windows, geometry)
  2. Window manager abstraction (sway/i3 IPC → X11/wmctrl fallback)
  3. Cached, updatable state accessible to:
     - request_router
     - insight engine
     - prompt builder
     - action safety layer

Design:
  - Single WindowManager class wraps all WM calls
  - DesktopState is a cached structured representation
  - All subprocess calls go through WindowManager only
  - Thread-safe via lock
"""

import json
import logging
import os
import subprocess
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("anion-desktop")


# ── Data Models ──────────────────────────────────────────────────────────────

@dataclass
class WindowInfo:
    """A single window in the desktop."""
    id: str = ""
    app: str = ""
    title: str = ""
    focused: bool = False
    geometry: Dict[str, int] = field(default_factory=dict)  # x, y, width, height
    workspace: str = ""
    pid: int = 0
    urgent: bool = False
    floating: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "app": self.app,
            "title": self.title,
            "focused": self.focused,
            "geometry": self.geometry,
            "workspace": self.workspace,
            "pid": self.pid,
            "urgent": self.urgent,
            "floating": self.floating,
        }


@dataclass
class WorkspaceInfo:
    """A workspace with its windows."""
    name: str = ""
    focused: bool = False
    windows: List[WindowInfo] = field(default_factory=list)
    output: str = ""  # monitor name
    visible: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "focused": self.focused,
            "windows": [w.to_dict() for w in self.windows],
            "output": self.output,
            "visible": self.visible,
        }


@dataclass
class DesktopState:
    """Complete structured desktop state."""
    workspaces: List[WorkspaceInfo] = field(default_factory=list)
    focused_workspace: str = ""
    focused_window: Optional[WindowInfo] = None
    timestamp: float = 0.0
    wm_type: str = ""  # "sway", "i3", "x11", "unknown"
    window_count: int = 0
    workspace_count: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "workspaces": [w.to_dict() for w in self.workspaces],
            "focused_workspace": self.focused_workspace,
            "focused_window": self.focused_window.to_dict() if self.focused_window else None,
            "timestamp": self.timestamp,
            "wm_type": self.wm_type,
            "window_count": self.window_count,
            "workspace_count": self.workspace_count,
        }

    def get_all_windows(self) -> List[WindowInfo]:
        """Flatten all windows across all workspaces."""
        windows = []
        for ws in self.workspaces:
            windows.extend(ws.windows)
        return windows

    def find_window_by_app(self, app_name: str) -> Optional[WindowInfo]:
        """Find a window by app name (case-insensitive substring match)."""
        app_lower = app_name.lower()
        for w in self.get_all_windows():
            if app_lower in w.app.lower() or app_lower in w.title.lower():
                return w
        return None

    def find_workspace(self, name: str) -> Optional[WorkspaceInfo]:
        """Find a workspace by name."""
        for ws in self.workspaces:
            if ws.name == name:
                return ws
        return None


# ── Window Manager Abstraction ───────────────────────────────────────────────

class WindowManager:
    """Unified window manager interface.

    Detects sway/i3 or falls back to X11 tools (wmctrl, xdotool).
    All subprocess calls are centralized here.
    """

    def __init__(self):
        self._wm_type = self._detect_wm()
        self._lock = threading.RLock()
        self._cached_state: Optional[DesktopState] = None
        self._cache_time: float = 0.0
        self._cache_ttl: float = 2.0  # 2 second cache

        # App whitelist for launch safety
        self._app_whitelist = {
            # Terminals
            "alacritty", "kitty", "wezterm", "gnome-terminal",
            "konsole", "xterm", "foot", "terminator", "tilix",
            # Editors
            "code", "codium", "nvim", "vim", "nano", "kate",
            "gedit", "sublime_text", "emacs",
            # Browsers
            "firefox", "chromium", "google-chrome", "brave",
            "epiphany", "qutebrowser",
            # File managers
            "nautilus", "thunar", "dolphin", "pcmanfm", "nemo",
            # Utilities
            "calculator", "gnome-calculator", "kcalc",
            "evince", "okular", "eog", "feh",
            # Communication
            "discord", "telegram-desktop", "signal-desktop",
            "thunderbird", "geary",
        }
        logger.info("WindowManager initialized: wm_type=%s", self._wm_type)

    @property
    def wm_type(self) -> str:
        return self._wm_type

    # ── Detection ──

    def _detect_wm(self) -> str:
        """Detect the running window manager."""
        # Check for sway
        if os.environ.get("SWAYSOCK"):
            try:
                result = subprocess.run(
                    ["swaymsg", "-t", "get_version"],
                    capture_output=True, text=True, timeout=2,
                )
                if result.returncode == 0:
                    return "sway"
            except (FileNotFoundError, subprocess.TimeoutExpired):
                pass

        # Check for i3
        if os.environ.get("I3SOCK"):
            try:
                result = subprocess.run(
                    ["i3-msg", "-t", "get_version"],
                    capture_output=True, text=True, timeout=2,
                )
                if result.returncode == 0:
                    return "i3"
            except (FileNotFoundError, subprocess.TimeoutExpired):
                pass

        # Check for X11 tools
        try:
            result = subprocess.run(
                ["wmctrl", "-l"],
                capture_output=True, text=True, timeout=2,
            )
            if result.returncode == 0:
                return "x11"
        except (FileNotFoundError, subprocess.TimeoutExpired):
            pass

        return "unknown"

    # ── State Retrieval ──

    def get_state(self, force_refresh: bool = False) -> DesktopState:
        """Get the current desktop state (cached)."""
        with self._lock:
            now = time.time()
            if (
                not force_refresh
                and self._cached_state
                and (now - self._cache_time) < self._cache_ttl
            ):
                return self._cached_state

            state = self._fetch_state()
            self._cached_state = state
            self._cache_time = now
            return state

    def _fetch_state(self) -> DesktopState:
        """Fetch fresh desktop state from the WM."""
        if self._wm_type in ("sway", "i3"):
            return self._fetch_sway_i3_state()
        elif self._wm_type == "x11":
            return self._fetch_x11_state()
        else:
            return DesktopState(timestamp=time.time(), wm_type=self._wm_type)

    def _fetch_sway_i3_state(self) -> DesktopState:
        """Parse sway/i3 IPC tree into DesktopState."""
        cmd = "swaymsg" if self._wm_type == "sway" else "i3-msg"
        try:
            result = subprocess.run(
                [cmd, "-t", "get_tree"],
                capture_output=True, text=True, timeout=3,
            )
            if result.returncode != 0:
                logger.warning("%s get_tree failed: %s", cmd, result.stderr)
                return DesktopState(timestamp=time.time(), wm_type=self._wm_type)

            tree = json.loads(result.stdout)
        except (subprocess.TimeoutExpired, json.JSONDecodeError, FileNotFoundError) as e:
            logger.error("Failed to fetch %s tree: %s", cmd, e)
            return DesktopState(timestamp=time.time(), wm_type=self._wm_type)

        workspaces = []
        focused_window = None
        total_windows = 0

        def extract_windows(node: dict, workspace_name: str) -> List[WindowInfo]:
            """Recursively extract leaf windows from a sway/i3 tree node."""
            nonlocal focused_window, total_windows
            windows = []

            # A leaf node with a valid app_id or window_properties is a window
            if node.get("type") in ("con", "floating_con"):
                app_id = node.get("app_id", "")
                win_props = node.get("window_properties", {})
                name = node.get("name", "")

                # Determine if this is an actual window (leaf with name)
                is_leaf = not node.get("nodes") and not node.get("floating_nodes")
                if is_leaf and name:
                    app = app_id or win_props.get("class", "") or ""
                    rect = node.get("rect", {})
                    win = WindowInfo(
                        id=str(node.get("id", "")),
                        app=app,
                        title=name[:200],
                        focused=node.get("focused", False),
                        geometry={
                            "x": rect.get("x", 0),
                            "y": rect.get("y", 0),
                            "width": rect.get("width", 0),
                            "height": rect.get("height", 0),
                        },
                        workspace=workspace_name,
                        pid=node.get("pid", 0),
                        urgent=node.get("urgent", False),
                        floating=node.get("type") == "floating_con",
                    )
                    windows.append(win)
                    total_windows += 1
                    if win.focused:
                        focused_window = win

            # Recurse into children
            for child in node.get("nodes", []):
                windows.extend(extract_windows(child, workspace_name))
            for child in node.get("floating_nodes", []):
                windows.extend(extract_windows(child, workspace_name))

            return windows

        # Walk the tree: root → outputs → workspaces → windows
        focused_workspace = ""
        for output in tree.get("nodes", []):
            if output.get("type") == "output" and output.get("name", "").startswith("__"):
                continue  # Skip __i3 internal outputs

            for ws_node in output.get("nodes", []):
                if ws_node.get("type") != "workspace":
                    continue

                ws_name = ws_node.get("name", "")
                ws_focused = ws_node.get("focused", False)

                # Check if any child is focused (for workspace focus detection)
                if not ws_focused:
                    ws_focused = _any_focused(ws_node)

                if ws_focused:
                    focused_workspace = ws_name

                windows = extract_windows(ws_node, ws_name)
                workspaces.append(WorkspaceInfo(
                    name=ws_name,
                    focused=ws_focused,
                    windows=windows,
                    output=output.get("name", ""),
                    visible=ws_node.get("visible", False) or ws_focused,
                ))

        state = DesktopState(
            workspaces=workspaces,
            focused_workspace=focused_workspace,
            focused_window=focused_window,
            timestamp=time.time(),
            wm_type=self._wm_type,
            window_count=total_windows,
            workspace_count=len(workspaces),
        )
        return state

    def _fetch_x11_state(self) -> DesktopState:
        """Parse X11 wmctrl/xdotool output into DesktopState."""
        windows = []
        focused_id = ""
        focused_window = None

        # Get active window ID
        try:
            result = subprocess.run(
                ["xdotool", "getactivewindow"],
                capture_output=True, text=True, timeout=2,
            )
            if result.returncode == 0:
                focused_id = result.stdout.strip()
        except (FileNotFoundError, subprocess.TimeoutExpired):
            pass

        # Get window list
        try:
            result = subprocess.run(
                ["wmctrl", "-l", "-G", "-p"],
                capture_output=True, text=True, timeout=2,
            )
            if result.returncode == 0:
                for line in result.stdout.strip().split("\n"):
                    parts = line.split(None, 8)
                    if len(parts) < 9:
                        continue
                    win_id_hex = parts[0]
                    ws_num = parts[1]
                    pid = int(parts[2]) if parts[2].isdigit() else 0
                    x = int(parts[3]) if parts[3].lstrip("-").isdigit() else 0
                    y = int(parts[4]) if parts[4].lstrip("-").isdigit() else 0
                    w = int(parts[5]) if parts[5].isdigit() else 0
                    h = int(parts[6]) if parts[6].isdigit() else 0
                    # parts[7] is hostname
                    title = parts[8] if len(parts) > 8 else ""

                    # Try to get class
                    app = self._get_x11_window_class(win_id_hex) or ""

                    # Convert hex ID to decimal for comparison
                    try:
                        win_id_dec = str(int(win_id_hex, 16))
                    except ValueError:
                        win_id_dec = win_id_hex

                    is_focused = (win_id_dec == focused_id or win_id_hex == focused_id)

                    win = WindowInfo(
                        id=win_id_hex,
                        app=app,
                        title=title[:200],
                        focused=is_focused,
                        geometry={"x": x, "y": y, "width": w, "height": h},
                        workspace=ws_num,
                        pid=pid,
                    )
                    windows.append(win)
                    if is_focused:
                        focused_window = win
        except (FileNotFoundError, subprocess.TimeoutExpired):
            pass

        # Group by workspace
        ws_map: Dict[str, List[WindowInfo]] = {}
        for w in windows:
            ws_map.setdefault(w.workspace, []).append(w)

        workspaces = []
        focused_workspace = ""
        for ws_name, ws_windows in sorted(ws_map.items()):
            is_focused = any(w.focused for w in ws_windows)
            if is_focused:
                focused_workspace = ws_name
            workspaces.append(WorkspaceInfo(
                name=ws_name,
                focused=is_focused,
                windows=ws_windows,
            ))

        return DesktopState(
            workspaces=workspaces,
            focused_workspace=focused_workspace,
            focused_window=focused_window,
            timestamp=time.time(),
            wm_type="x11",
            window_count=len(windows),
            workspace_count=len(workspaces),
        )

    def _get_x11_window_class(self, win_id: str) -> str:
        """Get WM_CLASS for an X11 window."""
        try:
            result = subprocess.run(
                ["xprop", "-id", win_id, "WM_CLASS"],
                capture_output=True, text=True, timeout=1,
            )
            if result.returncode == 0 and "=" in result.stdout:
                # WM_CLASS(STRING) = "instance", "class"
                parts = result.stdout.split("=", 1)[1].strip()
                classes = [c.strip().strip('"') for c in parts.split(",")]
                return classes[-1] if classes else ""
        except (FileNotFoundError, subprocess.TimeoutExpired):
            pass
        return ""

    # ── Actions ──

    def focus_window(self, window_id: str) -> bool:
        """Focus a specific window by ID."""
        with self._lock:
            if self._wm_type in ("sway", "i3"):
                cmd = "swaymsg" if self._wm_type == "sway" else "i3-msg"
                return self._run_wm_cmd(cmd, f'[con_id={window_id}] focus')
            elif self._wm_type == "x11":
                return self._run_cmd(["wmctrl", "-i", "-a", window_id])
            return False

    def move_window(self, window_id: str, workspace: str) -> bool:
        """Move a window to a different workspace."""
        with self._lock:
            if self._wm_type in ("sway", "i3"):
                cmd = "swaymsg" if self._wm_type == "sway" else "i3-msg"
                return self._run_wm_cmd(cmd, f'[con_id={window_id}] move to workspace {workspace}')
            elif self._wm_type == "x11":
                # wmctrl uses 0-indexed workspace numbers
                try:
                    ws_num = int(workspace) - 1
                except ValueError:
                    ws_num = 0
                return self._run_cmd(["wmctrl", "-i", "-r", window_id, "-t", str(ws_num)])
            return False

    def resize_window(self, window_id: str, width: int, height: int) -> bool:
        """Resize a window to specific dimensions."""
        # Validate bounds
        if width < 100 or height < 100 or width > 7680 or height > 4320:
            logger.warning("Resize rejected: invalid geometry %dx%d", width, height)
            return False

        with self._lock:
            if self._wm_type in ("sway", "i3"):
                cmd = "swaymsg" if self._wm_type == "sway" else "i3-msg"
                return self._run_wm_cmd(cmd, f'[con_id={window_id}] resize set {width} {height}')
            elif self._wm_type == "x11":
                return self._run_cmd(["wmctrl", "-i", "-r", window_id, "-e", f"0,-1,-1,{width},{height}"])
            return False

    def switch_workspace(self, name: str) -> bool:
        """Switch to a workspace by name/number."""
        with self._lock:
            if self._wm_type in ("sway", "i3"):
                cmd = "swaymsg" if self._wm_type == "sway" else "i3-msg"
                return self._run_wm_cmd(cmd, f'workspace {name}')
            elif self._wm_type == "x11":
                try:
                    ws_num = int(name) - 1
                except ValueError:
                    ws_num = 0
                return self._run_cmd(["wmctrl", "-s", str(ws_num)])
            return False

    def launch_app(self, app: str) -> bool:
        """Launch a whitelisted application."""
        app_clean = app.strip().lower()
        if app_clean not in self._app_whitelist:
            logger.warning("App launch rejected: '%s' not in whitelist", app_clean)
            return False

        with self._lock:
            if self._wm_type in ("sway", "i3"):
                cmd = "swaymsg" if self._wm_type == "sway" else "i3-msg"
                return self._run_wm_cmd(cmd, f'exec {app_clean}')
            else:
                try:
                    subprocess.Popen(
                        [app_clean],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        start_new_session=True,
                    )
                    return True
                except (FileNotFoundError, OSError) as e:
                    logger.error("App launch failed: %s — %s", app_clean, e)
                    return False

    def is_app_whitelisted(self, app: str) -> bool:
        """Check if an app is in the launch whitelist."""
        return app.strip().lower() in self._app_whitelist

    # ── Helpers ──

    def _run_wm_cmd(self, cmd: str, args: str) -> bool:
        """Run a swaymsg/i3-msg command."""
        try:
            result = subprocess.run(
                [cmd, args],
                capture_output=True, text=True, timeout=5,
            )
            if result.returncode != 0:
                logger.warning("%s command failed: %s — %s", cmd, args, result.stderr)
                return False
            return True
        except (FileNotFoundError, subprocess.TimeoutExpired) as e:
            logger.error("%s command error: %s — %s", cmd, args, e)
            return False

    def _run_cmd(self, cmd: List[str]) -> bool:
        """Run a generic command."""
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
            return result.returncode == 0
        except (FileNotFoundError, subprocess.TimeoutExpired) as e:
            logger.error("Command failed: %s — %s", cmd, e)
            return False

    # ── Context Export ──

    def get_context_dict(self) -> Dict[str, Any]:
        """Get desktop state as a flat context dict for prompt builder."""
        state = self.get_state()
        windows = state.get_all_windows()
        focused = state.focused_window

        app_list = []
        for w in windows:
            label = w.app or w.title.split(" - ")[-1] if w.title else "?"
            if label and label not in app_list:
                app_list.append(label)

        ws_names = [ws.name for ws in state.workspaces]

        return {
            "desktop_wm_type": state.wm_type,
            "desktop_workspace_count": state.workspace_count,
            "desktop_window_count": state.window_count,
            "desktop_focused_workspace": state.focused_workspace,
            "desktop_focused_window_app": focused.app if focused else "",
            "desktop_focused_window_title": focused.title if focused else "",
            "desktop_active_apps": app_list[:8],
            "desktop_workspace_names": ws_names[:6],
            "desktop_available": state.wm_type != "unknown",
        }

    def get_compact_summary(self) -> str:
        """Get a 1-2 line summary for prompt injection."""
        state = self.get_state()
        if state.wm_type == "unknown":
            return ""

        parts = []
        if state.focused_workspace:
            parts.append(f"workspace {state.focused_workspace}")
        if state.focused_window:
            app = state.focused_window.app or "unknown"
            parts.append(f"focused: {app}")
        if state.window_count:
            parts.append(f"{state.window_count} window(s)")
        if state.workspace_count:
            parts.append(f"{state.workspace_count} workspace(s)")

        return ", ".join(parts) if parts else ""


def _any_focused(node: dict) -> bool:
    """Check if any node in the subtree has focused=True."""
    if node.get("focused"):
        return True
    for child in node.get("nodes", []):
        if _any_focused(child):
            return True
    for child in node.get("floating_nodes", []):
        if _any_focused(child):
            return True
    return False
