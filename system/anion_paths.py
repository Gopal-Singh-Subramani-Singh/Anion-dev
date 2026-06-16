import os
import sys
from pathlib import Path
from typing import Literal

def detect_runtime_mode() -> Literal["dev", "installed", "test"]:
    if os.environ.get("ANION_TEST_MODE") == "1":
        return "test"
    
    # Simple heuristic: if we are running from a pyinstaller bundle
    if getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS'):
        return "installed"
        
    # Check if we are running from a source repo (e.g., has .git)
    # The file is in system/anion_paths.py. So repo_root is parent.parent
    repo_root = Path(__file__).resolve().parent.parent
    if (repo_root / ".git").is_dir():
        return "dev"
        
    # Check if it's installed as a site-package
    return "installed"

class AnionPaths:
    @staticmethod
    def get_mode() -> Literal["dev", "installed", "test"]:
        return detect_runtime_mode()

    @staticmethod
    def install_root() -> Path:
        if AnionPaths.get_mode() == "dev":
            return Path(__file__).resolve().parent.parent
        if getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS'):
            return Path(sys._MEIPASS)
        return Path(__file__).resolve().parent.parent

    @staticmethod
    def data_dir() -> Path:
        if AnionPaths.get_mode() == "dev":
            d = AnionPaths.install_root() / ".data"
        else:
            d = Path.home() / ".local" / "share" / "anion"
        d.mkdir(parents=True, exist_ok=True)
        return d

    @staticmethod
    def config_dir() -> Path:
        if AnionPaths.get_mode() == "dev":
            d = AnionPaths.install_root() / ".config"
        else:
            d = Path.home() / ".config" / "anion"
        d.mkdir(parents=True, exist_ok=True)
        return d

    @staticmethod
    def cache_dir() -> Path:
        if AnionPaths.get_mode() == "dev":
            d = AnionPaths.install_root() / ".cache"
        else:
            d = Path.home() / ".cache" / "anion"
        d.mkdir(parents=True, exist_ok=True)
        return d

    @staticmethod
    def runtime_dir() -> Path:
        if AnionPaths.get_mode() == "dev":
            d = AnionPaths.install_root() / ".run"
        else:
            uid = os.getuid()
            d = Path(f"/run/user/{uid}/anion")
        d.mkdir(parents=True, exist_ok=True)
        return d

    @staticmethod
    def log_dir() -> Path:
        if AnionPaths.get_mode() == "dev":
            d = AnionPaths.install_root() / "logs"
        else:
            d = Path.home() / ".local" / "state" / "anion" / "logs"
        d.mkdir(parents=True, exist_ok=True)
        return d

    @staticmethod
    def asset_dir() -> Path:
        return AnionPaths.install_root() / "ui" / "assets"

    @staticmethod
    def qml_dir() -> Path:
        return AnionPaths.install_root() / "ui"

    @staticmethod
    def service_dir() -> Path:
        return AnionPaths.install_root() / "packaging" / "services"

    @staticmethod
    def db_dir() -> Path:
        # Some legacy code uses ANION_HOME
        legacy_home = os.environ.get("ANION_HOME")
        if legacy_home:
            d = Path(legacy_home)
        else:
            d = AnionPaths.data_dir() / "dbs"
        d.mkdir(parents=True, exist_ok=True)
        return d

    @staticmethod
    def semantic_mount() -> Path:
        return Path.home() / "semantic"
