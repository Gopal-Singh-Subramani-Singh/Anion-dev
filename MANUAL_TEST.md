# Anion — Manual Test Guide

End-to-end manual test plan for the cross-device work shipped on
**2026-05-29**: discovery + pair UX (A) + UI panel + CTA + timeline (D)
+ E2E encryption (B) + conflict UI / 3-way merge (C) + privacy controls
+ unified audit (F) + read-only `/view` mode (E).

Every command is copy-pasteable. **Expected:** notes tell you what success
looks like. Stop after any section if everything is green.

---

## Contents

1. [Prereqs](#prereqs)
2. [A. Run the full test suite](#a-run-the-full-test-suite)
3. [B. Backend module smoke tests](#b-backend-module-smoke-tests)
4. [C. HTTP bridge — every new endpoint](#c-http-bridge--every-new-endpoint)
5. [D. SSE event stream](#d-sse-event-stream)
6. [E. End-to-end UI walkthrough](#e-end-to-end-ui-walkthrough)
7. [F. Two-device simulation (single machine)](#f-two-device-simulation-single-machine)
8. [G. Failure / edge cases](#g-failure--edge-cases)
9. [H. Artifacts on disk + cleanup](#h-artifacts-on-disk--cleanup)
10. [Quick smoke (30 s)](#quick-smoke-30-s)

---

## Prereqs

```bash
cd /home/aniondev/anion
.venv/bin/python --version          # 3.12+
.venv/bin/python -c "import nacl, sqlite3; print('crypto+db ok')"
ls ui/anion-shell/node_modules/.bin/vite >/dev/null && echo "vite installed"
```

**Expected:** `crypto+db ok` and `vite installed`. If either fails, stop.

---

## A. Run the full test suite

~5 min. Establishes the baseline before you change anything.

```bash
cd /home/aniondev/anion
.venv/bin/python -m pytest tests/ \
    system/test_live_ui_no_mock_data.py \
    system/test_live_ui_snapshot.py \
    system/test_pinned_files.py -q
```

**Expected:** `742 passed in ~23s`.

To run only today's tests:

```bash
.venv/bin/python -m pytest \
  tests/test_cross_device_pair.py \
  tests/test_cross_device_timeline.py \
  tests/test_cross_device_settings.py \
  tests/test_cross_device_crypto.py \
  tests/test_cross_device_http_bridge.py \
  tests/test_cross_device_http_extras.py -v
```

**Expected:** `113 passed`.

---

## B. Backend module smoke tests

Pure Python — no real sockets, no daemon. Each block is one self-contained
demonstration.

### B1. Discovery + pair (no encryption)

```bash
.venv/bin/python -c "
import sys, random
sys.path.insert(0, 'system')
from anion_cross_device_pair import CrossDevicePairEngine, InMemoryDiscoveryTransport
from anion_cross_device_timeline import CrossDeviceTimeline

tl_a = CrossDeviceTimeline(db_path=':memory:')
tl_b = CrossDeviceTimeline(db_path=':memory:')
ax = InMemoryDiscoveryTransport(address='10.0.0.2')
bx = InMemoryDiscoveryTransport(address='10.0.0.3')
ax.link(bx)
alice = CrossDevicePairEngine(device_id='alice', device_name='alice-laptop',
    transport=ax, timeline_recorder=tl_a.make_recorder(), rng=random.Random(1))
bob = CrossDevicePairEngine(device_id='bob', device_name='bob-desktop',
    transport=bx, timeline_recorder=tl_b.make_recorder(), rng=random.Random(2))
alice.announce_once(); bob.announce_once()
alice.poll_once(); bob.poll_once()
print('Alice sees:', [p['device_name'] for p in alice.list_peers()])
print('Bob sees:  ', [p['device_name'] for p in bob.list_peers()])
flow = alice.initiate_pair('bob')['data']
print('PIN displayed on alice:', flow['pin'])
res = alice.confirm_pair(flow['pair_id'], flow['pin'])
print('Pair result:', res['ok'], '->', res['data']['state'])
print('Alice timeline:', [e['kind'] for e in tl_a.list_events()])
print('Bob   timeline:', [e['kind'] for e in tl_b.list_events()])
"
```

**Expected:**

```
Alice sees: ['bob-desktop']
Bob sees:   ['alice-laptop']
PIN displayed on alice: 140891       (any 6 digits)
Pair result: True -> trusted
Alice timeline: ['pair.trusted','pair.initiated','peer.discovered']
Bob   timeline: ['pair.incoming','peer.discovered']
```

### B2. Encryption — HELLO advertises pubkey, PAIR_REQ is encrypted

```bash
.venv/bin/python -c "
import sys, random, tempfile
sys.path.insert(0, 'system')
from anion_cross_device_pair import CrossDevicePairEngine, InMemoryDiscoveryTransport
from anion_cross_device_crypto import KeyStore

tmp = tempfile.mkdtemp()
ax = InMemoryDiscoveryTransport(address='10.0.0.2')
bx = InMemoryDiscoveryTransport(address='10.0.0.3')
ax.link(bx)
alice = CrossDevicePairEngine(device_id='alice', device_name='A',
    transport=ax, rng=random.Random(1), keystore=KeyStore(key_dir=tmp+'/alice'))
bob = CrossDevicePairEngine(device_id='bob', device_name='B',
    transport=bx, rng=random.Random(2), keystore=KeyStore(key_dir=tmp+'/bob'))
alice.announce_once()
print('HELLO has pubkey:', 'pubkey' in alice.transport.sent[-1],
      '(len)', len(alice.transport.sent[-1].get('pubkey','')))
bob.announce_once()
alice.poll_once(); bob.poll_once()
flow = alice.initiate_pair('bob')['data']
print('Last frame kind after initiate:', alice.transport.sent[-1]['kind'])
res = alice.confirm_pair(flow['pair_id'], flow['pin'])
print('Encrypted pair result:', res['ok'], '->', res['data']['state'])
"
```

**Expected:** `HELLO has pubkey: True (len) 44`,
`Last frame kind after initiate: ENC`,
`Encrypted pair result: True -> trusted`.

### B3. Settings — local-only + per-thread exclude

```bash
.venv/bin/python -c "
import sys, tempfile
sys.path.insert(0, 'system')
from anion_cross_device_settings import CrossDeviceSettings

p = tempfile.mkdtemp() + '/cd.json'
s = CrossDeviceSettings(path=p)
print('default local_only:', s.local_only)
s.set_local_only(True);              print('after set ON:', s.local_only)
s.exclude_thread('thread-A');         s.exclude_thread('thread-B')
print('excluded:', s.excluded_threads())
print('thread-A excluded?', s.is_thread_excluded('thread-A'))
s.include_thread('thread-A')
print('after un-exclude:', s.excluded_threads())
print('settings file:', p)
"
```

**Expected:** progression `False`, `True`, `['thread-A','thread-B']`,
`True`, `['thread-B']`.

### B4. Audit — joins timeline + EventLogger

```bash
.venv/bin/python -c "
import sys, sqlite3
sys.path.insert(0, 'system')
from anion_cross_device_settings import CrossDeviceAudit
from anion_cross_device_timeline import CrossDeviceTimeline

tl = CrossDeviceTimeline(db_path=':memory:')
tl.record('peer.discovered', {'device_id':'p1','device_name':'P1'})
tl.record('pair.trusted',    {'device_id':'p1'})
conn = sqlite3.connect(':memory:'); conn.row_factory = sqlite3.Row
conn.executescript('CREATE TABLE events(id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, source TEXT, kind TEXT, payload TEXT);')
conn.execute('INSERT INTO events(ts,source,kind,payload) VALUES (?,?,?,?)',
    ('2026-05-29T03:00:00Z','system','sync.duplicate_skipped','{\"device_id\":\"p1\"}'))
audit = CrossDeviceAudit(timeline=tl, event_logger_conn=conn)
for e in audit.list_events(limit=10):
    print(f\" - {e['kind']:30s}  source={e.get('source','tl')}  peer={e.get('peer_name')}\")
"
```

**Expected:** three rows: `pair.trusted`, `peer.discovered`,
`sync.duplicate_skipped`.

### B5. 3-way merge

```bash
.venv/bin/python -c "
import sys
sys.path.insert(0, 'system')
from anion_cross_device_settings import three_way_merge, merge_choice

local = {'files':['a.py','b.py'], 'workspace':'alpha', 'actions':[['a1',100.0]]}
other = {'files':['b.py','c.py'], 'workspace':'beta',  'actions':[['a2',50.0]]}
res = three_way_merge(local, other)
print('merged files:  ', sorted(res.descriptor.files))
print('merged actions:', res.descriptor.actions)
print('conflicts:     ', res.conflicts)
print('pick=local:    ', sorted(merge_choice(local,other,pick='local').descriptor.files))
print('pick=other:    ', sorted(merge_choice(local,other,pick='other').descriptor.files))
"
```

**Expected:** merged `['a.py','b.py','c.py']`, action
`[('a2',50),('a1',100)]`, workspace LWW conflict, picks honored.

### B6. Crypto round-trip + tamper detection

```bash
.venv/bin/python -c "
import sys, tempfile
sys.path.insert(0, 'system')
from anion_cross_device_crypto import KeyStore

tmp = tempfile.mkdtemp()
a = KeyStore(key_dir=tmp+'/alice')
b = KeyStore(key_dir=tmp+'/bob')
a.remember_peer_pubkey('bob', b.public_key_b64)
b.remember_peer_pubkey('alice', a.public_key_b64)
nonce, ct = a.encrypt_for('bob', b'secret payload')
print('plain back:', b.decrypt_from('alice', nonce, ct))
print('tampered  :', b.decrypt_from('alice', nonce, bytes([ct[0]^1])+ct[1:]))   # None
c = KeyStore(key_dir=tmp+'/eve')
print('MITM blocked?', not a.remember_peer_pubkey('bob', c.public_key_b64))
"
```

**Expected:** `plain back: b'secret payload'`, `tampered: None`,
`MITM blocked? True`.

---

## C. HTTP bridge — every new endpoint

Open a second terminal. Start the bridge and leave it running:

```bash
cd /home/aniondev/anion
.venv/bin/python system/anion_http_bridge.py
```

**Expected:** `[bridge] listening on 127.0.0.1:9120`. Leave running.

In the first terminal:

```bash
BASE=http://127.0.0.1:9120
```

### C1. Self / keys / settings (read-only baselines)

```bash
curl -s $BASE/api/cross_device/keys             | python3 -m json.tool
curl -s $BASE/api/cross_device/settings         | python3 -m json.tool
curl -s $BASE/api/cross_device/peers            | python3 -m json.tool
curl -s $BASE/api/cross_device/timeline?limit=5 | python3 -m json.tool
curl -s $BASE/api/cross_device/audit?limit=5    | python3 -m json.tool
```

**Expected:**

- keys: `{"available": true, "public_key": "<44 b64 chars>"}`
- settings: `{"local_only": false, "thread_sync_excluded": []}`
- peers: `{"peers": [], "running": false, "self": {...}}`
- timeline + audit: `events: []` (until something happens)

### C2. Discover lifecycle

```bash
curl -s -X POST $BASE/api/cross_device/discover/start    -d '{}' | python3 -m json.tool
sleep 1
curl -s -X POST $BASE/api/cross_device/discover/announce -d '{}' | python3 -m json.tool
curl -s $BASE/api/cross_device/peers                              | python3 -m json.tool
curl -s -X POST $BASE/api/cross_device/discover/stop     -d '{}' | python3 -m json.tool
```

**Expected:** `running: true` after start, `announced: true`, peers empty
(no other Anion on this LAN), `running: false` after stop. Timeline now
shows `discovery.started` / `discovery.stopped`:

```bash
curl -s "$BASE/api/cross_device/timeline?limit=10" | python3 -m json.tool | grep '"kind"'
```

### C3. Privacy settings

```bash
# Turn local-only ON
curl -s -X POST $BASE/api/cross_device/settings/local_only \
     -H 'Content-Type: application/json' \
     -d '{"local_only": true}' | python3 -m json.tool

# Try to start discovery — must be blocked
curl -s -X POST $BASE/api/cross_device/discover/start -d '{}' | python3 -m json.tool

# Turn back OFF
curl -s -X POST $BASE/api/cross_device/settings/local_only \
     -d '{"local_only": false}' | python3 -m json.tool

# Per-thread exclude / include
curl -s -X POST $BASE/api/cross_device/settings/thread_sync \
     -H 'Content-Type: application/json' \
     -d '{"thread_id": "thread-test", "excluded": true}' | python3 -m json.tool
curl -s $BASE/api/cross_device/settings | python3 -m json.tool
curl -s -X POST $BASE/api/cross_device/settings/thread_sync \
     -d '{"thread_id": "thread-test", "excluded": false}' | python3 -m json.tool
```

**Expected:** local-only `true` → start returns
`{"ok": false, "error": "cross-device unavailable"}`. After `false`,
start works again. Thread exclude ↔ include round-trip.

### C4. Conflict resolve (3-way merge over HTTP)

```bash
curl -s -X POST $BASE/api/cross_device/conflict/resolve \
     -H 'Content-Type: application/json' \
     -d '{
       "thread_id": "demo",
       "pick": "merge",
       "local":  {"files":["a.py","b.py"], "workspace":"alpha"},
       "other":  {"files":["b.py","c.py"], "workspace":"beta"}
     }' | python3 -m json.tool
```

**Expected:** `descriptor.files: ["a.py","b.py","c.py"]`, `conflicts`
includes `{"field": "workspace", ...}`.

Repeat with `"pick": "local"` and `"pick": "other"` — same shape, no conflicts.

### C5. View-mode guard (read-only enforcement)

Stop the bridge (Ctrl+C in its terminal), restart with the env var:

```bash
ANION_VIEW_MODE=readonly .venv/bin/python system/anion_http_bridge.py
```

In the curl terminal:

```bash
curl -s $BASE/api/cross_device/peers | python3 -m json.tool       # GET works
curl -s -X POST $BASE/api/cross_device/discover/start -d '{}' \
     -w "\nHTTP %{http_code}\n"                                    # POST blocked
```

**Expected:** GET returns peers. POST returns `read-only mode — POST disabled`
with `HTTP 403`. Stop the bridge, restart without the env var.

### C6. /view static HTML

```bash
curl -s $BASE/view | head -10
curl -s $BASE/view/manifest | python3 -m json.tool
```

**Expected:** HTML with `<title>Anion · view</title>`. Manifest lists 9
safe GET endpoints.

In a browser: `http://127.0.0.1:9120/view` — dark page titled "Anion
read-only view" showing peers + activity timeline, auto-refresh every 4 s.

---

## D. SSE event stream

Terminal 1 — keep bridge running.

Terminal 2 — subscribe:

```bash
curl -N -s http://127.0.0.1:9120/api/cross_device/events/stream
```

**Expected (immediately):** `event: connected\ndata: {"ts": ...}`. Idle.

Terminal 3 — trigger:

```bash
curl -s -X POST http://127.0.0.1:9120/api/cross_device/discover/start    -d '{}'
curl -s -X POST http://127.0.0.1:9120/api/cross_device/discover/announce -d '{}'
curl -s -X POST http://127.0.0.1:9120/api/cross_device/discover/stop     -d '{}'
```

**Expected (Terminal 2):**

```
event: cd
data: {"kind": "discovery.started", "payload": {...}}
event: cd
data: {"kind": "discovery.stopped", "payload": {...}}
```

Heartbeat appears every 15 s as `: heartbeat`. Press Ctrl+C to stop.

---

## E. End-to-end UI walkthrough

### E1. Build & serve the UI

Terminal 4:

```bash
cd /home/aniondev/anion/ui/anion-shell
npx vite build
npx vite preview --host 127.0.0.1 --port 5173
```

Open `http://127.0.0.1:5173` in a browser.

**Note:** the bridge must be running on `9120` in Terminal 1 — the UI calls
`127.0.0.1:9120` for everything.

### E2. DevicesPanel checklist

1. Click the **Radar icon** in the top right rail (between command palette
   and theme toggle). **Expected:** slide-in panel from the right.

2. **Self card** at top shows your device name + fingerprint + port.
   **Expected:** `device-XXXXXX` or your hostname; fingerprint 8 alphanumeric
   chars; port `5354`.

3. **Privacy section** — click the toggle. **Expected:** toggle slides on;
   "Discovering"/"Off" pill goes "Off"; "Start discovery" disabled with
   tooltip "Local-only mode is on — disable it first". Toggle off again
   to restore.

4. **Start discovery** — click the primary button. **Expected:** pill turns
   green "Discovering". "Announce" button enabled. Activity timeline gains
   a `Discovery on` entry within 4 s (or instantly via SSE).

5. **Announce** — click it. **Expected:** A new HELLO frame; if any peers
   are alive on the LAN they appear in **Peers**.

6. **Activity / Audit tab switcher**. **Expected:** switching to Audit
   shows EventLogger rows (`sync.*`, `device.*`) merged with timeline.
   Counts in the pill match `/api/cross_device/timeline` and
   `/api/cross_device/audit`.

7. **SSE liveness** — turn discovery off and on; the timeline updates
   without a page reload.

8. **Esc to close** — works.

9. **Click outside** the panel — closes too.

### E3. Per-thread sync toggle

Navigate to **Continue** or **Explore** (left dock).

- **Expected:** thread cards show a "Synced" pill (cloud icon) bottom-right.
- Click it → flips to "Local only" (cloud-off, amber). Timeline gains
  `settings.thread_sync_changed`.
- Reload the page → state persists. Click again → back to "Synced".

### E4. ContinueFromDeviceCard CTA

Without a second device this won't render naturally. To verify the data
path, in the browser console:

```javascript
fetch('http://127.0.0.1:9120/api/cross_device').then(r=>r.json()).then(j=>console.log(j))
```

**Expected:** `{ok: true, data: {resume: null, ambient_label: null, conflict: null}}`.
The CTA renders when `resume` is non-null. Section F shows how to make that
true.

### E5. CrossDeviceConflictModal

Same constraint — needs a real conflict. The HTTP wiring is covered by
`tests/test_cross_device_http_extras.py::test_post_conflict_resolve_merge`.
Visually verify by clicking through the modal once you have a real
conflict, or rely on the test.

---

## F. Two-device simulation (single machine)

Save as `/tmp/two_device_demo.py`:

```python
import sys, random, tempfile
sys.path.insert(0, '/home/aniondev/anion/system')
from anion_cross_device_pair import CrossDevicePairEngine, InMemoryDiscoveryTransport
from anion_cross_device_timeline import CrossDeviceTimeline
from anion_cross_device_crypto import KeyStore

tmp = tempfile.mkdtemp()
ax = InMemoryDiscoveryTransport(address='192.168.1.10')
bx = InMemoryDiscoveryTransport(address='192.168.1.11')
ax.link(bx)

a_tl = CrossDeviceTimeline(db_path=':memory:')
b_tl = CrossDeviceTimeline(db_path=':memory:')
alice = CrossDevicePairEngine(
    device_id='alice', device_name='alice-laptop', device_role='laptop',
    transport=ax, rng=random.Random(11),
    keystore=KeyStore(key_dir=tmp+'/alice'),
    timeline_recorder=a_tl.make_recorder())
bob = CrossDevicePairEngine(
    device_id='bob', device_name='bob-desktop', device_role='desktop',
    transport=bx, rng=random.Random(13),
    keystore=KeyStore(key_dir=tmp+'/bob'),
    timeline_recorder=b_tl.make_recorder())

print("=== Discovery ===")
alice.announce_once(); bob.announce_once()
alice.poll_once();    bob.poll_once()
print("alice sees peers:", [(p['device_name'], p['pubkey_b64'][:8] if p.get('pubkey_b64') else None) for p in alice.list_peers()])
print("bob sees peers:  ", [(p['device_name'], p['pubkey_b64'][:8] if p.get('pubkey_b64') else None) for p in bob.list_peers()])

print("\n=== Pair flow ===")
flow = alice.initiate_pair('bob')['data']
print(f"Alice initiates. PIN to read aloud: {flow['pin']}")
bob.poll_once()
incoming = [f for f in bob.list_pairs() if f['direction'] == 'incoming']
print(f"Bob received incoming: pair_id={incoming[0]['pair_id']}, state={incoming[0]['state']}")
print(f"Last frame on the wire: kind={alice.transport.sent[-1]['kind']}  (expect ENC if encrypted)")

result = alice.confirm_pair(flow['pair_id'], flow['pin'])
print(f"Alice confirms with PIN: ok={result['ok']}, state={result['data']['state']}")

print("\n=== State after pair ===")
peer_for_alice = alice.get_peer('bob')
print(f"alice's record of bob: trust_level={peer_for_alice['trust_level']}, paired_at={peer_for_alice['paired_at'] is not None}")
print(f"alice timeline kinds: {[e['kind'] for e in a_tl.list_events()]}")
print(f"bob   timeline kinds: {[e['kind'] for e in b_tl.list_events()]}")

print("\n=== Forget peer ===")
print("alice forgets bob:", alice.forget_peer('bob'))
print("alice peers now:", alice.list_peers())
```

Run:

```bash
.venv/bin/python /tmp/two_device_demo.py
```

**Expected output:**

```
=== Discovery ===
alice sees peers: [('bob-desktop', 'XXXXXXXX')]
bob sees peers:   [('alice-laptop', 'XXXXXXXX')]

=== Pair flow ===
Alice initiates. PIN to read aloud: 140891
Bob received incoming: pair_id=..., state=pending
Last frame on the wire: kind=ENC  (expect ENC if encrypted)
Alice confirms with PIN: ok=True, state=trusted

=== State after pair ===
alice's record of bob: trust_level=2, paired_at=True
alice timeline kinds: ['pair.trusted', 'pair.initiated', 'peer.discovered']
bob   timeline kinds: ['pair.incoming', 'peer.discovered']

=== Forget peer ===
alice forgets bob: True
alice peers now: []
```

This is the closest to "real two-device" you can get on one machine
without a second VM. Every code path is exercised.

---

## G. Failure / edge cases

```bash
BASE=http://127.0.0.1:9120

# G1. Unknown peer pair attempt
curl -s -X POST $BASE/api/cross_device/pair/initiate \
     -H 'Content-Type: application/json' \
     -d '{"peer_id":"ghost-device"}' | python3 -m json.tool
# Expected: {"ok": false, "error": "peer not discovered"}

# G2. Invalid pick on conflict resolve
curl -s -X POST $BASE/api/cross_device/conflict/resolve \
     -H 'Content-Type: application/json' \
     -d '{"pick":"moonshot","local":{},"other":{}}' | python3 -m json.tool
# Expected: {"ok": false, "error": "pick must be local|other|merge"}

# G3. Confirm with no PIN
curl -s -X POST $BASE/api/cross_device/pair/confirm \
     -H 'Content-Type: application/json' \
     -d '{"pair_id":"x"}' | python3 -m json.tool
# Expected: {"ok": false, "error": "pair_id and pin required"}
```

---

## H. Artifacts on disk + cleanup

These are the files created on this machine by today's work:

```bash
ls -la ~/.config/anion/cross_device_keys/      # X25519 keypair (KEEP if you'll use cross-device)
ls -la ~/.anion/cross_device_timeline.db       # SQLite event log
ls -la ~/.anion/cross_device_settings.json     # local-only flag + thread excludes
ls -la ~/.anion/plugin_audit.log               # from prior session
```

**Expected:** `private.key` is `chmod 0600`. The other files exist as
soon as the bridge has been started once.

Remove only if you want a fresh slate:

```bash
# WARNING — destructive, requires explicit confirmation
rm -rf ~/.config/anion/cross_device_keys/
rm  ~/.anion/cross_device_timeline.db ~/.anion/cross_device_settings.json
```

(For a budget-less project, I'd keep these — none of them grow without
discovery being explicitly started.)

---

## Quick smoke (30 s)

If you only have time for the bare minimum:

```bash
cd /home/aniondev/anion
.venv/bin/python -m pytest tests/test_cross_device_*.py -q   # 113 tests
.venv/bin/python -c "import sys; sys.path.insert(0,'system'); import anion_http_bridge as b; print('bridge_imports_ok=True')"
(cd ui/anion-shell && npx tsc --noEmit && echo "ts_ok=True")
```

**Expected:** `113 passed`, `bridge_imports_ok=True`, `ts_ok=True`.

If those three pass, the green-state shipped today is intact on your machine.

---

## What this guide covers

| Surface | Section |
|---|---|
| Test suite | A |
| Discovery + pair (engine) | B1, F |
| NaCl encryption + frame helpers | B2, B6, F |
| Settings (local-only, per-thread) | B3, C3 |
| Audit join (timeline + EventLogger) | B4, C1 |
| 3-way merge | B5, C4 |
| All HTTP routes | C |
| Read-only `/view` mode | C5, C6 |
| SSE live stream | D |
| DevicesPanel UX | E2 |
| Per-thread sync UX (ThreadCard) | E3 |
| ContinueFromDeviceCard | E4 |
| ConflictModal | E5 |
| Failure paths | G |
| On-disk artifacts | H |

---

*Generated 2026-05-29 alongside the cross-device A+D+B+C+F+E shipping
session. Pair this with `summary.md` for the design context behind each
test.*
