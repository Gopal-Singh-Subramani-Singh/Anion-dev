#!/usr/bin/env python3
"""
Manual Validation script for Phase AVATAR
Checks the connectivity and endpoints for Companion, Avatar, Mini Games, and Smart Hub.
"""
import json
import urllib.request

BASE_URL = "http://127.0.0.1:9120"

def check_endpoint(name, path, method="GET", data=None):
    url = f"{BASE_URL}{path}"
    req = urllib.request.Request(url, method=method)
    if data:
        req.add_header('Content-Type', 'application/json')
        req.data = json.dumps(data).encode('utf-8')
    try:
        resp = urllib.request.urlopen(req)
        status = resp.status
        content = resp.read().decode('utf-8')
        try:
            parsed = json.loads(content)
            print(f"✅ {name} ({path}): OK. Got JSON.")
        except:
            print(f"✅ {name} ({path}): OK. Non-JSON response.")
        return True
    except urllib.error.URLError as e:
        if hasattr(e, 'code'):
            print(f"❌ {name} ({path}): FAILED. HTTP {e.code}")
        else:
            print(f"❌ {name} ({path}): FAILED. {e.reason}")
        return False

if __name__ == "__main__":
    print("Running Phase AVATAR endpoint validation...")

    check_endpoint("Avatar State", "/api/companion/avatar_state")
    check_endpoint("Smart Hub Feed", "/api/companion/smart_hub")
    check_endpoint("Mini Games Start", "/api/companion/games/start", "POST", {"game_type": "terminal_trivia"})
    check_endpoint("Voice State", "/api/companion/voice")

    print("Done.")
