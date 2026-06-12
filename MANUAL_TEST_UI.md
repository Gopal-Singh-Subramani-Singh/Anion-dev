# Anion — UI Manual Test Guide

Visual verification of every cross-device UI surface shipped on
**2026-05-29**. Companion to `MANUAL_TEST.md` (backend + HTTP).

---

## Contents

1. [Prereqs](#prereqs)
2. [Launch modes](#launch-modes)
3. [Mock-data proxy (force-render CTA + conflict)](#mock-data-proxy)
4. [Headless screenshot smoke](#headless-screenshot-smoke)
5. [Per-component visual checklist (no mock)](#per-component-visual-checklist)
6. [Components that need the mock proxy](#components-that-need-the-mock-proxy)
7. [TS / build smokes](#ts--build-smokes)

---

## Prereqs

```bash
cd /home/aniondev/anion

# Bridge must be running in a separate terminal:
.venv/bin/python system/anion_http_bridge.py
# Expected: "[bridge] listening on 127.0.0.1:9120"

# Chromium available for headless screenshots:
which chromium-browser   # /usr/bin/chromium-browser
```

---

## Launch modes

| Mode | Command | Use when |
|---|---|---|
| **Dev (HMR)** | `cd ui/anion-shell && npx vite` | Iterating on components, want hot reload |
| **Preview (prod build)** | `cd ui/anion-shell && npx vite build && npx vite preview --host 127.0.0.1 --port 5173` | Verifying what users actually see |
| **Tauri (native shell)** | `cd ui/anion-shell && npx tauri dev` | Final verification of the desktop app |

For all three: the bridge must be running on `127.0.0.1:9120` separately.

Open `http://127.0.0.1:5173` (or whatever port the launcher prints).

---

## Mock-data proxy

`ContinueFromDeviceCard` and `CrossDeviceConflictModal` only render when
the bridge reports a `resume` or `conflict` payload — which requires a
paired peer with cross-device thread activity. To verify the UI without a
second device, use this mock proxy.

Save as `/tmp/cd_ui_mock.py`:

```python
#!/usr/bin/env python3
"""
HTTP proxy that forwards to the real bridge on :9120 but overrides
/api/cross_device with fake resume + conflict data so the UI renders
ContinueFromDeviceCard + ConflictModal.

Point your vite UI at this proxy:
  VITE_API_BASE=http://127.0.0.1:9121 npx vite

Toggle SHOW_RESUME / SHOW_CONFLICT below to test each path.
"""
import json, time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.request import Request, urlopen
from urllib.error import URLError

BRIDGE = "http://127.0.0.1:9120"
SHOW_RESUME   = True   # ContinueFromDeviceCard
SHOW_CONFLICT = True   # CrossDeviceConflictModal

FAKE_RESUME = {
    "type": "resume",
    "thread": "auth-refactor",
    "thread_id": "thread-abc",
    "device": "alice-laptop",
    "time_ago": "14m",
    "files": ["src/auth.py", "tests/test_auth.py", "docs/auth.md"],
    "action": "continue",
    "confidence": 0.82,
    "message": "You were working on this on your alice-laptop 14m ago — continue here?",
}
FAKE_CONFLICT = {
    "type": "conflict",
    "thread_id": "thread-abc",
    "local_device": "this device",
    "other_device": "alice-laptop",
    "local_files":  ["src/auth.py", "tests/test_auth.py", "src/login.py"],
    "other_files":  ["src/auth.py", "docs/auth.md", "src/oauth.py"],
    "shared_files": ["src/auth.py"],
    "local_time": time.time() - 200,
    "other_time": time.time() - 80,
    "message": "Work on this thread diverged across devices — review changes?",
    "formatted_compare": "",
}

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a, **kw): pass
    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
    def do_OPTIONS(self):
        self.send_response(204); self._cors(); self.end_headers()

    def _proxy(self, body=None):
        try:
            req = Request(BRIDGE + self.path, data=body,
                          method=self.command,
                          headers={"Content-Type": "application/json"})
            with urlopen(req, timeout=10) as r:
                payload = r.read()
                self.send_response(r.status); self._cors()
                ct = r.headers.get("Content-Type", "application/json")
                self.send_header("Content-Type", ct)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
        except URLError as e:
            self.send_response(502); self._cors(); self.end_headers()
            self.wfile.write(json.dumps({"ok": False, "error": str(e)}).encode())

    def do_GET(self):
        if self.path.split("?")[0] == "/api/cross_device":
            body = {"ok": True, "data": {
                "resume":   FAKE_RESUME   if SHOW_RESUME   else None,
                "ambient_label": "anion · workspace · auth-refactor · ↔ alice-laptop",
                "conflict": FAKE_CONFLICT if SHOW_CONFLICT else None,
            }}
            data = json.dumps(body).encode()
            self.send_response(200); self._cors()
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers(); self.wfile.write(data)
            return
        self._proxy()

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(n) if n else b""
        self._proxy(body)

if __name__ == "__main__":
    print("Mock proxy on http://127.0.0.1:9121 -> " + BRIDGE)
    print(f"  resume={SHOW_RESUME}  conflict={SHOW_CONFLICT}")
    HTTPServer(("127.0.0.1", 9121), Handler).serve_forever()
```

### Running with the mock

```bash
# Terminal 1 — real bridge
cd /home/aniondev/anion && .venv/bin/python system/anion_http_bridge.py

# Terminal 2 — mock proxy
.venv/bin/python /tmp/cd_ui_mock.py

# Terminal 3 — UI pointed at the proxy
cd /home/aniondev/anion/ui/anion-shell
VITE_API_BASE=http://127.0.0.1:9121 npx vite --host 127.0.0.1 --port 5173
```

Open `http://127.0.0.1:5173`.

### What to verify

1. **ContinueFromDeviceCard** — violet card above Current Work strip.
   - Cloud icon, headline "You were working on this on your alice-laptop 14m ago — continue here?"
   - File names: `auth.py · test_auth.py · auth.md`
   - "Continue here →" button (primary). Click → check DevTools console for `[continue-from-device]`.
   - `×` dismiss button. Click → card disappears for the session.

2. **CrossDeviceConflictModal** — centered modal with backdrop blur.
   - Title: "Cross-device conflict" with ⚠️ icon.
   - Two side-by-side panes: "This device" (local) vs "Other device (alice-laptop)".
   - Local pane shows `test_auth.py`, `login.py` (unique to local).
   - Other pane shows `auth.md`, `oauth.py` (unique to other).
   - "Shared: auth.py" line below.
   - Three buttons: *Use this device* / *Use other device* / *Merge selectively*.
   - Click "Merge selectively" → modal closes; Network tab shows `POST /api/cross_device/conflict/resolve` with `200 OK`.

3. Toggle `SHOW_RESUME = False` / `SHOW_CONFLICT = False` in the script,
   restart the proxy, reload the page — verify each component hides
   independently.

---

## Headless screenshot smoke

No npm deps needed — uses system chromium.

Save as `/tmp/ui_screenshot.sh`:

```bash
#!/usr/bin/env bash
# Captures screenshots of every cross-device-related UI surface.
# Requires bridge on :9120 and vite preview on :5173 to be running.

set -euo pipefail
OUT=/tmp/anion-ui-screenshots
mkdir -p "$OUT"
URL_BASE="http://127.0.0.1:5173"

shoot() {
  local name=$1 url=$2 size=${3:-1440,900}
  echo "→ $name @ $size"
  chromium-browser \
    --headless --no-sandbox --disable-gpu --hide-scrollbars \
    --window-size="$size" \
    --virtual-time-budget=4000 \
    --screenshot="$OUT/$name.png" \
    "$url"
}

# Whole shell at three breakpoints
shoot full-1440         "$URL_BASE"                    1440,900
shoot full-tablet       "$URL_BASE"                     768,1024
shoot full-mobile       "$URL_BASE"                     375,812

# Read-only LAN view
shoot view              "http://127.0.0.1:9120/view"   1024,900

echo "Done. Files in $OUT:"
ls -lh "$OUT"
```

Run:

```bash
chmod +x /tmp/ui_screenshot.sh
/tmp/ui_screenshot.sh
xdg-open /tmp/anion-ui-screenshots/
```

**Expected:** four PNG files (~50–200 KB each).

| File | Verify |
|---|---|
| `full-1440.png` | Nav bar with Radar icon in right rail; Current Work strip; Semantic Dock on left |
| `full-tablet.png` | Same layout reflows; no horizontal scrollbar |
| `full-mobile.png` | Content readable; no overflow |
| `view.png` | Dark `/view` page with "read-only view" badge, peers + timeline sections |

To capture with mock data visible (resume card + conflict modal):

```bash
# Run with mock proxy active, then:
URL_BASE="http://127.0.0.1:5173"  # vite pointed at mock proxy
shoot resume-card       "$URL_BASE"   1440,900
shoot conflict-modal    "$URL_BASE"   1440,900
```

---

## Per-component visual checklist

What you can verify against the **real bridge** without a paired peer:

| # | Component | Where | What to look for |
|---|---|---|---|
| 1 | **DevicesPanel open** | Click Radar icon in right rail | Slide-in from right; backdrop dims+blurs; Esc closes |
| 2 | **Self card** | Top of panel | Your hostname; 8-char fingerprint; port `5354` |
| 3 | **Privacy toggle** | "Privacy" section | Switch slides; ON disables "Start discovery" with tooltip |
| 4 | **Discovery pill** | Self card | Green "Discovering" or muted "Off" |
| 5 | **Start / Stop discovery** | Primary button | Pill toggles; timeline gains `Discovery on` / `Discovery off` |
| 6 | **Announce** | Ghost button | Enabled only when discovering; click sends HELLO |
| 7 | **Activity / Audit tabs** | Below pair flows | Both render; count pill matches event count |
| 8 | **SSE liveness** | Toggle discovery while panel open | Timeline updates within ~1 s without reload |
| 9 | **Panel close** | Esc key or click backdrop | Panel slides out |
| 10 | **`/view` page** | `http://127.0.0.1:9120/view` | Dark theme; "read-only view" badge; auto-refreshes 4 s |
| 11 | **Per-thread sync toggle** | Continue / Explore → thread cards | "Synced" pill bottom-right; click → "Local only" amber; reload → persists |
| 12 | **E2E badge** | Peer row (needs another keyed peer) | Blue "E2E" pill with lock icon next to trust badge |

---

## Components that need the mock proxy

| Component | Why | How to verify |
|---|---|---|
| `ContinueFromDeviceCard` | Requires `resume` non-null from `/api/cross_device` | Run mock proxy (section above) |
| `CrossDeviceConflictModal` | Requires `conflict` non-null from `/api/cross_device` | Run mock proxy |
| **E2E badge** on peer row | Requires another device advertising HELLO with `pubkey` | Two-device simulation (see `MANUAL_TEST.md` section F) |

---

## TS / build smokes

```bash
cd /home/aniondev/anion/ui/anion-shell
npx tsc --noEmit                # type check — must be silent
npx vite build                  # production build
```

**Expected:** `tsc` silent; `vite build` reports `built in ~1.5 s` with
`~512 kB` JS / `~52 kB` CSS.

---

*Generated 2026-05-29. Pair with `MANUAL_TEST.md` for backend + HTTP
verification and `summary.md` for design context.*
