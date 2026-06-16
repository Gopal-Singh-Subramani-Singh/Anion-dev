import os
import json
from pathlib import Path
import sys

def get_manifest():
    return {
        "python_modules": [
            "system/aniond.py",
            "system/anion_http_bridge.py",
            "system/anion_paths.py",
            "system/anion_bootstrap.py",
            "system/anion_brain_health.py",
            "system/anion_fs.py"
        ],
        "qml_files": [
            # no longer using qml, we have tauri
        ],
        "assets": [
            "ui/anion-shell/src/assets/tauri.svg",
            "ui/anion-shell/public/brain_upscaled_4x.svg"
        ],
        "icons": [],
        "services": [
        ],
        "scripts": [
            "packaging/install_services.sh",
            "packaging/uninstall_services.sh"
        ],
        "configs": [],
        "schemas": [],
        "migrations": [],
        "html_canvases": [],
        "voice_assets": [],
        "avatar_assets": [],
        "model_catalogs": []
    }

def check_manifest():
    manifest = get_manifest()
    repo_root = Path(__file__).resolve().parent.parent
    missing = []
    
    for category, files in manifest.items():
        for file in files:
            path = repo_root / file
            if not path.exists():
                missing.append(file)
                
    if missing:
        print("Missing files from manifest:")
        for m in missing:
            print(f"  - {m}")
        sys.exit(1)
    else:
        print("Manifest check passed.")
        sys.exit(0)

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "check-manifest":
        check_manifest()
