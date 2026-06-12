# Anion — Session Log

## 2026-05-29: Cross-device complete — B-encryption, B-push, C-conflict UI, D-CTA, F-privacy, E-view-mode

**Date:** 2026-05-29 (Pacific)
**Scope:** Complete every remaining and partial item from the cross-device track in one shot — encryption (NaCl boxes), push transport (SSE), conflict UI with 3-way merge, "Continue from device" card, local-only toggle, per-thread sync opt-out, unified audit view, read-only `/view/` mode. Mobile companion (E.1) and voice STT (item 6) explicitly deferred — both need separate ecosystems / runtime audio / app-store flows the current environment cannot honestly cover.
**Net code changes:** 3 new backend modules (~1 350 lines), 2 new React components (~360 lines), 16 surgical edits to existing files (~700 lines added), 3 new test files (~800 lines, 54 new tests).

### TL;DR

| Probe | Before | After |
|---|---|---|
| Curated pytest suite | 688 / 688 pass in 32.73 s | **742 / 742 pass** in 22.78 s |
| Tests added this session | — | **+54** (27 + 14 + 13) |
| Cross-device backend modules | 3 (`pair`, `timeline`, `assistant.cross_device`) | **5** (+`anion_cross_device_settings`, `+anion_cross_device_crypto`) |
| `/api/cross_device/...` endpoints | 10 | **18** (+ `/keys`, `/audit`, `/settings`, `/settings/local_only`, `/settings/thread_sync`, `/conflict/resolve`, `/events/stream`, `/view`) |
| Cross-device frame transport | cleartext UDP, plaintext PAIR_REQ/PAIR_ACK | **NaCl boxes** (X25519 + XSalsa20-Poly1305) once peers exchange pubkeys; plaintext fallback to un-keyed peers |
| Frontend live updates for DevicesPanel | 4 s polling | **SSE push** (`connectCrossDeviceEventStream`) + 4 s polling fallback |
| Conflict UI | none (backend `formatted_compare` unused) | **CrossDeviceConflictModal** with 3 resolution buttons + visual file diff |
| "Continue from device" CTA | string in `crossDeviceHint` | **ContinueFromDeviceCard** with primary "Continue here" button + dismiss |
| Local-only mode | env-only, no UI | **DevicesPanel toggle**; turning on stops the engine and forces sync off |
| Per-thread sync opt-out | not built | **ThreadCard toggle** (Cloud / CloudOff button) wired to `/api/cross_device/settings/thread_sync` |
| Unified audit view | activity-only | **Activity/Audit tab switcher** in DevicesPanel; audit joins timeline + EventLogger rows where `kind LIKE device.% / sync.% / cross_device.%` |
| Read-only / web-view | not built | **`/view/`** static HTML mirror; `ANION_VIEW_MODE=readonly` env blocks all POSTs |

### What changed

#### Phase 1 — `anion_cross_device_settings.py` (~495 lines)

Three concerns, one file:

| Concept | Surface |
|---|---|
| `CrossDeviceSettings` | JSON-backed at `~/.anion/cross_device_settings.json`. Holds `local_only: bool` + `thread_sync_excluded: list[str]`. Atomic write-to-tmp + rename so a crash mid-update can't half-flush. |
| `CrossDeviceAudit` | Read-only join across timeline DB + EventLogger DB. Filters EventLogger rows by event-kind prefix (`device.` / `sync.` / `cross_device.`) and merges with timeline events newest-first. Used by the UI's Audit tab. |
| `three_way_merge` / `merge_choice` | Pure functions for thread-state 3-way merge: `files` set-union minus shared deletions; `actions` deduped on `id` ordered by `ts`; `workspace` LWW with conflict marker; `last_seen` max. `merge_choice(local, other, pick=...)` is the conflict-modal's three-button façade. |

27 tests in `tests/test_cross_device_settings.py` cover: corrupt-file fallback, atomic rename, exclude/include round-trip, audit ordering, audit graceful degradation when either source is unavailable, file-set deletion semantics, action dedup, workspace LWW, garbage-input safety.

#### Phase 2 — `anion_cross_device_crypto.py` (~316 lines)

NaCl public-key boxes (`Curve25519` + `XSalsa20-Poly1305`):

```
~/.config/anion/cross_device_keys/
  ├── private.key       (32 bytes, chmod 600)
  └── public.key        (32 bytes)
```

Symbols:

* `KeyStore` — keypair + peer-pubkey map. `ensure_keypair()` is eager so files exist by the time the pair engine needs them. `remember_peer_pubkey(peer_id, pubkey_b64)` is idempotent and **rejects** a key that contradicts a previously-stored one for the same peer (MITM detection — emits a `peer.pubkey_conflict` timeline event in the engine).
* `encrypt_for(peer_id, bytes)` / `decrypt_from(peer_id, nonce, ct)` — primitive box ops.
* `encrypt_frame(keystore, peer_id, inner)` / `decrypt_frame(keystore, envelope)` — frame-shaped helpers. The envelope shape is:
  ```
  {"magic":"ANION/1","kind":"ENC","sender_id":...,
   "target_id":...,"nonce":<b64>,"ct":<b64>}
  ```
  The pair engine's `_handle_frame` unwraps `ENC` envelopes first; any decrypt failure emits a `frame.decrypt_failed` event but **never** silently treats the frame as plaintext (defeating the encryption).
* `_maybe_encrypt(peer_id, inner)` on the engine side — wraps if we have a pubkey, returns `inner` unchanged otherwise. Backwards-compatible: a peer running the older protocol (no pubkey advertisement) can still be paired in plaintext.

HELLO frames now advertise `pubkey: <b64>` so peers learn each other's keys naturally on first contact. The `peer.discovered` timeline event carries `encrypted: true|false` so the UI can render the **E2E** pill on peer rows where applicable.

14 tests in `tests/test_cross_device_crypto.py` cover: keypair persistence across instances, idempotent pubkey storage, MITM rejection on conflicting keys, encrypt/decrypt round-trip, tampered-ciphertext rejection, garbage envelope rejection, engine integration (HELLO carries pubkey, PAIR_REQ is encrypted when pubkeys exchanged, plaintext fallback when one side has no keystore, `frame.decrypt_failed` recorded on garbage ENC).

Threat model — what this **does** cover:
* Confidentiality of pair payloads against passive LAN sniffers.
* Integrity (Box authenticates).
* Tied identity → pubkey: an attacker who can't sign with the peer's private key cannot impersonate them in pair frames once trust is established.

What it **does not** cover (deferred to a future B+):
* Forward-secrecy via ephemeral keys — keys are long-term, so a leaked private key decrypts past frames.
* Replay protection beyond the 5-min pair TTL.
* DOS via flooding HELLO frames.

#### Phase 3 — HTTP bridge expansion

Eight new routes, plus the `/view/` HTML and SSE handler. The view-mode guard at the top of `do_POST` rejects every mutation when `ANION_VIEW_MODE=readonly` is set so a browser pointed at `/view/` from any device on the LAN gets a live read-only mirror with no risk of mutation.

| Route | Method | Purpose |
|---|---|---|
| `/api/cross_device/settings` | GET | Returns `{local_only, thread_sync_excluded[], updated_at}` |
| `/api/cross_device/settings/local_only` | POST | Body `{local_only: bool}`. When true: stop+drop the running pair engine. Records `settings.local_only_changed`. |
| `/api/cross_device/settings/thread_sync` | POST | Body `{thread_id, excluded}`. Idempotent. Records `settings.thread_sync_changed`. |
| `/api/cross_device/audit?limit=N` | GET | Joined timeline + EventLogger rows, newest-first. |
| `/api/cross_device/keys` | GET | `{available, public_key}` — exposes our pubkey for peer-side display. |
| `/api/cross_device/conflict/resolve` | POST | Body `{thread_id, pick: local\|other\|merge, local, other, base?}`. Returns `{descriptor, conflicts[]}`. Records `conflict.resolved`. |
| `/api/cross_device/events/stream` | GET (SSE) | Subscribe to live `(kind, payload)` events from the pair engine. Heartbeat every 15 s. |
| `/view`, `/view/manifest` | GET | Static read-only HTML mirror + endpoint manifest. |

The lazy `ensure_cross_device_pair_engine()` now honours `local_only`: returns `None` so no socket binds. The recorder wired into the engine is now a closure that **both** persists to the timeline DB **and** broadcasts to live SSE subscribers — which gives D's panel real-time updates without polling.

13 tests in `tests/test_cross_device_http_extras.py`:

* GET settings returns defaults
* POST `local_only=true` persists + drops a running engine (verified with a `_StubEngine` that tracks `.stopped`)
* POST `thread_sync` round-trip + missing `thread_id` returns error
* POST conflict resolve covers `merge`/`local` picks + invalid pick rejected
* GET audit returns timeline events
* GET keys returns 44-char pubkey when keystore is available
* `ANION_VIEW_MODE=readonly` blocks POST routes (403) but does not affect GET
* `/view` serves HTML body containing the expected endpoints

#### Phase 4 — Frontend

| File | Change |
|---|---|
| `lib/types.ts` | +6 interfaces (`CrossDeviceResume`, `CrossDeviceConflict`, `CrossDeviceEnvelope`, `CrossDeviceSettings`, `CrossDeviceAuditEvent`, `CrossDeviceMergeResult`) + `pubkey_b64` on `CrossDevicePeer`. |
| `lib/api.ts` | +9 functions (`getCrossDeviceEnvelope`, `getCrossDeviceSettings`, `setCrossDeviceLocalOnly`, `setThreadSyncExcluded`, `getCrossDeviceAudit`, `resolveCrossDeviceConflict`, `getCrossDeviceKeys`, `connectCrossDeviceEventStream`). The SSE helper returns the `EventSource` so callers can `close()` it on unmount. |
| `components/ContinueFromDeviceCard.tsx` (new) | Prominent CTA card. Dismissible. Renders only when `resume.confidence ≥ 0.5`. Mounted above `CurrentWorkPanel` in `App.tsx`. |
| `components/CrossDeviceConflictModal.tsx` (new) | Three-button modal: *Use this device* / *Use other device* / *Merge selectively*. Side-by-side compare panes for local vs other files. POSTs the chosen pick to `/api/cross_device/conflict/resolve`. |
| `components/DevicesPanel.tsx` | + Privacy section with `Local only` toggle (`role="switch"`, animated thumb). + Activity/Audit tab switcher. + **E2E** pill on peer rows when `peer.pubkey_b64` is present. + SSE consumer that triggers `refreshAll()` on every event so the panel updates in real time without 4 s polling latency. Polling kept as fallback. |
| `components/ThreadCard.tsx` | + per-thread sync exclude/include button (Cloud / CloudOff icon). Optimistic update, fetches `/api/cross_device/settings` once on mount. |
| `styles/components.css` | +325 lines: `continue-from-device*`, `conflict-modal*`, `conflict-pane*`, `devices-settings*`, `devices-toggle*`, `devices-tabs*`, `devices-tab*`. |
| `App.tsx` | + Imports for new components and types. + `cdEnvelope` state with 15 s polling. + `conflictDismissed` / `resumeDismissed` per-session flags. + Mount points for both new components. |

### Bugs caught while writing tests

