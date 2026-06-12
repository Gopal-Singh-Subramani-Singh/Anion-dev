# AnionD API (v0.2)

This document defines the **stable RPC contract** for AnionD — the AI OS daemon.
Once frozen, changes to this API should be **versioned**, not modified in place.

---

## Transport

* **Unix socket:** `~/.anion/aniond.sock` (override with `ANIOND_SOCK`)
* **Protocol:** one JSON request per connection
* **Encoding:** UTF-8

---

## Request Envelope

```json
{"op":"<string>","payload":{...}}
```

## Response Envelope

### Success

```json
{"ok":true,"data":{...}}
```

### Error

```json
{"ok":false,"error":"<string>"}
```

---

## Operations

### `ping`

Health check.

**Payload**

```json
{}
```

**Response**

```json
{"pong":true,"ts":1730000000.0}
```

---

### `intent_v1`

Return a structured intent plan. Deterministic if possible.

**Payload**

```json
{"text":"<user input>","client":"terminal|ui|test"}
```

**Response**

```json
{
  "goal":"<string>",
  "plan":["<string>","..."],
  "action":{
    "type":"SHELL|TOOL|CHAT",
    "content":"<string>"
  },
  "risk":"SAFE|MODERATE|DANGEROUS",
  "confidence":0.0,
  "route":"DETERMINISTIC|LOCAL_PLANNER"
}
```

---

### `policy_check`

Evaluate safety policy for a command. No auditing.

**Payload**

```json
{"cmd":"<shell command>","cwd":"<optional>"}
```

**Response**

```json
{
  "allow":true,
  "deny_reason":null,
  "risk":"SAFE|MODERATE|DANGEROUS",
  "confirm_required":false,
  "reasons":["..."]
}
```

---

### `preflight`

Evaluate safety policy **and log the decision**. This is the authoritative gate before execution.

**Payload**

```json
{
  "nl":"<original user text>",
  "cmd":"<proposed shell command>",
  "cwd":"<optional>",
  "client":"terminal|ui|test"
}
```

**Response**

```json
{
  "allow":true,
  "deny_reason":null,
  "risk":"SAFE|MODERATE|DANGEROUS",
  "confirm_required":false,
  "reasons":["..."]
}
```

---

### `receipt_log`

Append a terminal execution receipt to memory.

**Payload**

```json
{
  "nl":"<user input>",
  "intent_string":"<legacy or tool description>",
  "cmd":"<shell command>",
  "cwd":"<string>",
  "returncode":0,
  "stdout":"<string>",
  "stderr":"<string>",
  "risk":"SAFE|MODERATE|DANGEROUS",
  "undo":"<optional undo command>"
}
```

**Response**

```json
{"logged":true}
```

---

### `events_tail`

Fetch recent events from the context database.

**Payload**

```json
{"n":20,"source":"<optional>","contains":"<optional>","include_telemetry":false}
```

**Response**

```json
{
  "rows":[
    {
      "id":1,
      "timestamp":"2026-01-01T00:00:00Z",
      "source":"terminal|ai|system|app",
      "event":"<string>",
      "metadata":"{...json string...}"
    }
  ]
}
```

---

### `search`

Search memory or file vectors.

**Payload**

```json
{"query":"<string>","k":8,"mode":"keyword|hybrid|files_keyword|files_hybrid"}
```

**Response**

```json
{"rows":[...]}
```

---

## Sources and Conventions

### Allowed Sources

* `system` — daemon internals, telemetry, policy, preflight
* `ai` — intent outputs and planner routing
* `terminal` — user commands and receipts
* `app` — other clients

### Metadata

* Stored as **JSON string** in `events.metadata`
* Query via SQLite: `json_extract(metadata,'$.key')`

### Telemetry

* Telemetry events use:

  * `source=system`
  * `event=aniond_rpc`
  * `metadata.subsystem="telemetry"`
* Clients should **exclude telemetry by default**.

---

## Versioning

* This document defines **v0.2** of the daemon API.
* Breaking changes require a new version (`v0.3`).
* Minor additive fields are allowed if backward-compatible.

---

## Freeze Rule

Once this file is committed:

* Do **not** modify existing ops or fields
* Only add new ops with explicit version bump

This keeps the daemon stable while terminal, UI, and filesystem layers evolve.
