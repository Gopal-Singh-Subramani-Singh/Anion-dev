import json
import os
import subprocess
from pathlib import Path

# MPRIS commands use dbus-send or playerctl
# We will prefer dbus-send for raw MPRIS control if playerctl is missing, but playerctl is easier.
# Anion is Linux-first.

CONFIG_DIR = Path.home() / ".config" / "anion"
MEDIA_FILE = CONFIG_DIR / "media.json"

class MediaPlayerEngine:
    def __init__(self):
        self._ensure_dirs()
        self._config = self._load_config()

    def _ensure_dirs(self):
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)

    def _load_config(self):
        default = {
            "playlists": [],
            "default_playlist": "",
            "auto_show_in_focus": True,
            "last_provider": ""
        }
        if MEDIA_FILE.exists():
            try:
                with open(MEDIA_FILE, "r") as f:
                    default.update(json.load(f))
            except Exception:
                pass
        return default

    def _save_config(self):
        with open(MEDIA_FILE, "w") as f:
            json.dump(self._config, f, indent=2)

    def _run_playerctl(self, args: list[str]) -> str:
        try:
            result = subprocess.run(
                ["playerctl"] + args,
                capture_output=True,
                text=True,
                timeout=2
            )
            return result.stdout.strip()
        except Exception:
            return ""

    def get_players(self) -> list[dict]:
        try:
            output = self._run_playerctl(["-l"])
            players = [p.strip() for p in output.split('\n') if p.strip()]
            return [{"name": p} for p in players]
        except Exception:
            return []

    def get_current_track(self) -> dict:
        status_str = self._run_playerctl(["status"]).lower()
        if not status_str:
            return {
                "provider": "unknown",
                "player": "none",
                "title": "",
                "artist": "",
                "album": "",
                "cover_url": "",
                "is_playing": False,
                "position_seconds": 0,
                "duration_seconds": 0
            }

        title = self._run_playerctl(["metadata", "title"])
        artist = self._run_playerctl(["metadata", "artist"])
        album = self._run_playerctl(["metadata", "album"])
        artUrl = self._run_playerctl(["metadata", "mpris:artUrl"])
        player_name = self._run_playerctl(["-l"]).split('\n')[0].strip() if self._run_playerctl(["-l"]) else "unknown"

        provider = "unknown"
        if "spotify" in player_name.lower():
            provider = "spotify"
        elif "chrome" in player_name.lower() or "firefox" in player_name.lower() or "brave" in player_name.lower():
            provider = "browser"

        position = 0
        try:
            pos_str = self._run_playerctl(["position"])
            if pos_str: position = int(float(pos_str))
        except:
            pass

        duration = 0
        try:
            dur_str = self._run_playerctl(["metadata", "mpris:length"])
            if dur_str: duration = int(float(dur_str) / 1000000)
        except:
            pass

        return {
            "provider": provider,
            "player": player_name,
            "title": title,
            "artist": artist,
            "album": album,
            "cover_url": artUrl,
            "is_playing": status_str == "playing",
            "position_seconds": position,
            "duration_seconds": duration
        }

    def play(self) -> dict:
        self._run_playerctl(["play"])
        return self.status()

    def pause(self) -> dict:
        self._run_playerctl(["pause"])
        return self.status()

    def toggle(self) -> dict:
        self._run_playerctl(["play-pause"])
        return self.status()

    def next(self) -> dict:
        self._run_playerctl(["next"])
        return self.status()

    def previous(self) -> dict:
        self._run_playerctl(["previous"])
        return self.status()

    def set_volume(self, volume: int) -> dict:
        try:
            volume_frac = max(0.0, min(1.0, volume / 100.0))
            self._run_playerctl(["volume", str(volume_frac)])
        except:
            pass
        return self.status()

    def open_playlist(self, provider: str, playlist_url: str) -> dict:
        self._config["last_provider"] = provider
        
        # Convert to embed URL
        embed_url = ""
        if "youtube.com" in playlist_url or "youtu.be" in playlist_url:
            import re
            list_match = re.search(r"[?&]list=([A-Za-z0-9_-]+)", playlist_url)
            vid_match = re.search(r"(?:v=|youtu\.be/)([0-9A-Za-z_-]{11})", playlist_url)
            
            if list_match:
                embed_url = f"https://www.youtube.com/embed/videoseries?list={list_match.group(1)}&autoplay=1&enablejsapi=1"
            elif vid_match:
                embed_url = f"https://www.youtube.com/embed/{vid_match.group(1)}?autoplay=1&enablejsapi=1"
        elif "spotify.com" in playlist_url:
            # https://open.spotify.com/playlist/37i... -> https://open.spotify.com/embed/playlist/37i...
            embed_url = playlist_url.replace("open.spotify.com/", "open.spotify.com/embed/")
            
        if embed_url:
            self._config["embed_url"] = embed_url
        else:
            self._config["embed_url"] = playlist_url # Fallback
            
        self._save_config()
        return self.status()

    def status(self) -> dict:
        track = self.get_current_track()
        return {
            "track": track,
            "config": self._config
        }
        
    def add_playlist(self, name: str, provider: str, url: str):
        self._config["playlists"].append({"name": name, "provider": provider, "url": url, "enabled": True})
        self._save_config()
        return self._config

    def remove_playlist(self, name: str):
        self._config["playlists"] = [p for p in self._config["playlists"] if p["name"] != name]
        self._save_config()
        return self._config