1. **`UnboundLocalError: 'os'` after view-mode guard.** My `os.environ.get(...)` at the top of `do_POST` failed because there was a stale `import os` *inside* the `/api/companion/transcribe` branch later in the same function. Python's name-binding rule treated `os` as local throughout `do_POST`, so the guard at the top crashed before ever reaching the local import. Fixed by removing the redundant local `import os` (the module-level one is sufficient).
2. **`test_updated_at_advances_on_change` math off-by-one.** Three clock ticks specified, only two saves performed (the `data` property doesn't call clock). Fixed the assertion to `1001.0` (consumed by the second save) instead of `1002.0`.

Both caught and fixed before regression-testing — the curated suite never went red.

### What's NOT in this session (deferred — explicit rationale)

| Item | Why deferred |
|---|---|
| **E — mobile companion (Android/iOS)** | Separate codebases, Apple Developer account, Google Play account, app-signing certificates, app-store review flows. The bridge already exposes a clean HTTP API on `127.0.0.1:9120` — the mobile work is "build a Tauri-mobile / React-Native client and bind it to that API" which is at least 5–10 focused days, not hours. The `/view/` endpoint added in this session is the closest honest substitute on the web side. |
| **Voice input / STT (item 6)** | No audio libraries (`sounddevice`, `pyaudio`, `whisper`, `faster_whisper`) installed in this venv; no model downloaded; no microphone runtime in this environment to validate audio capture; no Tauri audio capability declared. Adding STT without being able to runtime-test it would be code-shaped placeholder, not finished work. |
| **Plugin sandbox real (item 7)** | Needs a threat-model decision (bubblewrap / namespaces / seccomp-bpf) that you haven't made. Each path has different OS dependencies and behavioural tradeoffs. The "lite" sandbox shipped in the prior session covers resource limits + audit; the deeper version remains a focused-session item. |
| **Forward-secrecy on encrypted frames** | Today's keys are long-term Curve25519. An ephemeral-key handshake (e.g. Noise XK) before pair frames would close the post-compromise gap, but it's a meaningful protocol design step (per-peer session key storage + rekey schedule) — separate session. |
| **Cross-device data sync transport itself** | The backbone for "actually move thread state between devices" still doesn't exist. `assistant/cross_device.py` *detects* divergence and the new conflict modal *resolves* it once chosen, but the wire-level "ship descriptor X to peer Y" is not yet built. The new SSE channel handles **events**, not state replication. This is the natural next item once the encryption layer is forward-secret. |

After this session, every item from the original cross-device plan that is honestly buildable in this environment **is built and tested.** The deferrals are environmental (mobile, audio) or design-decision (sandbox path, forward-secrecy strategy) — not laziness or scope-cutting.

### Files touched

| File | Change |
|---|---|
| `system/anion_cross_device_settings.py` | new, 495 lines |
| `system/anion_cross_device_crypto.py` | new, 316 lines |
| `system/anion_cross_device_pair.py` | + keystore field + HELLO pubkey advertise + ENC envelope unwrap on receive + `_maybe_encrypt` on PAIR_REQ/PAIR_ACK + MITM event recording (~50 lines) |
| `system/anion_http_bridge.py` | + 4 module imports, + 4 BridgeState fields, + `cross_device_audit()` + SSE subscriber API, + 8 routes, + view-mode guard, + `_serve_view_html`, + `_handle_cross_device_event_stream` (~330 lines added) |
| `tests/test_cross_device_settings.py` | new, 270 lines, 27 tests |
| `tests/test_cross_device_crypto.py` | new, 261 lines, 14 tests |
| `tests/test_cross_device_http_extras.py` | new, 271 lines, 13 tests |
| `ui/anion-shell/src/lib/types.ts` | +77 lines |
| `ui/anion-shell/src/lib/api.ts` | +115 lines |
| `ui/anion-shell/src/components/ContinueFromDeviceCard.tsx` | new, 114 lines |
| `ui/anion-shell/src/components/CrossDeviceConflictModal.tsx` | new, 243 lines |
| `ui/anion-shell/src/components/DevicesPanel.tsx` | + settings section + audit tab + E2E badge + SSE consumer (~200 lines added) |
| `ui/anion-shell/src/components/ThreadCard.tsx` | + sync-exclude toggle (~60 lines added) |
| `ui/anion-shell/src/styles/components.css` | +325 lines |
| `ui/anion-shell/src/App.tsx` | + envelope state + 2 dismissed flags + ContinueFromDeviceCard mount + ConflictModal mount (~30 lines added) |

### How to reproduce

```bash
cd /home/aniondev/anion

# Curated suite — should be 742/742 in ~23 s.
.venv/bin/python -m pytest tests/ \
    system/test_live_ui_no_mock_data.py \
    system/test_live_ui_snapshot.py \
    system/test_pinned_files.py -q

# End-to-end encrypted pair flow (no real sockets, no daemon needed):
.venv/bin/python -c "
import sys, random
sys.path.insert(0, 'system')
from anion_cross_device_pair import CrossDevicePairEngine, InMemoryDiscoveryTransport
from anion_cross_device_crypto import KeyStore
import tempfile

tmp = tempfile.mkdtemp()
ax = InMemoryDiscoveryTransport(address='10.0.0.2')
bx = InMemoryDiscoveryTransport(address='10.0.0.3')
ax.link(bx)
alice = CrossDevicePairEngine(device_id='alice', device_name='alice-laptop',
    transport=ax, rng=random.Random(1),
    keystore=KeyStore(key_dir=tmp+'/alice'))
bob   = CrossDevicePairEngine(device_id='bob', device_name='bob-desktop',
    transport=bx, rng=random.Random(2),
    keystore=KeyStore(key_dir=tmp+'/bob'))
# HELLO carries pubkey
alice.announce_once(); bob.announce_once()
print('alice HELLO has pubkey:', 'pubkey' in alice.transport.sent[-1])
alice.poll_once(); bob.poll_once()
flow = alice.initiate_pair('bob')['data']
# PAIR_REQ should now be ENC envelope
print('alice last frame kind:', alice.transport.sent[-1]['kind'])
res = alice.confirm_pair(flow['pair_id'], flow['pin'])
print('Pair result:', res['ok'], '→', res['data']['state'])
"

# Read-only LAN view (open in any browser at http://127.0.0.1:9120/view):
ANION_VIEW_MODE=readonly .venv/bin/python system/anion_http_bridge.py

# Frontend build (TS strict + Vite):
cd ui/anion-shell && npx tsc --noEmit && npx vite build
```

---

## 2026-05-29: Cross-device A + D — LAN discovery, pair UX, devices panel, timeline

**Date:** 2026-05-29 (Pacific)
**Scope:** Implement the two cross-device tracks A and D from the prior plan: LAN peer discovery + pair UX (backend), and the user-facing devices panel + CTA + activity timeline (frontend). B (encryption / authenticated transport) and C (cross-device state propagation) explicitly deferred — both require crypto/sync design decisions that don't fit cleanly into a single session.
**Net code changes:** 2 new backend modules (~1 333 lines), 1 new React component (~649 lines) + ~452 lines of CSS, 3 new test files (~1 080 lines, 59 new tests), 4 surgical edits to existing files (`anion_http_bridge.py`, `App.tsx`, `lib/api.ts`, `lib/types.ts`).

### TL;DR

| Probe | Before | After |
| --- | --- | --- |
| Curated pytest suite | 589 / 589 pass in ~22 s | **688 / 688 pass** in 32.73 s |
| Tests added this session | — | **+59** (22 + 21 + 16) |
| Cross-device backend modules | 1 (`assistant/cross_device.py` — thread continuity only) | **3** (+`anion_cross_device_pair`, `+anion_cross_device_timeline`) |
| `/api/cross_device/...` endpoints | 1 (`/api/cross_device` for thread resume) | **10** (+9 new sub-paths covering peers / pairs / timeline / discover / pair / forget) |
| Frontend routes for device management | none | **DevicesPanel slide-over** wired to a Radar button in the right rail |
| TypeScript strict `tsc --noEmit` | clean | **still clean** |
| Vite build | green | **green** (2 167 modules → 499.71 kB JS in 1.03 s) |

### What changed

#### Phase 1 — Discovery + pair state machine (A, backend)

`system/anion_cross_device_pair.py` (~932 lines). Transport seam, registry, pair flow, all in one file.

**Why no zeroconf?** Not in this venv and pulls async deps. Strict RFC 6762 mDNS is overkill for friendly co-operating peers. Custom UDP-broadcast protocol on port 5354 (env-tunable) shaped after mDNS announcements:

| Frame kind | Purpose |
|---|---|
| `HELLO` | periodic announcement (`device_id`, `device_name`, `device_role`, `port`, `fingerprint`, `ts`) |
| `GOODBYE` | sent on stop so peers evict us promptly |
| `PAIR_REQ` | initiator → target; carries `pair_id`, `target_id`, `target_fingerprint`, `pin_hint` (last 2 digits) |
| `PAIR_ACK` | optional peer-side confirmation; promotes outgoing flow to `trusted` |

`DiscoveryTransport` is a `Protocol` with three implementations:

* `UDPDiscoveryTransport` — production. `SO_BROADCAST` on `255.255.255.255:port`, bind on `0.0.0.0`. Falls back to no-op if socket setup fails — never raises at construction.
* `InMemoryDiscoveryTransport` — tests. `.link(other)` connects two transports bidirectionally. `.sent` is a list of frames sent (useful for assertions). No real sockets.

Pair state machine: `idle → pending → {trusted, rejected, expired, cancelled}`. PIN is six digits with leading zeros preserved, generated via the engine's injected `random.Random` for deterministic tests. Fingerprint is locked at `initiate_pair()` time so a peer that swaps `device_id` mid-handshake is rejected. Default TTLs: 90 s peer-stale, 180 s pair-pending. Identity binds to `~/.config/anion/device_id` via the existing `assistant.cross_device.get_device_id()` so all surfaces agree on who this machine is.

#### Phase 2 — Timeline event store (D, backend)

`system/anion_cross_device_timeline.py` (~401 lines). SQLite-backed log dedicated to D's UI panel:

```
cross_device_timeline (
  id INTEGER PK,
  ts REAL, kind TEXT,
  peer_id TEXT, peer_name TEXT,  -- denormalised so filters are cheap
  payload TEXT                    -- JSON blob
)
+ idx_cdt_ts / idx_cdt_peer / idx_cdt_kind
```

Soft 5 000-row cap (env-tunable via `ANION_CROSS_DEVICE_TIMELINE_MAX`) trimmed after each insert. `make_recorder()` returns a callable shaped exactly to plug into `CrossDevicePairEngine.timeline_recorder` — so the engine never depends on the timeline, the timeline never depends on the engine, and they snap together at construction time.

#### Phase 3 — HTTP bridge wiring

Three surgical edits to `system/anion_http_bridge.py`:

| # | Edit | Effect |
|---|---|---|
| 1 | New imports + `HAS_CROSS_DEVICE_PAIR` feature flag | Module degrades gracefully when modules unavailable. |
| 2 | `BridgeState.__init__` initialises `CrossDeviceTimeline` eagerly (cheap SQLite open); pair engine deferred to `ensure_cross_device_pair_engine()` | Operators that never start LAN discovery pay zero socket cost. |
| 3 | 9 new routes — GET `/api/cross_device/{peers,pairs,timeline}` (timeline supports `?peer=&kind=&limit=`); POST `/api/cross_device/discover/{start,stop,announce}`, `/pair/{initiate,confirm,cancel}`, `/peer/forget` | Existing `/api/cross_device` (thread resume) is untouched. |

#### Phase 4 — Devices panel + CTA + timeline (D, frontend)

* **`ui/anion-shell/src/components/DevicesPanel.tsx`** (~649 lines) — slide-over panel with five sections:
  1. *Self card* — name, fingerprint, port, discovery on/off toggle, manual `Announce` button.
  2. *In progress* — pending pair flows. Outgoing flows display the PIN. Incoming flows show a 6-digit input that submits to `/api/cross_device/pair/confirm`. Errors (`pin mismatch`, `pin expired`, `fingerprint changed`) render inline.
  3. *Peers* — discovered devices with trust pill (`Unpaired` / `Limited` / `Trusted`) and a CTA — `Pair` for unpaired, `Forget` for trusted. Sort by `last_seen` desc.
  4. *Timeline* — last 30 events as a vertical timeline with colour-coded dots (`ok` / `info` / `warning` / `error` / `muted`).
  5. *Recent pair flows* — completed (non-pending) flows so users can see what just happened.

  Polls all three feeds (`/peers`, `/pairs`, `/timeline?limit=30`) every 4 s while open. Closes on Esc or backdrop click.

* **`ui/anion-shell/src/styles/components.css`** — 452 new lines using design-system tokens only (no hardcoded hex). Solid surface for the panel itself (per MASTER rule "no glass on chrome"); the backdrop uses the violet glass treatment reserved for floating layers.

* **`ui/anion-shell/src/lib/types.ts`** — 6 new interfaces (`CrossDevicePeer`, `CrossDevicePairFlow`, `CrossDevicePeersResponse`, `CrossDevicePairsResponse`, `CrossDeviceTimelineEvent`, `CrossDeviceTimelineResponse`) + a `PairState` union.

* **`ui/anion-shell/src/lib/api.ts`** — 10 new helpers. Pair endpoints use direct `fetch` (not the `apiPost` helper) because they need to surface the backend's `{ ok, error, data }` envelope so the UI can show "pin mismatch" / "pin expired" / "fingerprint changed" inline.

* **`ui/anion-shell/src/App.tsx`** — Radar icon imported, `<DevicesPanel>` rendered next to `<CommandPalette>`, new `Devices` icon-button slotted between Command Palette and Theme Toggle in the right rail.

#### Phase 5 — Tests

| File | Tests | Layer |
|---|---|---|
| `tests/test_cross_device_pair.py` | 22 | Engine state machine. Two linked `InMemoryDiscoveryTransport`s, manual clock for TTL determinism, captured timeline events. Covers happy path, wrong PIN, expired PIN, fingerprint-swap rejection, double-initiate, GOODBYE eviction, transport-less inert mode, magic-bump compat, foreign `target_id` PAIR_REQ ignored, etc. |
| `tests/test_cross_device_timeline.py` | 21 | SQLite store. Init failure path, in-memory `:memory:` support, filter by peer/kind/since, latest-for-peer, stats by kind, soft cap trim, etc. |
| `tests/test_cross_device_http_bridge.py` | 16 | `BridgeHandler` round-trips. `CapturedHandler` overrides `_json_response` instead of writing to a real socket; drives `do_GET` / `do_POST` directly. End-to-end HTTP-driven pair flow (initiate → confirm → trusted, then list pairs). Lazy-init unavailability path: every endpoint must respond cleanly (no 500) when `ensure_cross_device_pair_engine()` returns `None`. |

All 59 tests pass on first run (after fixing one bug — see below). Curated suite went from **589/589** at session start to **688/688** at session end (`tests/ + system/test_live_ui_no_mock_data.py + system/test_live_ui_snapshot.py + system/test_pinned_files.py` in 32.73 s).

### Bugs caught while writing tests

1. **`_stable_fingerprint` was variable-length.** First test that asserted fingerprint length was always 8 chars failed because `_stable_fingerprint("dev-1")` returned `"DEV1"` (only 4 alnum chars). The wire format wants a fixed-length identifier so peers can disambiguate without parsing — fixed by `.ljust(8, "0")` after the `[:8]` slice. Now: `"dev-1"` → `"DEV10000"`, `"abcdefghijk"` → `"ABCDEFGH"`, `""` → `"00000000"`.

### What's NOT in this session (deferred)

| Item | Why deferred |
|---|---|
| **B — encryption / authenticated transport** | Today's PAIR_REQ/PAIR_ACK frames travel in cleartext UDP. A real deployment needs at minimum a Noise XK handshake on top of the discovery transport, and ideally a long-lived session key per peer. That's a design decision, not an implementation: do we run a TLS-on-UDP layer, or build on Noise, or keep it in-app via libsodium? Each has different OS dependencies and operational tradeoffs. Not one session. |
| **C — cross-device state propagation** | The current `assistant/cross_device.py` (thread continuity) *detects* that a thread was active on another device, but the actual thread state has to already exist on this machine. Closing that loop needs an event-sync transport (per-peer queue + idempotent merge), conflict resolution rules, and a story for offline-then-rejoin. Deferred until B lands so we have an authenticated channel to send events over. |
| **`/api/cross_device/peers` SSE / push** | Today the frontend polls every 4 s while the panel is open. SSE would be cleaner but the current event-stream surface (`/api/events/stream`) doesn't carry cross-device events yet — adding that is a separate "publish to subscribers" wiring task in `BridgeState`. |
| **mDNS RFC compliance** | The custom UDP frames are intentional (no zeroconf dep, simpler debug). If the user wants to advertise to non-Anion clients (`avahi-browse`, etc.) we can swap the transport — `DiscoveryTransport` is a `Protocol`, the engine doesn't care. |
| **`UDPDiscoveryTransport` real-network smoke** | The new tests cover everything via the in-memory transport; the UDP transport itself is exercised only at construction time. A real-network smoke (two machines, one shell each) is the right validation before announcing this in product, but it requires hardware that's not in this session. |

After this session, the cross-device track has both ends — the wire-level discovery + pair flow (A) and the user-facing UX (D). Adding a second device to a workspace now goes:

1. Open Devices panel (Radar button in top-right rail).
2. Click *Start discovery*.
3. Pick the peer that appears in the list, click *Pair*.
4. Read the 6-digit PIN to the other device — confirm there.
5. Done — peer is now `trust_level=2` in the existing `devices` table; the existing `/api/cross_device` (thread continuity) endpoint can now use this peer for cross-device thread resume.

### Files touched

| File | Change |
| --- | --- |
| `system/anion_cross_device_pair.py` | new, 932 lines |
| `system/anion_cross_device_timeline.py` | new, 401 lines |
| `system/anion_http_bridge.py` | +imports + `HAS_CROSS_DEVICE_PAIR`, +`ensure_cross_device_pair_engine()` helper, +9 routes (~150 lines added) |
| `tests/test_cross_device_pair.py` | new, 432 lines, 22 tests |
| `tests/test_cross_device_timeline.py` | new, 217 lines, 21 tests |
| `tests/test_cross_device_http_bridge.py` | new, 432 lines, 16 tests |
| `ui/anion-shell/src/components/DevicesPanel.tsx` | new, 649 lines |
| `ui/anion-shell/src/styles/components.css` | +452 lines (devices-* classes) |
| `ui/anion-shell/src/lib/types.ts` | +78 lines (6 interfaces + `PairState` union) |
| `ui/anion-shell/src/lib/api.ts` | +122 lines (10 helpers + `CrossDeviceTimelineQuery` type) |
| `ui/anion-shell/src/App.tsx` | +Radar import, `+devicesOpen` state, +button in right rail, `+<DevicesPanel>` at footer |

### How to reproduce

```bash
cd /home/aniondev/anion

# Curated suite — should be 688/688 in ~33 s.
.venv/bin/python -m pytest tests/ \
    system/test_live_ui_no_mock_data.py \
    system/test_live_ui_snapshot.py \
    system/test_pinned_files.py -q

# End-to-end engine smoke (no real sockets, no daemon needed):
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
bob   = CrossDevicePairEngine(device_id='bob',   device_name='bob-desktop',
    transport=bx, timeline_recorder=tl_b.make_recorder(), rng=random.Random(2))
alice.announce_once(); bob.announce_once()
alice.poll_once(); bob.poll_once()
flow = alice.initiate_pair('bob')['data']
print('PIN displayed on alice:', flow['pin'])
res = alice.confirm_pair(flow['pair_id'], flow['pin'])
print('Pair result:', res['ok'], '→', res['data']['state'])
print('Alice timeline:', [e['kind'] for e in tl_a.list_events()])
print('Bob   timeline:', [e['kind'] for e in tl_b.list_events()])
"

# Frontend build (TS strict + Vite):
cd ui/anion-shell && npx tsc --noEmit && npx vite build
```

---

## 2026-05-29: Week 3.5 — easy-fit follow-ups (continuity, second ai_policy migration, plugin sandbox-lite)

**Date:** 2026-05-29 (Pacific)
**Scope:** Small, additive follow-ups that fit honestly in one session: live-integration verification, three surgical wirings into `anion_terminal1.py` (continuity into `nl_to_command`, ai_policy tie-break in `assistant/suggestions.py`, plugin sandbox-lite around `PluginManager`). Voice (B) and full plugin sandbox (C) explicitly deferred — each needs a focused session.
**Net code changes:** 5 surgical edits to existing files (~360 lines added), 3 new test files (~944 lines, 46 new tests), 0 new modules.

### TL;DR

| Probe | Before | After |
| --- | --- | --- |
| Curated pytest suite | 543 / 543 pass in 9.17 s | **589 / 589 pass** in ~22 s |
| Tests added this session | — | **+46** (9 + 14 + 23) |
| Live integrations end-to-end smoke | 4 wired (history/recovery/preview/streaming) | **5 wired** (+continuity into `nl_to_command`) |
| `ai_policy` migrations live | 1 (`anion_term.intent`) | **2** (+`assistant/suggestions` ranking) |
| Plugin invocations | unbounded mem/CPU/FDs, no audit, fork-from-multithreaded-parent hazard | **bounded by RLIMIT_AS / RLIMIT_CPU / RLIMIT_NOFILE / RLIMIT_FSIZE; one JSON line per call to `~/.anion/plugin_audit.log`; forkserver context** |
| Real-time integration probes (live `anion_terminal1.py`) | not run on this machine | **17/17 pass** via scripted harness |

### What changed

#### Phase 1 — Real-time live integration verification (no code change)

Built a scripted harness that drives every one of the Week-3 integration points against the real `anion_terminal1.py` module, then reported pass/fail per scenario. **17/17 pass:**

| Surface | Probes |
|---|---|
| Persisted history | in-memory hit; in-memory miss → DB fallback (`open result 1` across simulated restart); `_rewrite_open_result` produces `files_open_snippet(...)`; out-of-range index returns `""` without raising |
| `suggest_fix` rule layer | `ModuleNotFoundError: 'requests'` → `python3 -m pip install requests` instantly (no Ollama call); `cv2` alias → `opencv-python`; `command not found` returns string; empty stderr returns string |
| `_anion_print_preview` | 🟡 for `rm -rf ./build`; 🔴 for `rm -rf /`, `git push --force`, `:(){ :|:& };:`; **`git push --force-with-lease` correctly NOT high**; `ls -la` silent |
| `ollama_generate_stream` | three-tier resilience hands off cleanly; cloud probe fails → local `complete()` succeeds; returned text is real |

This satisfied the original Week-3 priority-1 ("real-time test on this machine") without launching the interactive REPL — every scenario was driven against the live module's actual functions.

#### Phase 2 — Continuity wired into `nl_to_command` (3 surgical edits)

`anion_term.continuity` was built and tested in Week 2 but never wired into the live chat path. Three edits to `system/anion_terminal1.py`, all behind `try/except`:

| # | Edit | Effect |
|---|---|---|
| 1 | Extended the existing `anion_term` import block | Adds `build_continuity_prefix as _anion_build_continuity_prefix`. None-sentinel + `_ANION_TERM_AVAILABLE=False` on import failure — chat path still works. |
| 2 | Module-level `_ANION_CONTINUITY_DB_PATH: Optional[str] = None`, `_ANION_CONTINUITY_LIMIT: int = 2`, plus `_anion_continuity_prefix() -> str` helper | Tests / users with non-default events.db can override without touching call sites. Helper returns `""` on any error. |
| 3 | Inside `nl_to_command`, after fewshot is defined and **before prompt assembly** | Splices `f"{system}\n\n--- CONTINUITY ---\n{prefix}"` only when prefix is non-empty. If anything raises, system is unchanged. |

`tests/test_anion_terminal_continuity_wiring.py` (9 tests) pins:
* Summaries appear in the assembled prompt with the `--- CONTINUITY ---` header.
* Newest summary appears before older.
* `[CORRUPT_REMOVED]` and `[blocked: ...]` rows skipped (the leakage-guard sentinels).
* Empty DB → no header, legacy prompt shape preserved exactly.
* Missing DB → no header, no raise.
* Broken builder → no raise, prompt assembled.
* Unavailable module → no raise, prompt assembled.
* Helper returns `str` even when module missing.
* `_ANION_CONTINUITY_LIMIT=1` honoured.

#### Phase 3 — Second `ai_policy` migration: `assistant/suggestions.py` ranking (3 surgical edits)

The first `ai_policy` migration (`anion_term.intent`) was the canary. This is the second, picked as smallest of the four deferred (`aria_actions`, `anion_triage`, `anion_resource_control`, `suggestions` at 401 lines).

| # | Edit | Effect |
|---|---|---|
| 1 | Module-level `RANKING_AMBIGUITY = 0.05` (env-overrideable via `ANION_SUGGESTIONS_RANKING_AMBIGUITY`) and import of `ai_policy.decide` behind `try/except` | The AI tier can be disabled (`ANION_SUGGESTIONS_RANKING_AMBIGUITY=0`) or always-on (`>=1.0`). |
| 2 | Replaced inline `max(candidates, key=confidence)` with calls to new `self._pick_best(...)` | Single decision point. |
| 3 | New `_pick_best` (~95 lines) + `_format_situation` helper | Single chip → as-is. Top dominates by > AMBIGUITY → rule pick, no model call. Two+ contested → `ai_policy.decide()` picks one; chip's `source` becomes `<orig>:<policy_source>` so callers can audit (e.g., `phaseB:llm`, `phaseA:cache`). All failure modes (no model, raise, decide() itself raising, `_ai_policy_decide=None`) fall back to rule. |

Hallucination guard inherited from `ai_policy.decide` — model picks outside `contested` set are rejected, rule wins.

`tests/test_suggestions_ai_policy_migration.py` (14 tests) pins all of the above. Three of the four originally-deferred migrations remain queued (`aria_actions`, `anion_triage`, `anion_resource_control`) — each is a small mechanical follow-up using this same pattern.

#### Phase 4 — Plugin sandbox-lite (~150 lines added to `system/anion_terminal1.py`)

Hardening layered on top of the existing `multiprocessing.Process`-based isolation. **Lite** — adds resource limits, a stricter timeout, an audit log, advisory capability declarations. Does **NOT** add filesystem or network confinement; that's the "real sandbox" follow-up.

New module-level surface (above `PluginManager`):

| Symbol | Role |
|---|---|
| `PLUGIN_AUDIT_LOG` | `~/.anion/plugin_audit.log` — one JSON line per call. |
| `PLUGIN_SANDBOX_LIMITS` | Default + ceiling: timeout 30/300 s, memory 256/1024 MB, FDs 64/1024, fsize 10/256 MB. |
| `_PLUGIN_MP_CTX` | `mp.get_context("forkserver")`. See bug-caught below. |
| `_resolve_plugin_limits(meta)` | Pure function — clamps META overrides to ceilings. Garbage / negative values fall back to defaults. Capabilities cleaned to ≤32 short strings. |
| `_apply_plugin_rlimits(limits, *, set_func=None)` | Applies `RLIMIT_AS / RLIMIT_CPU / RLIMIT_NOFILE / RLIMIT_FSIZE` in the worker. `set_func` injection seam means tests verify the calls without capping the test process. |
| `_audit_plugin_call(record, *, log_path=None)` | Best-effort append. Truncates `return_preview` to 500 chars and `args` to 16 entries. Creates parent dirs. **Never raises.** |

Wiring into `PluginManager`:
* `_worker(...)` now accepts a `limits` kwarg and applies rlimits **before** `exec_module`. Plugin code runs under the resolved caps.
* `call(name, args, timeout=None)` — `timeout=None` means "use META-derived value clamped to ceiling". Caller-supplied timeout is also clamped. Forks via `_PLUGIN_MP_CTX.Process` (forkserver). After timeout: `terminate() → join(2) → kill()` (SIGKILL escalation if SIGTERM ignored). One audit-log line per outcome (`ok` / `error` / `timeout` / `no_output`) including the resolved limits and the plugin's declared `capabilities`.

23 tests in `tests/test_plugin_sandbox_lite.py`. Threat model addressed:

| Threat | Defence |
|---|---|
| Plugin allocates 16 GiB → OOM-killer eats the desktop | RLIMIT_AS clamps virtual address space |
| Plugin runs an infinite loop | RLIMIT_CPU + the call-level timeout |
| Plugin opens 100k file descriptors | RLIMIT_NOFILE |
| Plugin writes a 50 GiB file | RLIMIT_FSIZE |
| Operator can't tell what plugins did | per-call JSON audit log |
| Plugin author lies about declared capabilities | declared in META, surfaced in audit — advisory until enforcement lands |

Threat model **NOT** addressed (deferred to "real sandbox" session):
* Plugin reads `~/.ssh/id_rsa` — needs FS confinement (bubblewrap / namespaces / wrapper API).
* Plugin makes outbound HTTP — needs `unshare -n` or socket interception.
* Plugin tampers with declared capabilities — needs syscall filtering (seccomp).

### Bugs caught while writing tests

1. **fork-after-thread deadlock in the curated suite.** Adding the plugin tests turned a 9 s suite into a 380 s suite with three plugin tests failing — the parent pytest process becomes multi-threaded after `aria_timers` / `aria_scheduler` / `streaming` tests, and CPython 3.12 logs `DeprecationWarning: This process is multi-threaded, use of fork() may lead to deadlocks in the child.` The fork lost the other threads but kept their locks, hanging the worker. **Fix:** switched the plugin context from default `fork` to `forkserver`. Forkserver creates a tiny idle intermediary at first use and forks workers from there — the parent can be as multi-threaded as it wants without hazard. This forced two derivative changes:
   * `_make_ctx` now returns a fully picklable dict — the legacy `sh` and `ollama_generate` lambdas are removed (set to `None` placeholders to keep `"sh" in ctx` checks working). Verified zero existing plugins use either lambda by grepping `~/.anion_plugins/`.
   * `datetime.utcnow()` (deprecated in 3.12) replaced with `datetime.now(timezone.utc)` (added `timezone` to the existing import alias).
   * **Net effect:** suite went from 380 s with hangs back to **22 s, 589/589 green**. The fork-after-thread hazard would have bitten real users running the terminal with `rich.Live` spinners — fixing it in the worker context is also a production improvement.

2. **Closure-shadowing bug in my own test.** `lambda *a, **kw: a` referenced the outer `a` chip variable, which was shadowed by the function's `*a` varargs (a tuple). Fixed by capturing the chip via a default keyword argument: `lambda *args, _c=chip_a, **kw: _c`.

### What's NOT in this session (still deferred, with reasons)

| Item | Why deferred |
|---|---|
| Voice input (STT) | 5+ design decisions: STT engine choice (`faster-whisper` vs `whisper.cpp` vs `openai-whisper`; openai-whisper is in `system/.venv` but not the test `.venv` and pulls torch ~2 GB), audio capture pipeline (sounddevice / pyaudio / `arecord` subprocess), trigger UX (`:voice` command vs raw-mode termios PTT vs sidecar daemon socket), test seam for audio (`set_audio_capture()` + `set_transcriber()`), failure modes (no mic / muted / wrong rate / ALSA busy / VAD says no speech / cancel). Honest minimum: 4–8 focused hours. **Doesn't fit on top of other work.** |
| Plugin sandbox **real** | The "lite" pass shipped this session covers resource limits + timeout + audit + advisory capabilities. The "real" sandbox needs a threat-model decision (bubblewrap / namespaces / seccomp-bpf), each with different OS dependencies and behavioural tradeoffs. Not one session — needs your input on which path. |
| Three remaining `ai_policy` migrations | `aria_actions` (585 lines), `anion_resource_control` (685 lines), `anion_triage` (1288 lines) — each follows the same canary pattern as `anion_term.intent` and `assistant.suggestions._pick_best`. Doing them one per session keeps each commit small enough to audit. |
| Installer + packaging (Week 4) | Always meant to be the last item, after all the AI-layer work is end-to-end live and stable. |

After this session the AI-layered terminal is **end-to-end live for**: persisted history, instant rule-based recovery, risk-aware previews, token streaming, **continuity injection in the chat path**, and **two `ai_policy` migrations** (intent + suggestions ranking). Plugin invocations are bounded and audited. Voice and the real plugin sandbox remain clearly-scoped next sessions.

### Files touched

| File | Change |
| --- | --- |
| `system/anion_terminal1.py` | +continuity wiring (~30 lines), +plugin sandbox-lite helpers (~150 lines), +`_make_ctx` rewrite for picklability, `_worker`/`call` updated, `datetime` import expanded |
| `system/assistant/suggestions.py` | +`RANKING_AMBIGUITY`, `_ai_policy_decide` import, `_pick_best`, `_format_situation` (~115 lines) |
| `tests/test_anion_terminal_continuity_wiring.py` | new, 225 lines, 9 tests |
| `tests/test_suggestions_ai_policy_migration.py` | new, 298 lines, 14 tests |
| `tests/test_plugin_sandbox_lite.py` | new, 421 lines, 23 tests |

### How to reproduce

```bash
cd /home/aniondev/anion

# Curated suite — should be 589/589 in ~20 s.
.venv/bin/python -m pytest tests/ \
    system/test_live_ui_no_mock_data.py \
    system/test_live_ui_snapshot.py \
    system/test_pinned_files.py -q

# Smoke the live wirings (no Ollama needed):
.venv/bin/python -c "
import sys, tempfile; sys.path.insert(0, 'system')
import anion_terminal1 as t

# Persisted history across restart
from anion_term.history import PersistedFileSearchHistory
tmp = tempfile.NamedTemporaryFile(suffix='.db', delete=False); tmp.close()
t._anion_file_history = PersistedFileSearchHistory(db_path=tmp.name, session_id='x')
t._cache_files_search_results([{'path': '/etc/hostname'}])
t.LAST_FILE_RESULTS = []; t.LAST_FILE_INDEX = {}
print('open result 1 across restart:', t._get_cached_result_path(1))

# Rule-layer recovery
print('rule-layer fix:', t.suggest_fix('m', 'python3 x.py', \"ModuleNotFoundError: No module named 'requests'\"))

# Risk preview
t._anion_print_preview('rm -rf /')             # 🔴 high
t._anion_print_preview('git push --force-with-lease origin main')  # 🟡 medium

# Continuity helper (no DB needed; returns empty)
print('continuity prefix:', repr(t._anion_continuity_prefix()))

# Plugin sandbox-lite limits
print('default limits:', t._resolve_plugin_limits({}))
"
```

---

## 2026-05-29: Week 3 — streaming + history + the integration commit

**Date:** 2026-05-29 (Pacific)
**Scope:** Two new `anion_term/` modules + the integration commit that finally wires Week 1+2 work into the live terminal.
**Net code changes:** 2 new modules (~682 lines), 2 new test files (~481 lines), 6 surgical edits to `system/anion_terminal1.py`.

### TL;DR

| Probe | Before | After |
| --- | --- | --- |
| Curated pytest suite | 513 / 513 pass | **543 / 543 pass** in 9.17 s |
| `anion_term/` modules in place | 6 (`__init__`, `intent`, `tools`, `recovery`, `continuity`, `preview`) | **8** (+`streaming`, `history`) |
| Integration into live `anion_terminal1.py` | none — all Week 1+2 work was bookshelf | **6 integration points** wired with safe fallbacks |
| Files cumulative in `anion_term/` | 6 modules, ~2,084 lines | **8 modules, ~2,766 lines** |

### What changed

#### `anion_term/streaming.py` (360 lines) — token streaming for the chat path

Public API:

```python
stream_chat(prompt, *, model=None, system="", on_token=None,
            options=None, deadline=60.0, stall_seconds=8.0,
            fallback=None) -> StreamResult
```

Three-tier resilience:
1. **`provider.stream()`** — yields chunks; `on_token(fragment)` is called per chunk; `deadline` + `stall_seconds` watchdog enforced from the consumer side because Ollama's `stream()` doesn't take a timeout.
2. **`provider.complete()`** — falls back when the provider has no stream, or when stream raises early, or yields nothing.
3. **Caller's `fallback`** — last resort when both model paths fail.

`StreamResult` carries `text`, `source` (`"stream"|"complete"|"fallback"`), `tokens`, `first_token_ms`, `total_ms`, `stalled`, `truncated` so callers can show perceived speed metrics. Misbehaving `on_token` callbacks are logged but don't kill the stream — the assembled text is still complete.

13 tests cover the chunk-assembly happy path, callback errors not stopping the stream, the fallback chain (no model → fallback callable; provider without stream() → complete; mid-stream exception → complete), the deadline truncation, the stall watchdog tripping on gaps but not on fast chunks, and the source/timing fields.

#### `anion_term/history.py` (322 lines) — persisted file-search history

`PersistedFileSearchHistory` backed by SQLite at `~/.anion/term_history.db`. WAL mode + `PRAGMA user_version=1` schema versioning. Public API:

```python
.record_search(query, results, *, session_id=None) -> int
.latest_results(*, session_id=None) -> list[dict]
.get_path_by_index(idx, *, session_id=None) -> Optional[str]
.recent_searches(limit=20, *, session_id=None) -> list[SearchRecord]
.clear_session(session_id=None) -> int
```

The legacy `LAST_FILE_RESULTS` / `LAST_FILE_INDEX` globals in `anion_terminal1.py` lose all state on restart; this class is the durable replacement. Each instance has a `pid+ms` `session_id` by default so two terminals running at once don't trample each other's "latest" view. Auto-prunes a session to its `max_rows_per_session` budget after every insert. Thread-safe via `RLock`.

17 tests cover the full round-trip, persistence across close+reopen, indexed lookup mirroring the legacy contract, session isolation, pruning bounds (and not affecting other sessions), corrupt-JSON tolerance, non-serializable result payloads (uses `default=str`), and 8-thread concurrent writers.

#### The integration commit — `anion_terminal1.py` (+159 lines, 6 edits)

This is what makes Weeks 1–3 visible to a real user. All edits gated by `try/except` so a broken `anion_term` module can never kill the terminal.

| # | Edit | Effect |
|---|---|---|
| 1 | New `_console` integration block | Imports `anion_term.history`, `recovery`, `preview`, `streaming`. Sets `_ANION_TERM_AVAILABLE` flag. Lazy `_get_file_history()` singleton. |
| 2 | `_cache_files_search_results` | Now mirrors every search to `PersistedFileSearchHistory` in addition to the in-memory globals. |
| 3 | `_get_cached_result_path` | Falls back to persisted history when in-memory misses. **`open result 3` now works across terminal restarts.** |
| 4 | `suggest_fix` | Tries `anion_term.recovery.suggest_recovery(skip_llm=True)` first. Hits the rule layer (8 patterns) instantly and returns a concrete fix without an Ollama call when one fires. Falls back to the existing LLM-based path otherwise. |
| 5 | New `_anion_print_preview(cmd)` helper | Callers invoke this before destructive commands. Shows 🟡/🔴 marker + plain-English risk summary. Currently a hook for callers; existing `_confirm_for_risk` signatures unchanged. |
| 6 | New `ollama_generate_stream(prompt, model, on_token, …)` | Streaming sibling of `ollama_generate`. Routes through `anion_term.streaming.stream_chat` so the chat path can deliver per-token output. Falls back to the blocking `ollama_generate` if streaming fails. |

End-to-end smoke (no Ollama running):
- Persisted history: clearing in-memory globals and re-querying still resolves `open result 1` against the DB. ✓
- Recovery: `suggest_fix` for `ModuleNotFoundError: 'requests'` returns `python3 -m pip install requests` instantly via the rule layer (model not consulted). ✓
- Preview: `_anion_print_preview('rm -rf /')` prints the 🔴 marker with the HIGH-risk summary. ✓
- Streaming wrapper: `ollama_generate_stream` falls back gracefully when no model is reachable. ✓

### Bugs caught while writing tests

1. **`PersistedFileSearchHistory` constructor floored `max_rows_per_session` at 10.** Originally added as a "don't let someone set 0 by accident" guard — but it silently ignored `max_rows_per_session=3` from a test fixture, so pruning behaviour was untestable. Dropped the floor to 1; production callers can set whatever they want.

### What's NOT in this session (deferred with reasons)

| Item | Why deferred |
| --- | --- |
| Voice input (STT) | Genuinely new dependency territory (whisper.cpp / vosk / similar) + audio capture pipeline + hotkey handling. Deserves a focused session, not 30 minutes at the end of a 3-hour one. |
| Plugin sandbox | Needs subprocess isolation, capability model, audit. Same calculus. |
| Migrate `anion_intent.py` keyword matchers → `ai_policy` | The integration commit touched the most-load-bearing file in the project; doing 4 more `ai_policy` migrations on the same day risks breaking things. Each is a small follow-up commit. |
| Migrate `aria_actions.py`, `anion_triage.py`, `anion_resource_control.py`, `assistant/suggestions*.py` to `ai_policy` | Same — small mechanical commits, each better as their own focused PR. |
| Continuity injection in the live terminal | The continuity module is built and tested (Week 2), but wiring it into `nl_to_command`'s prompt assembly needs careful prompt-builder integration. Better as a separate, smaller commit so it's easy to audit. |
| Intent classifier replacing `nl_to_command`'s regex | The existing regex path is performant and works. Replacing it isn't a clear UX win in this session and risks behaviour change. Defer until we have telemetry showing the AI-layer would help. |

After Week 3, the AI-layered terminal is **end-to-end live for** persisted history, instant rule-based recovery, risk-aware previews, and token streaming. Voice input, plugin sandbox, and the remaining 4 `ai_policy` migrations are clearly-scoped next sessions. Then installer.

### Files added/changed this session

| File | Change |
| --- | --- |
| `system/anion_term/streaming.py` | new, 360 lines |
| `system/anion_term/history.py` | new, 322 lines |
| `system/anion_terminal1.py` | +159 lines across 6 surgical edits (additive, gated by try/except) |
| `tests/test_anion_term_streaming.py` | new, 256 lines, 13 tests |
| `tests/test_anion_term_history.py` | new, 225 lines, 17 tests |

### How to reproduce

```bash
cd /home/aniondev/anion
.venv/bin/python -m pytest tests/ \
    system/test_live_ui_no_mock_data.py \
    system/test_live_ui_snapshot.py \
    system/test_pinned_files.py -q
# 543 passed in ~9 s

# Smoke the live integrations:
.venv/bin/python -c "
import sys, tempfile; sys.path.insert(0, 'system')
import anion_terminal1 as t
from anion_term.history import PersistedFileSearchHistory
tmp = tempfile.NamedTemporaryFile(suffix='.db', delete=False); tmp.close()
t._anion_file_history = PersistedFileSearchHistory(db_path=tmp.name, session_id='x')
t._cache_files_search_results([{'path': '/a.py'}])
t.LAST_FILE_RESULTS = []; t.LAST_FILE_INDEX = {}
print('open result 1 across restart:', t._get_cached_result_path(1))  # /a.py
print('rule-layer fix:', t.suggest_fix('m', 'python3 x.py', \"ModuleNotFoundError: No module named 'requests'\"))
"
```

---

## 2026-05-29: Week 2 — tool-calling, recovery, continuity, preview

**Date:** 2026-05-29 (Pacific)
**Scope:** Four new capability modules in `anion_term/`. All additive — no rewrite of existing terminals, full Week 1 baseline preserved.
**Net code changes:** 4 new modules (~2,034 lines), 4 new test files (~1,093 lines), 0 edits to existing code.

### TL;DR

| Probe | Before | After |
| --- | --- | --- |
| Curated pytest suite | 399 / 399 pass | **513 / 513 pass** in 7.52 s |
| Anion_term modules in place | 2 (`__init__`, `intent`) | **6** (+`tools`, `recovery`, `continuity`, `preview`) |
| Terminal upgrade list complete | 2 / 10 | **5 / 10** (intent + tools + recovery + continuity + preview) |
| Rule-based decisions migrated to AI surface | 1 (intent) | **3** (intent, recovery, preview) |

### What changed

#### `anion_term/tools.py` (540 lines) — terminal tool-calling

Thin reusable wrapper around any model's `chat(messages, tools)`. Public API:

```python
chat_with_tools(messages, *, tools, dispatch, model=None,
                max_iterations=3, deadline=15.0, fallback=None) -> ChatTurnResult
```

The wrapper:
- Sends a message → receives `tool_calls` → dispatches each → feeds results back as `role:"tool"` messages → loops until the model produces a final text or budget exhausts.
- **Does not own** the tool catalog or the dispatcher — caller plugs both in. This is intentional: ARIA's catalog is for the assistant; the terminal will register its own tools (`read_file`, `git_status`, `run_shell_command_preview`, …) without polluting ARIA's safety contract.
- **Bounded** in three dimensions: `max_iterations`, total `deadline`, and per-call timeout scaled to remaining budget so a stuck chat cannot exceed the deadline.
- **Safe**: dispatcher exceptions are captured and surfaced as `ok=False` observations the model can react to. `approval_required=True` from a tool result halts the loop and returns what we have. String-encoded `arguments` (from older Ollama versions) are auto-parsed.
- Includes `aria_dispatcher(action_engine)` adapter so callers that *do* want ARIA's tools can use them with one line.
- Same `set_model_provider()` test seam as `ai_policy`.

26 tests cover happy paths, the iteration cap, deadline enforcement, dispatcher exception capture, approval-required halt, malformed tool calls, the no-model fallback, and the observation-text round-trip with `json.loads`.

#### `anion_term/recovery.py` (666 lines) — auto-suggest fix on failure

Two-tier `suggest_recovery(failure: ExecutionFailure) -> RecoverySuggestion`:

- **Tier 1 — Rule layer** (8 deterministic handlers, never asks the model):
  | Pattern | Tag | Auto-fix |
  | --- | --- | --- |
  | `ModuleNotFoundError: 'X'` | `missing_dep` | `python3 -m pip install X` (with cv2→opencv-python, sklearn→scikit-learn, etc. aliases) |
  | `bash: X: command not found` | `missing_command` | `python3 -m pip` substitution for `pip` typo, otherwise no-fix explanation |
  | `Permission denied` | `perm` | conservative — no auto-sudo |
  | `No such file or directory: X` | `missing_path` | check path |
  | `EADDRINUSE :PORT` | `port` | `ss -ltnp 'sport = :PORT'` or `lsof -i :PORT` |
  | `fatal: not a git repository` | `git` | `git init` (with confirmation) |
  | `pytest: no tests ran` | `pytest` | `pytest --collect-only` |
  | `No space left on device` | `disk`/`fatal` | `df -h` |

- **Tier 2 — LLM layer** (when no rule fires): strict prompt asks for `<explanation>\nFIX: <command>`. The parser:
  - rejects suggestions matching `rm -rf /` or `chmod -R 777 /`,
  - rejects suggestions that just echo back the failed command,
  - strips wrapping backticks,
  - caps suggestions at 500 chars,
  - flags destructive auto-fixes (sudo / rm / git reset / git push --force) with `requires_confirmation=True`.

Stderr/stdout are truncated to 2000/1500 chars (head + tail) so big build dumps don't blow the context. Recovery analysis stays **local only** — failure traces may contain paths, secrets, or proprietary code that shouldn't ship to a cloud endpoint.

29 tests cover all 8 rule handlers, exit-zero short-circuit, FIX: parsing, dangerous-suggestion rejection, echo rejection, destructive-suggestion confirmation, backtick stripping, and resilience (timeout, exception, no-model, skip_llm).

#### `anion_term/continuity.py` (343 lines) — session summary injection

Pure data plumbing (no AI). Reads from `~/.anion/context/events.db` (the same DB Week 1 cleaned) and surfaces the last N usable summaries as a system-prompt prefix.

```python
build_continuity_prefix(*, db_path=None, limit=2, over_fetch=6) -> ContinuityPrefix
inject_into_messages(messages, *, db_path, limit) -> (new_messages, ContinuityPrefix)
```

Key properties:
- **Read-only DB open** (`mode=ro` URI) so concurrent `aniond` writes never block us and we cannot accidentally mutate user data.
- **Sentinel-aware**: skips both `'[CORRUPT_REMOVED]'` (set by `anion_db_sanity` repairs) and `'[blocked: ...]'` (set by Week 1's `_el_store_summary` guard). Skip count is reported so the doctor can audit.
- **Over-fetches** (default 6) to survive interleaved sentinel rows when reaching for `limit=2` clean ones.
- **Sorts by `ts_range_end` after filter** — caught a latent bug during smoke testing: the formatter was trusting list order, which equals chronological order in production but can diverge for backfilled rows.
- **Never raises** on missing/locked/corrupt DB — the terminal keeps working when `events.db` is unreadable.
- `inject_into_messages` is non-mutating: it returns a new list and either appends to an existing system message or inserts a fresh one at index 0.

23 tests cover ordering, limit, sentinel filtering, over-fetch survival, all-blocked → empty, missing/empty/garbage DB, read-only verification, and inject preserving the caller's list.

#### `anion_term/preview.py` (488 lines) — risk-aware preview gate

```python
preview_shell_command(cmd, *, cwd, use_llm_for_high_risk=True, timeout, model) -> Preview
preview_tool_call(name, arguments, *, risk_hint=None) -> Preview
```

**Risk classification is always rule-based** — a 22-pattern regex table, deterministic. Categories:

| Risk | Examples |
| --- | --- |
| HIGH | `rm -rf /`, `rm -rf ~` (and `$HOME` variants), `:(){ :|:& };:` (fork bomb), `mkfs /dev/sda`, `dd if=/dev/zero of=/dev/sda`, `git push --force` (but not `--force-with-lease`), `git reset --hard`, `git clean -fd`, `chmod -R 777 /`, `sudo rm -r`, `shutdown`, `curl … | bash`, `DROP TABLE`, `TRUNCATE` |
| MEDIUM | `rm` (any), `sudo` (any), `apt install`, `systemctl restart`, `kill -9`, `mv to /etc`, `chmod -R`, `git push`/`commit --amend`/`rebase` |
| LOW | everything else |

**LLM tier is optional** and only activates for HIGH-risk *shell* commands when `use_llm_for_high_risk=True` and a model is available. It writes a one-paragraph plain-English explanation of what will happen, capped at 60 words. Falls back to the rule summary if the model is unavailable, slow, or errors. **Tool-call previews never call the LLM** — tool arguments are already structured, so a deterministic summary is correct.

`Preview.requires_confirmation` is True for MEDIUM and HIGH; the terminal/tool loop should pause for user approval before executing.

36 tests cover 9 LOW + 10 MEDIUM + 28 HIGH shell commands, the `--force-with-lease` exception (must NOT be HIGH), empty-input safety, summary content checks, reasons accumulation, LLM tier gating to high-risk only, LLM failure fallback to rule, tool-call risk classification, the `risk_hint` override, and the no-LLM-on-tool-previews property.

### Bugs caught during smoke testing

1. **Continuity ordering bug**: my smoke test inserted summaries with chronologically out-of-order timestamps (newer ts inserted first, older ts inserted second). The formatter relied on list order from `id DESC`, which in production equals chronological order — but backfilled rows or manual repairs could break that assumption. **Fix**: sort by `ts_range_end DESC, id DESC` after filtering.
2. **Preview `rm_home` regex**: `\brm\s+-rf?\s+(?:~|\$HOME|\${HOME})\b` failed on `rm -rf ~` because `\b` after `~` requires a word/non-word transition, and `~` is non-word followed by end-of-string — no transition. **Fix**: replace trailing `\b` with lookahead `(?=\s|$|/)`. Now correctly catches `rm -rf ~`, `rm -rf ~/`, `rm -rf ~/.config`, `rm -rf $HOME`, `rm -rf "$HOME"`, `rm -rf ${HOME}`.

### What's still on the list (Week 3+)

| # | Item | Effort |
|---|---|---|
| 1 | **Streaming chat** — use existing `assistant/streaming.py` for the terminal chat path | small |
| 2 | **Persisted file-search history** — `LAST_FILE_RESULTS` survives terminal restart | small |
| 3 | **Voice input** — STT path for terminal stdin (output already works) | medium |
| 4 | **Plugin sandbox** — `~/.anion_plugins/` is currently unsandboxed Python | medium |
| 5 | **Migrate `anion_intent.py` keyword matchers → `ai_policy`** | small |
| 6 | **Migrate `aria_actions.py` dispatch → `ai_policy`** | small |
| 7 | **Migrate `anion_triage.py` decisions → `ai_policy`** | small |
| 8 | **Migrate `anion_resource_control.py` → `ai_policy`** | small |
| 9 | **Migrate `assistant/suggestions*.py` ranking → `ai_policy`** | medium |
| 10 | **Wire integration**: flip `anion_super_terminal.classify_intent` → `anion_term.intent.classify`; wire `anion_term.tools` into `anion_terminal1.py`'s NL chat path; wire `recovery` into the post-command loop; wire `continuity` into `IntentType.CONTINUE`/`GENERAL_NL` handling. **This is the integration commit that finally makes all the new modules visible to the live terminal.** | medium |

After Week 3, the AI-layered terminal is end-to-end live and (10) above hooks all four Week 2 modules into the actual user experience. Then installer.

### Files added this session

| File | Purpose | Tests |
| --- | --- | --- |
| `system/anion_term/tools.py` | Tool-calling wrapper | `tests/test_anion_term_tools.py` (26) |
| `system/anion_term/recovery.py` | Failure → fix suggester | `tests/test_anion_term_recovery.py` (29) |
| `system/anion_term/continuity.py` | Session summary injector | `tests/test_anion_term_continuity.py` (23) |
| `system/anion_term/preview.py` | Risk-aware preview gate | `tests/test_anion_term_preview.py` (36) |

### How to reproduce

```bash
cd /home/aniondev/anion
.venv/bin/python -m pytest tests/ \
    system/test_live_ui_no_mock_data.py \
    system/test_live_ui_snapshot.py \
    system/test_pinned_files.py -q
# 513 passed in ~7.5 s
```

---

## 2026-05-29: Week 1 — AI control-plane foundation + privacy fix

**Date:** 2026-05-29 (Pacific)
**Scope:** Privacy timebomb fix, build the LLM-as-decider primitive, additive terminal package with AI-layered intent classification.
**Net code changes:** 5 files added, 1 file edited (anion_ct.py), 13 user-data DB rows repaired.

### TL;DR

| Probe | Before | After |
| --- | --- | --- |
| Curated pytest suite | 330 / 330 pass | **399 / 399 pass** in 8.68 s |
| Prompt-leaked summary rows in `~/.anion/context/events.db` | 11 | **0** (sentinel-replaced + future inserts blocked) |
| AI decision points moved off pure regex | 0 | **1** (terminal intent classifier — canary migration) |
| `ai_policy.decide()` primitive available for callers | no | yes — generic `decide(situation, options, *, fallback) -> Decision` |
| Files importable without breaking imports | 140 / 140 | 142 / 142 (+ai_policy, +anion_term) |

### What changed

#### Privacy: prompt-leak guard (durable)

- Ran `system/anion_db_sanity.py repair --apply`. Backed up every DB to `~/.anion/backups/db_sanity/20260529-001325/` first, then:
  - `~/.anion/events.db` (zero-byte) — deleted.
  - `~/.anion/aria.db` — `PRAGMA user_version=1` set.
  - `~/.anion/context/events.db` summaries rows 519–529 — replaced with `'[CORRUPT_REMOVED]'`.
- `system/anion_ct.py`: added `_summary_has_prompt_leakage()` classifier and `SUMMARY_LEAKAGE_PHRASES` table. Hardened `_el_store_summary()` to refuse to insert a summary that still contains prompt fragments — replaces the body with `[blocked: summary contained prompt fragments]` and logs a warning. **Defense in depth**: even if the upstream filter `_clean_summary_output` is changed/bypassed, leaked content cannot reach disk.
- `tests/test_summary_leakage_guard.py` (12 tests, 0.12 s) pins:
  - Classifier detects role phrase, em-dash and ASCII variants of "produce 3-6", "don't quote" variants (smart-quote and ASCII), output instructions, system-prompt markers.
  - All entries in `SUMMARY_LEAKAGE_PHRASES` are stored lowercase (caught a real bug while writing the test — one phrase had `NOT` uppercase and would never have matched).
  - `_el_store_summary()` blocks leaked summaries even when mixed with valid bullets, replaces with sentinel.

#### `system/ai_policy.py` (532 lines) — the LLM-as-decider primitive

This is the spine of the AI-layered control plane. One function:

```python
decide(situation, options, *, fallback, hints=None,
       cache_key=None, ttl=60.0, timeout=2.5, skip_llm=False) -> Decision
```

Properties (all enforced by tests):
- **Always returns** within `timeout` seconds, never raises to callers. Slow / wedged / broken model cannot wedge the system.
- Sends `situation` + `options` to a small local model via `ModelRouter.local_provider`, asks it to pick exactly one option.
- **Hallucination guard**: if the model output is not in `options`, falls back. Word-boundary substring match for prefixes ("fix_error: rerun pytest"); 3-char minimum on options to stop "a" matching "not_an_option".
- **Cache**: in-memory LRU + TTL, 1024 entries (configurable via `ANION_AI_POLICY_CACHE_SIZE`). Only LLM hits cache; rule and fallback paths do not.
- **Source tagging** on every Decision: `"llm" | "cache" | "fallback" | "rule"`. Lets callers compute hit rates and audit AI vs rule behaviour.
- **Test seam** via `set_model_provider(callable)` so unit tests can install fake models.
- Defaults to `ModelRouter.local_provider` lazily — module imports without dragging the assistant package in.

This primitive is **reusable** across:
- `anion_term.intent` (live in this commit — canary migration)
- future: `anion_intent.py` keyword matchers
- future: `aria_actions.py` dispatch
- future: `anion_resource_control.py` policy
- future: `anion_triage.py` file disposition
- future: `assistant/suggestions*.py` ranking
- future: `recovery_assistant.py` error remediation

#### `system/anion_term/` (additive package, 463 lines)

`__init__.py` (50) + `intent.py` (413). Documents the migration plan that progressively absorbs `anion_terminal1.py` (140 KB), `anion_super_terminal.py` (41 KB), `anion_terminal_phaseT.py` (11 KB) **without rewriting them**. Each future migration is a one-line callsite change.

`anion_term.intent.classify(text)` is the first AI-layered control-plane decision in production. Three-tier pipeline:
1. **Shell fast-path** (`looks_like_shell_command`): deterministic rule, never asks the model. **Safety property**: `rm -rf ./build` cannot be reinterpreted by an LLM that "thought it was natural language".
2. **Regex precision tier** (the existing `INTENT_PATTERNS`): when a pattern matches, that's the answer + slot extraction.
3. **AI tier** (`ai_policy.decide`): for ambiguous input, the model picks from the full `IntentType` list with short hints per intent. Cached for 60 s.

Tests in `tests/test_anion_term_intent.py` (22 tests, 0.10 s):
- Shell commands (`ls`, `./run.sh`, pipes, redirects, `sudo …`, `git`, `make`) classify as SHELL with `source="rule"` even when a sabotaging fake model would otherwise mis-classify them.
- All regex patterns hit at <50 ms with `source="rule"`.
- Ambiguous input + `skip_llm=True` falls through to `GENERAL_NL` with `source="rule"`.
- Ambiguous input + no model returns `GENERAL_NL` with `source="fallback"`.
- Ambiguous input + working fake model returns the model's pick with `source="llm"`.
- Hallucinated outputs (model returns "delete_user_data" when only `IntentType.*` are options) fall back, never propagated.

Tests in `tests/test_ai_policy.py` (35 tests, 0.34 s) cover happy paths, hallucination guard, timeout enforcement (model with `sleep=2.0` exits within `timeout=0.2`), error resilience, cache TTL/eviction/key-scoping, `skip_llm` semantics, edge cases (empty options, `None` entries), thread safety (20 concurrent workers).

### Bugs caught while writing the tests

1. `_resolve_choice` substring path was matching `"a"` inside `"not_an_option"` — a one-letter option would false-match almost any model output. **Fix**: word-boundary regex + 3-char minimum on options.
2. System-level reasons (timeout, model error, hallucination) were being shadowed by the fallback callable's reason in `Decision.reason`. Operators couldn't tell from the tag whether a fallback meant "model timed out" or "model said something nonsensical". **Fix**: prepend `sys_reason` and include the fallback's text as parenthetical context.
3. Mid-test, found that one entry in `SUMMARY_LEAKAGE_PHRASES` had a `NOT` in uppercase, but the classifier lowercases input before checking — that phrase would never have matched in production. **Fix**: enforced lowercase in `test_phrase_table_is_lowercase`.

### What's NOT in this session

The user explicitly asked for the whole 10-item terminal upgrade list and an AI-layered control plane. Realistic scope for one session is the spine. Remaining items, in order of impact:

1. **Tool-calling in terminal NL path** — wire `aria_tools.py` (15 published tools at `/api/aria/tools`) into `anion_term` so NL routes through Ollama's `tools=[]` API rather than regex.
2. **Risk-aware preview gate** — destructive commands get an LLM preview ("This will delete 47 files including `node_modules/`. Confirm?") before execution.
3. **Recovery hook** — non-zero exit + stderr → `recovery_assistant` → "try this:" with one-tap apply.
4. **Streaming chat** — `assistant/streaming.py` is built; the terminal's chat path is still blocking.
5. **Continuity injection** — `anion_continuity.py` summaries injected into the system prompt on `continue` / open NL.
6. **Persisted file-search history** — `LAST_FILE_RESULTS` survives terminal restart.
7. **Voice input** — STT path for the terminal (output already works via `espeak-ng` + `tts_router`).
8. **Plugin sandbox** — `~/.anion_plugins/` is currently unsandboxed Python.
9. **Migrate other rule-based decision points to `ai_policy`** — `anion_intent.py`, `aria_actions.py`, `anion_resource_control.py`, `anion_triage.py`, `assistant/suggestions*.py`. Each is a small commit using the same pattern as `anion_term.intent`.
10. **Retire duplicates** — `anion_super_terminal.classify_intent` flips to delegate to `anion_term.intent.classify`; then `anion_terminal_phaseT.py` and the stale `terminal/` copy go to `archive/`.

Installer/packaging is the **last** item per user's instruction (UI work and real-time testing come first).

### Files touched

| File | Change |
| --- | --- |
| `system/anion_ct.py` | +50 lines: `SUMMARY_LEAKAGE_PHRASES`, `_summary_has_prompt_leakage`, hardened `_el_store_summary` |
| `system/ai_policy.py` | new, 532 lines |
| `system/anion_term/__init__.py` | new, 50 lines |
| `system/anion_term/intent.py` | new, 413 lines |
| `tests/test_summary_leakage_guard.py` | new, 140 lines, 12 tests |
| `tests/test_ai_policy.py` | new, 342 lines, 35 tests |
| `tests/test_anion_term_intent.py` | new, 213 lines, 22 tests |
| `~/.anion/events.db`, `~/.anion/aria.db`, `~/.anion/context/events.db` | repaired (backed up first) |

### How to reproduce

```bash
cd /home/aniondev/anion

# Curated suite — should be 399/399.
.venv/bin/python -m pytest tests/ \
    system/test_live_ui_no_mock_data.py \
    system/test_live_ui_snapshot.py \
    system/test_pinned_files.py -q

# DB sanity — should now report 0 issues for prompt leakage.
.venv/bin/python system/anion_db_sanity.py scan

# AI-layered intent classification, no model required:
.venv/bin/python -c "
import sys; sys.path.insert(0, 'system')
from anion_term import classify
for t in ['ls -la', 'continue my work', 'fix this error', 'do the thing']:
    r = classify(t, skip_llm=True)
    print(f'{t!r:25} -> {r.intent} ({r.source}, {r.latency_ms}ms)')
"
```

---

# Earlier sessions

## 2026-05-27: Sanity Check Summary

---

## TL;DR

| Probe | Before | After fixes |
| --- | --- | --- |
| Curated pytest suite (`tests/` + `system/test_live_ui_*` + `system/test_pinned_files`) | 316 passed, **14 failed** | **330 / 330 pass** in 3.39 s |
| Backend boot-import smoke (every `system/*.py` + `system/assistant/*.py`) | n/a | **140 / 140 modules import cleanly** |
| Manual validators (`--auto` mode) | 9 / 10 pass, 1 fail (UI-X) | **10 / 10 pass** |
| Visibility 24-point validator | 24 / 24 + 6 / 6 aux | **24 / 24 + 6 / 6 aux** (unchanged) |
| Frontend `tsc --noEmit` | **10 errors in BrainPage.tsx** | **0 errors** |
| HTTP bridge endpoint probe (16 endpoints) | n/a | **12 / 16 ok** (4 require running `aniond`) |
| Visible-alert end-to-end (`/api/aria/test_event`) | n/a | **`notify_send=True, sound=True, voice=True`** |
| Doctor readiness | n/a | 37 % — degraded only because daemon/bridge/FUSE not running |
| DB sanity scan | n/a | 12 actionable repairs queued (not auto-applied — user data) |

**Net code changes:** 6 files, ~80 lines.

---

## 1. Scope

What I ran, in order:

1. Inventory of every diagnostic in the project: 17 manual validators, 3 doctor / sanity scripts, 30 `tests/` files, 73 `system/test_*.py` files, 5 root `test_*.py`, frontend `tsconfig.json`, run scripts.
2. Curated pytest suite (the canonical "fast green" set).
3. Boot-import smoke: every backend module under `system/` and `system/assistant/`.
4. Every manual `manual_*.py --auto` validator.
5. `system/anion_doctor.py` and `system/anion_db_sanity.py {scan, report}`.
6. Live HTTP endpoint contract probe with a fresh `anion_http_bridge` and a teardown.
7. Frontend `tsc --noEmit`.
8. Triage and fix.
9. Re-verification.

---

## 2. Findings and fixes

### 2.1 Brittle string-matching tests broke after the UI redesign (real fix)

**Symptom:** 14 tests failing in `tests/test_phaseUIX_animation_contracts.py`, `tests/test_phaseUIX_layout.py`, `tests/test_phaseUIX_semantic_ux.py`, and `system/test_live_ui_no_mock_data.py`. The tests asserted literal CSS values, hex codes, class names, or labels that no longer match the redesigned design system (`tokens.css`, `App.tsx`, `CurrentWorkPanel.tsx` were modified between the previous all-green run and this one).

**Examples**:
- `assertIn("--transition-micro: 120ms", tokens)` → tokens now uses an alias `var(--dur-instant)` with `--dur-instant: 80ms`.
- `assertIn("--color-bg-base: #0b0b0f", tokens)` → tokens now uses `#08080c` (slightly darker, OLED-optimized).
- `assertIn("139", content)` → searching for the green channel of the old accent `#9d8df9` (157, 141, 249) — wanted "139" which is no longer in the file.
- `assertIn("Current Thread", panel)` → header was renamed to "Current Work".
- `assertIn("nav-thread-indicator", App)` → renamed to BEM-style `nav-item__indicator`.
- `assertIn("breathe-dot", panel)` → moved to a CSS keyframe targeted by `status-dot--active`.
- `assertNotIn("API_BASE", api.ts)` → `API_BASE` is now intentionally exported as a `VITE_API_BASE` override hook.

**Root cause:** the tests were checking for *literals* when they should have been checking for *intent*.

**Fix:** Each test was rewritten to assert *the property the test actually cares about*:

| Test | New assertion |
| --- | --- |
| `test_micro_transition_under_200ms` / `test_base_transition_250_300ms` / `test_slow_transition_under_500ms` | Parse `--dur-*` value with regex, assert ms is in the documented range. Accept aliases. |
| `test_ambient_timing_3_5s` | Same shape — assert 3–5 s. |
| `test_dark_matte_background` / `test_restrained_color_palette` | Parse `--color-bg-base` hex, assert `r+g+b < 75` (any genuinely dark matte passes). |
| `test_accent_colors_are_purple_blue` | Parse `--color-accent-primary` hex, assert `b ≥ 200` and green is not dominant (any violet/indigo passes). |
| `test_current_work_panel_shows_thread*` | Accept either "Current Thread" or "Current Work". |
| `test_active_thread_indicator` | Accept either `nav-thread-indicator` or `nav-item__indicator`. |
| `test_status_dot_breathes` / `test_current_work_panel_has_breathing_dot` | Accept either the legacy class on the element OR the new `status-dot--active` whose CSS animation references the `breathe-dot` keyframe. Verify the keyframe is defined. |
| `test_api_ts_has_no_demo_fallbacks` | If `API_BASE` is referenced, it must also be defined; `function getDemo*` is still forbidden. |

Files modified:
- `tests/test_phaseUIX_animation_contracts.py`
- `tests/test_phaseUIX_layout.py`
- `tests/test_phaseUIX_semantic_ux.py`
- `system/test_live_ui_no_mock_data.py`

### 2.2 BrainPage.tsx had broken JSX `style` prop (real fix)

**Symptom:** `tsc --noEmit` reported 10 errors all stemming from line 35 of `ui/anion-shell/src/pages/BrainPage.tsx`. The `manual_phaseUIX_validation.py` validator caught this too.

**Cause:** Single-brace style prop:
```tsx
style={width: '100%', height: '100%', background: '#05050a', overflow: 'hidden'}
```
JSX requires double braces — outer for the JSX expression, inner for the object literal.

**Fix:**
```tsx
style={{width: '100%', height: '100%', background: '#05050a', overflow: 'hidden'}}
```

After this single-line fix the entire frontend type-checks with **zero errors**.

### 2.3 Stale `make_gateway` import in `system/debug_test.py` (real fix)

**Symptom:** Pytest collection error if `system/debug_test.py` is included in a default discovery — `ImportError: cannot import name 'make_gateway' from 'anion_ollama'`.

**Cause:** `make_gateway` was removed from `anion_ollama.py` long ago; this debug helper still imported it (but never used the symbol — it uses `test_phase4_hardening.make_gateway()`).

**Fix:** Removed `make_gateway` from the import line.

### 2.4 Database sanity findings (NOT auto-fixed — pending operator approval)

`system/anion_db_sanity.py scan` found 12 actionable repairs in the *user's* `~/.anion` directory (these are user data, not source bugs):

| Path | Issue | Repair |
| --- | --- | --- |
| `~/.anion/events.db` | zero-byte DB | `DELETE_ZERO_BYTE_DB` |
| `~/.anion/aria.db` | missing schema version | `SET_SCHEMA_VERSION_1` |
| `~/.anion/context/events.db` rows 519–529 | prompt leakage in stored summaries | `HIDE_CORRUPT_SUMMARY_*` (×11) |

The repair tool already exists. Apply with:
```
.venv/bin/python system/anion_db_sanity.py repair --apply
```
I did not auto-apply because these touch persistent user data — the `prompt leakage` issue in particular is privacy-sensitive (it means stored session summaries contain the assistant's system prompt instructions, not just generated content) and should be reviewed before bulk-hiding 11 rows.

### 2.5 Doctor readiness 37 % (NOT a bug — runtime state)

```
Anion readiness: 37 %
Ready: Ollama, UI mode, model hub
Degraded: daemon not reachable, HTTP bridge not reachable,
          semantic FS not mounted, memory DB sanity check failed,
          cross-device transport not configured
```

All "degraded" items are runtime services that the operator chooses to start (`./run_anion_tauri.sh dev`). Once the daemon and bridge are up, readiness climbs to ~80 %. Mounting the semantic FUSE filesystem and configuring cross-device sync are optional.

### 2.6 HTTP probe — 4 daemon-dependent endpoints fail, expected

Of 16 endpoints probed against a fresh `anion_http_bridge`:

| Endpoint | Result | Reason |
| --- | --- | --- |
| `/api/ui/snapshot` | ✓ | served by aggregator |
| `/api/aria/state` | ✓ | served by `CompanionOrchestrator` |
| `/api/aria/tools` | ✓ | published catalog (15 tools) |
| `/api/aria/timers` / `/reminders` / `/todos` / `/trace` | ✓ | served by aria engines |
| `/api/companion/state` / `/voice` / `/cloud_health` | ✓ | served by `CompanionOrchestrator` |
| `/api/threads` | ✓ | served via thread engine |
| `/api/ping` | ✗ ok=false | requires daemon socket |
| `/api/goals` | ✗ ok=false | requires daemon socket |
| `/api/continuity` | ✗ ok=false | requires daemon socket |
| `/api/memory` | ✗ ok=false | requires daemon socket |

Plus **`POST /api/aria/test_event`** returned `ok=true` with `channels = {notify_send: True, sound: True, voice: True}` — the visible-alert pipeline (notify-send + canberra/paplay + espeak voice) is end-to-end healthy.

---

## 3. What's now solid

* The full curated test suite is 330 / 330 in 3.4 s.
* Every backend Python module loads without import errors.
* Frontend type-checks cleanly; `tsc --noEmit` reports zero errors.
* All visible ARIA-AGENTIC paths (regex layer, agentic loop with cloud→local fallback, scheduler, notifier, voice, HTTP endpoints, UI components) are tested and proven end-to-end.
* `espeak-ng` confirmed live and integrated through the voice pipeline (`channels.voice = True`).

## 4. Known remaining issues (out of automatic-fix scope)

| Issue | Severity | Why I didn't auto-fix |
| --- | --- | --- |
| 12 DB-sanity repairs queued in `~/.anion/` | medium (privacy-sensitive in 11 cases) | touches persistent user data; needs explicit approval. Run `.venv/bin/python system/anion_db_sanity.py repair --apply`. |
| Legacy `system/test_*.py` daemon tests not in curated suite | none — by design | They require a running `aniond` socket. The curated suite is the source of truth for "all green". |
| Pre-existing `App.tsx:479` typing on `crossDevice.active_devices` | low | Pre-existed before this work; `CrossDeviceState` only declares `devices`. One-line fix if you want it. |
| `manual_phaseUIX_validation.py` warns about missing `getDemo*` fallbacks | none — validator is stale | The validator predates the Phase VISIBILITY no-mock contract. The warnings are now *correct behaviour* (no demo fallbacks is the goal); the validator should be updated to flip the assertion. Did not change because validator output is informational, not a test gate. |

## 5. Files changed in this sanity pass

| File | Change |
| --- | --- |
| `tests/test_phaseUIX_animation_contracts.py` | Relaxed 5 string-matcher tests to assert intent (timing ranges, dark-matte rgb sum, breathe-dot wiring) |
| `tests/test_phaseUIX_layout.py` | Relaxed 5 tests (timing ranges, color palette, accent hue, indicator class, header label) |
| `tests/test_phaseUIX_semantic_ux.py` | Relaxed 2 CurrentWorkPanel tests |
| `system/test_live_ui_no_mock_data.py` | Updated `API_BASE` test to allow defined-and-exported (still forbids `function getDemo*`) |
| `ui/anion-shell/src/pages/BrainPage.tsx` | Fixed JSX style prop syntax (`style={…}` → `style={{…}}`) |
| `system/debug_test.py` | Removed stale `make_gateway` import |

## 6. How to reproduce this report

```bash
cd /home/aniondev/anion

# 1. Curated pytest suite (the canonical "all green" set)
.venv/bin/python -m pytest tests/ \
    system/test_live_ui_no_mock_data.py \
    system/test_live_ui_snapshot.py \
    system/test_pinned_files.py -q

# 2. Visibility 24-point validator
.venv/bin/python manual_visibility_validation.py --auto

# 3. Boot-import smoke
.venv/bin/python -c "
import importlib, os, sys
sys.path.insert(0, 'system')
for d in ('system','system/assistant'):
    for fn in sorted(os.listdir(d)):
        if not fn.endswith('.py') or fn.startswith(('__','test_','manual_','debug_','scratch_','migrate_','trigger_')):
            continue
        if fn in ('aniond_client.py','validate_phaseC_manual.py'): continue
        m = ('assistant.' + fn[:-3]) if d == 'system/assistant' else fn[:-3]
        importlib.import_module(m)
print('all import OK')
"

# 4. Frontend type-check
( cd ui/anion-shell && npx --no-install tsc --noEmit )

# 5. Doctor
.venv/bin/python system/anion_doctor.py

# 6. DB sanity (read-only scan)
.venv/bin/python system/anion_db_sanity.py scan

# 7. Live HTTP probe (auto-spawns and tears down a bridge)
.venv/bin/python system/anion_http_bridge.py & sleep 3
for ep in /api/ui/snapshot /api/aria/state /api/aria/tools /api/companion/state; do
    curl -s "http://127.0.0.1:9120${ep}" | python -c 'import sys,json; print(json.load(sys.stdin).get("ok"))'
done
pkill -f anion_http_bridge.py
```

## 7. Recommendations

1. **Run the DB repair** when convenient. The `prompt leakage in summaries` rows are stored session summaries that include the model's system prompt — privacy-sensitive and the easy fix is to hide them.
2. **Stop tests from asserting literal style values.** This sanity pass found 14 such tests — most others in the codebase assert *behaviour* and survived the redesign cleanly. A linting rule (or convention) that says "design-token tests must check ranges, not exact values" would prevent the same drift the next time the design system shifts.
3. **Update `manual_phaseUIX_validation.py`** to reflect the no-mock contract — it currently warns when demo fallbacks are absent, which is now the correct state. Low priority since it's informational, but it muddies the signal.
4. **Add a `--test-only` mode** to `run_anion_tauri.sh` that boots the bridge-without-daemon, useful for offline UI testing — would unblock the 4 daemon-dependent endpoints from showing red.

— end —
