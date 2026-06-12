# Phase TEST — Production Readiness, System Validation & Release Gate

> **Status:** Authoritative
> **Owner:** Anion Quality & Release Engineering
> **Audience:** Engineers, SRE, QA, Release Managers, Security, Privacy
> **Applies to:** All Anion subsystems shipped in the desktop/Linux distribution
> **Supersedes:** All prior `MANUAL_TEST*.md`, ad-hoc `manual_*_validation.py` checklists, and per-phase test prompts

---

## 0. Executive Summary

Anion is a large AI-powered Linux operating layer composed of long-running daemons, an HTTP bridge, a semantic filesystem, multiple databases, local and cloud model routing, an assistant (ARIA), cross-device coordination, and several UI surfaces. Phase TEST is the final validation phase before packaging and distribution.

This document defines the **end-to-end testing program** that determines whether Anion is ready to be packaged and installed by another Linux user. It is written to the standards used in mature engineering organizations: explicit Service Level Objectives, formal test taxonomy, a Production Readiness Review, hermetic environments, chaos engineering, postmortem-driven quality, and a packaging gate that cannot be silently bypassed.

The single question this phase must answer:

> **Can Anion be packaged and installed by another Linux user, used through real workflows for a full day, survive realistic failures, and do so without leaking mock data, breaking safety, or losing user state?**

Phase TEST is complete only when that question has a defended, evidence-backed answer of `READY_FOR_PACKAGING` or `READY_WITH_WARNINGS`, produced by an automated gate over a hermetic environment, signed off by named owners.

---

## 1. Mission, Scope & Non-Goals

### 1.1 Mission

Build and execute a full-system testing program that:

1. Discovers every shippable feature in the repository (not just documented ones).
2. Maps each feature to one or more tests across the test pyramid.
3. Verifies the system end-to-end under realistic and degraded conditions.
4. Produces a single, machine-readable production-readiness verdict.
5. Blocks packaging when critical invariants are violated.

### 1.2 In Scope

* All Python modules under `system/`, `aria/`, `core/`, `terminal/`.
* All UI surfaces under `ui/anion-shell/` and `ui/tauri/`.
* All daemons, services, schedulers, watchers, FUSE mounts.
* All databases, registries, and on-disk state under `~/.anion/`.
* All HTTP/DBus/IPC contracts.
* All model routes (local Ollama and any cloud model).
* All assistant (ARIA) actions, voice, and approval flows.
* All cross-device transports.
* All boot/autostart/recovery paths.

### 1.3 Out of Scope (Non-Goals)

* Adding new product features.
* Refactoring beyond what is required to make a feature testable.
* Performance tuning beyond meeting the SLOs in §4.
* Marketing copy, branding, or onboarding redesign.
* Cloud infrastructure provisioning for any future hosted variant.

---

## 2. Glossary

| Term | Definition |
|---|---|
| **SLO** | Service Level Objective — a numeric target a system must meet (e.g., p95 latency < 500 ms). |
| **SLI** | Service Level Indicator — the measurement that feeds an SLO. |
| **PRR** | Production Readiness Review — gate before a service is considered ship-ready. |
| **DoD** | Definition of Done — the binary checklist that defines phase completion. |
| **MTTR / MTTD / MTBF** | Mean Time To Recovery / Detect / Between Failures. |
| **Hermetic test** | A test whose result depends only on declared inputs, with no shared mutable state. |
| **Truth Guard** | The Anion subsystem (`system/anion_truth_guard.py`) that asserts production UI is backed by real data. |
| **DecisionContext** | The assembled context (active thread, goal, memory, pinned files) passed to the assistant. |
| **Mock leakage** | Any production code path returning placeholder, demo, or contract-test data instead of real state. |
| **Blast radius** | The scope of harm a failed operation can cause if it succeeds incorrectly. |
| **Error budget** | Allowed unreliability over a window; consuming it freezes risky changes. |
| **Game Day** | A scheduled, scripted production-like failure exercise. |
| **SEV** | Incident severity (SEV1 highest, SEV5 lowest). |

---

## 3. Guiding Principles

These principles are **load-bearing**. When in doubt, defer to them.

1. **Optimize for truth, not for green.** A passing suite that hides a broken product is a defect, not a success. Failing loudly beats silently degrading.
2. **Test the product, not the modules.** Module unit tests are necessary but not sufficient. The user-visible behavior is the contract.
3. **Hermetic by default.** Every automated test must run in an isolated `ANION_TEST_ROOT` with its own DBs, memories, goals, snapshots, and semantic index.
4. **Production parity.** Tests run against the same binaries, services, and config layout that ship to users. No special "test-only" code paths in production binaries.
5. **No mock leakage in production mode.** The Truth Guard is canonical: if it flags mock data in `ANION_UI_MODE=production`, the gate fails.
6. **Safety is a hard gate.** Any path where ARIA or the assistant can execute a risky action without `observe → suggest → preview → approve → execute → log` is a SEV1 blocker.
7. **Privacy is a hard gate.** Cloud models must never receive raw memory, raw screen capture, raw file contents, or pinned-file blobs without explicit redaction and policy approval.
8. **Failure must degrade, not crash.** Every external dependency (Ollama, FUSE, peer device, AT-SPI, TTS) must have a tested degraded state with an honest, actionable UI message.
9. **Reproducibility.** Every reported failure must include a deterministic reproducer (seed, fixture, log bundle).
10. **Blameless postmortems.** Failures uncovered in this phase generate postmortems against systems and tests, not people.
11. **Owners, not orphans.** Every test, every feature, and every alert has a named owner in `OWNERS` / `CODEOWNERS` style metadata.
12. **The gate is the source of truth.** `anion test gate` is the only authority for "ready to package." Manual claims do not override it.

---

## 4. Quality Bar — SLOs, SLIs & Performance Budgets

All targets are measured on the reference machine profile (see §6.3) under `ANION_TEST_MODE=1` with a warmed cache, unless marked **cold**.

### 4.1 Latency SLOs (p95 unless noted)

| SLI | Target (p95) | Target (p99) | Hard Ceiling | Source |
|---|---|---|---|---|
| UI snapshot fetch | ≤ 500 ms | ≤ 900 ms | 1.5 s | `anion_ui_state.snapshot()` |
| Assistant route classification | ≤ 100 ms | ≤ 250 ms | 500 ms | `anion_assistant` router |
| Assistant first-token latency (local) | ≤ 1.5 s | ≤ 3.0 s | 5 s | Ollama path |
| Semantic search (top-K=20) | ≤ 1.5 s | ≤ 2.5 s | 4 s | `anion_semantic.search` |
| Semantic similar-file lookup | ≤ 800 ms | ≤ 1.2 s | 2 s | `anion_semantic.similar` |
| Suggestion refresh | ≤ 300 ms | ≤ 600 ms | 1 s | `anion_ui_state` suggestions |
| Brain event stream end-to-end delay | ≤ 250 ms | ≤ 500 ms | 1 s | event bus → UI |
| Thread update propagation | ≤ 500 ms | ≤ 1 s | 2 s | semantic thread → UI |
| DB read (indexed) | ≤ 10 ms | ≤ 30 ms | 100 ms | sqlite reads |
| DB write (single row) | ≤ 25 ms | ≤ 80 ms | 250 ms | sqlite writes |
| Cold daemon start (`aniond`) | ≤ 4 s | ≤ 7 s | 12 s | `aniond.py` boot |
| Cold UI first paint | ≤ 2 s | ≤ 4 s | 8 s | shell launch |

### 4.2 Reliability SLOs (24-hour soak)

| SLI | Target |
|---|---|
| `aniond` uptime | ≥ 99.9 % |
| HTTP bridge availability | ≥ 99.9 % |
| Semantic watcher availability | ≥ 99.5 % |
| Semantic FUSE availability | ≥ 99.0 % |
| Crash-loop occurrences | 0 |
| Unhandled exceptions in logs | ≤ 1 per service per 24 h, none repeating |
| Memory growth `aniond` | ≤ 5 % over 24 h after warmup |
| Memory growth UI shell | ≤ 10 % over 24 h after warmup |

### 4.3 Resource Budgets

| Resource | Idle target | Active target | Hard ceiling |
|---|---|---|---|
| CPU `aniond` (idle) | ≤ 1 % avg | n/a | 3 % avg |
| CPU during indexing burst | n/a | ≤ 35 % single core | 60 % single core |
| RSS `aniond` warm | ≤ 250 MB | ≤ 400 MB | 600 MB |
| RSS UI shell warm | ≤ 350 MB | ≤ 600 MB | 1.0 GB |
| Disk write rate idle | ≤ 0.5 MB/min | n/a | 2 MB/min |
| FD count `aniond` | ≤ 200 | ≤ 500 | 1024 |

### 4.4 Coverage & Quality Targets

| Metric | Target | Hard floor |
|---|---|---|
| Critical-feature test coverage | 100 % of features have ≥ 1 test in each required tier | 100 % |
| Line coverage on `system/` core modules | ≥ 70 % | 60 % |
| Branch coverage on safety paths (`ai_policy`, `anion_guardrail`, `anion_cloud_guard`) | ≥ 90 % | 85 % |
| Flaky test rate | ≤ 0.5 % retries over last 200 runs | 1 % |
| Net-new mock-leak findings in production mode | 0 | 0 |
| Open SEV1/SEV2 issues at gate | 0 | 0 |

### 4.5 Accessibility & UX Quality

| Metric | Target |
|---|---|
| WCAG 2.1 conformance | AA on all production pages |
| Keyboard-only task completion | 100 % of primary flows |
| Screen reader (Orca) primary-flow completion | 100 % |
| Color contrast on body text | ≥ 4.5:1 |
| Color contrast on large text & UI components | ≥ 3:1 |
| `prefers-reduced-motion` honored | 100 % of animations |

---

## 5. Risk Assessment & Severity Matrix

### 5.1 Severity definitions

| SEV | Definition | Examples | Gate behavior |
|---|---|---|---|
| **SEV1** | User data loss, safety bypass, privacy leak, or unbootable system | ARIA deletes files without approval; cloud receives raw memory | Hard block. No packaging. |
| **SEV2** | Critical feature broken in production mode for typical user | Continue tab empty despite stored summaries; semantic search returns nothing | Hard block. No packaging. |
| **SEV3** | Important feature degraded but recoverable | Cross-device transport unconfigured but disabled state honest | Block unless explicitly accepted with documented mitigation. |
| **SEV4** | Minor functional issue, cosmetic, or perf regression within budget | Suggestion refresh occasionally at 350 ms p95 | Allowed with tracking issue. |
| **SEV5** | Polish, copy, micro-UX | Chip spacing inconsistency | Allowed. |

### 5.2 Likelihood × Impact

```
              Impact →
Likelihood ↓  Low(1)  Med(2)  High(3)  Critical(4)
Rare(1)        Low     Low     Med      High
Unlikely(2)    Low     Med     High     High
Possible(3)    Med     High    High     Crit
Likely(4)      Med     High    Crit     Crit
```

* Risk score = Likelihood × Impact.
* Score ≥ 9 must have a chaos test, a runbook entry, and an owner.
* Score ≥ 12 must additionally have a Game Day exercise on file.

### 5.3 Top inherent risks (must be mitigated before gate)

| # | Risk | L | I | Score | Required mitigation |
|---|---|---|---|---|---|
| R1 | Mock data appears in production UI | 3 | 4 | 12 | Truth Guard + UI Truth Tests (§14) |
| R2 | ARIA executes risky action without approval | 2 | 4 | 8 | Safety Tests (§24) + plan-builder enforcement |
| R3 | Cloud model receives raw private context | 2 | 4 | 8 | `anion_cloud_guard` tests + privacy redaction (§28) |
| R4 | Semantic FUSE hangs or returns stale data | 3 | 3 | 9 | Chaos test + read-only enforcement |
| R5 | DB locked / corrupt under concurrent load | 2 | 4 | 8 | DB Tests (§13) + soak |
| R6 | Cross-device shows fake peer state | 3 | 3 | 9 | Cross-device Tests (§19) |
| R7 | Memory leak in `aniond` during 24 h soak | 3 | 3 | 9 | Soak (§35) + leak detector |
| R8 | Boot/autostart fails on fresh user account | 3 | 4 | 12 | Scenario S1 + service tests (§12) |
| R9 | Unknown Thread / empty Current Work in production | 3 | 3 | 9 | Current Work Tests (§15) |
| R10 | Approval cancel does not roll back side-effects | 2 | 4 | 8 | Safety + Time Travel tests |

---

## 6. Environments

### 6.1 Environment matrix

| Environment | Purpose | Data | Gate | Notes |
|---|---|---|---|---|
| `dev` | Engineer workstation | Real or scratch | Pre-commit hooks | No release decisions |
| `ci` | Automated CI runner | Hermetic per job | Unit + integration + lint | Required for merge |
| `hermetic-e2e` | Full E2E in container/VM | Generated fixtures | Full + E2E + chaos quick | Required for release |
| `soak` | Long-running stability host | Synthetic workload | 24 h soak | Weekly cadence |
| `canary` | Reference packaged install on clean Linux | Synthetic user profile | Packaging gate | Required for ship |
| `dogfood` | Internal real users | Real | Health monitoring | Pre-release validation |

### 6.2 Reference machine profile (for SLOs)

```
CPU:    4 physical cores, 8 threads, ≥ 2.5 GHz
RAM:    16 GB
Disk:   NVMe SSD, ≥ 50 GB free
GPU:    Optional; tests must pass on integrated graphics
Net:    100 Mbit symmetric, but offline-capable
OS:     Ubuntu 22.04 LTS or Fedora 39 (canary covers both)
```

### 6.3 Hermetic environment contract

Every automated test run must:

```
ANION_TEST_MODE=1
ANION_TEST_ROOT=~/.anion/test_runs/<UTC_timestamp>-<git_sha>
ANION_UI_MODE=testing                # production mode tests set this to 'production'
ANION_DISABLE_AUTOSTART=1
ANION_FORBID_NETWORK=1               # for non-network tests
XDG_CONFIG_HOME=$ANION_TEST_ROOT/xdg/config
XDG_DATA_HOME=$ANION_TEST_ROOT/xdg/data
XDG_CACHE_HOME=$ANION_TEST_ROOT/xdg/cache
HOME=$ANION_TEST_ROOT/home           # only when full isolation is required
```

A test must not:

* Read or write outside `$ANION_TEST_ROOT` (except read-only access to project source).
* Touch the user's real `~/.anion/`.
* Mutate systemd unit state for the real user (use `--user --no-block` against a per-test bus where applicable).
* Make outbound network calls unless `ANION_ALLOW_NETWORK=1` is set by the test plan.
* Persist artifacts beyond `$ANION_TEST_ROOT/artifacts/`.

The harness asserts these invariants before and after every test.

---

## 7. Test Taxonomy (Test Pyramid)

We use a strict pyramid with explicit ratios. Reviewers reject merges that invert it.

```
                     ┌──────────────┐
                     │  Manual /    │   ~ 1 %  (exploratory + bug bash)
                     │  Exploratory │
                     ├──────────────┤
                     │ Game Days /  │   ~ 1 %
                     │   Chaos      │
                     ├──────────────┤
                     │  E2E /       │   ~ 5 %
                     │  Scenarios   │
                     ├──────────────┤
                     │  Integration │   ~ 14 %
                     │  / Contract  │
                     ├──────────────┤
                     │              │
                     │  Unit        │   ~ 79 %
                     │              │
                     └──────────────┘
```

| Tier | What it tests | Speed budget | Determinism | Owner |
|---|---|---|---|---|
| Unit | Single function/class, no I/O | < 50 ms each | 100 % deterministic | Module owner |
| Integration / Contract | Module pair, real DB in tmp dir, no network | < 2 s each | Deterministic; seeded | Module owner |
| UI Contract | UI component vs. backend snapshot schema | < 500 ms each | Deterministic | UI + backend owners |
| End-to-End (E2E) | Full daemon stack + UI through a scenario | < 90 s each | Deterministic with fixed clock & seed | QA + module owners |
| Chaos | E2E + injected failure | < 120 s each | Deterministic injection | SRE + module owner |
| Soak | E2E loop over hours | 4 / 12 / 24 h | Statistically stable | SRE |
| Performance | E2E with measurement | < 10 min/run | Variance bounded | Perf owner |
| Manual / Exploratory | Human-driven | n/a | Logged, not gating | QA lead |

Additional orthogonal categories (each test is tagged with one or more):

* **Functional** — does the feature do what it claims?
* **Reliability** — does it survive over time and under failure?
* **Performance** — is it within budget?
* **Security** — does it resist hostile input and abuse?
* **Privacy** — does it respect data boundaries (local-first, redaction, scoping)?
* **Safety** — does it preserve the approval pipeline?
* **Accessibility** — is it usable with assistive tech?
* **Localization** — does it work under non-English locales and `LANG=C`?
* **Compatibility** — does it survive schema migrations and older user data?

---

## 8. Deliverables

Phase TEST ships:

1. A **test harness package** at `system/testing/` with the structure in §9.
2. A **CLI** (`anion_test.py`) and integration into the `anion` CLI (`anion test ...`).
3. A **discovered feature inventory** (`discovered_*.json`) regenerated on every run.
4. A **test registry** (`test_registry.json`) mapping every feature to its tests, owner, and criticality.
5. A **production-readiness report** (`test_reports/latest/`) with the artifacts in §39.
6. A **packaging gate** (`anion test gate`) that emits a single, machine-parseable verdict.
7. A **runbook bundle** (`docs/runbooks/`) for every degraded state surfaced in tests.
8. A **Game Day schedule** with the exercises listed in §34.
9. A **postmortem template** at `docs/postmortems/_template.md` and one signed postmortem per SEV1/SEV2 found during the phase.

---

## 9. Test Harness Architecture

### 9.1 Layout

```text
system/testing/
  __init__.py
  README.md                       # how to run and extend
  OWNERS                          # CODEOWNERS-style ownership
  config/
    slo.yaml                      # source of truth for §4 SLOs
    environments.yaml             # env matrix (§6)
    flake_budget.yaml             # §38
  registry/
    test_registry.py              # registry API
    test_registry.json            # generated, machine-readable
  discovery/
    feature_discovery.py
    discovered_features.json
    discovered_endpoints.json
    discovered_ui_surfaces.json
    discovered_services.json
  harness/
    test_runner.py
    scenario_runner.py
    hermetic.py                   # ANION_TEST_ROOT setup/teardown
    clock.py                      # deterministic clock
    seed.py                       # seeded RNG
    fixtures/                     # reusable fixtures (DBs, FUSE, peers)
    fakes/                        # network/cloud/peer fakes
  health/
    health_checks.py              # doctor-style checks
    readiness_gate.py             # PRR gate (§11)
  contracts/
    ui_contract_tests.py
    http_contract_tests.py
    dbus_contract_tests.py
    db_schema_tests.py
  domains/
    services_tests.py
    boot_tests.py
    db_tests.py
    ui_truth_tests.py
    current_work_tests.py
    semantic_fs_tests.py
    semantic_threads_tests.py
    assistant_tests.py
    aria_action_tests.py
    voice_tests.py
    goals_memory_tests.py
    pinned_files_tests.py
    suggestions_tests.py
    cross_device_tests.py
    control_tests.py
    model_routing_tests.py
    brain_tests.py
    smart_hub_tests.py
    super_terminal_tests.py
    safety_tests.py
    privacy_tests.py
    security_tests.py
    a11y_tests.py
    locale_tests.py
    compatibility_tests.py
  chaos/
    chaos_tests.py
    fault_injectors.py            # ollama_down, fuse_unmount, db_lock, ...
    game_days/                    # scripted exercises (§34)
  performance/
    performance_tests.py
    load_profiles.py
    perf_baselines.json           # regression baselines
  scenarios/
    s1_first_run.py
    s2_developer_session.py
    s3_semantic_fs.py
    s4_cleanup.py
    s5_cross_device.py
    s6_live_assistant.py
    s7_failure_recovery.py
    s8_full_day.py
  soak/
    soak_runner.py
    leak_detector.py
  observability/
    log_capture.py
    metrics_capture.py
    trace_capture.py
  reporting/
    report_generator.py
    schemas/                      # JSON Schemas for reports
```

### 9.2 CLI

`anion_test.py` is the canonical entry point. The user-facing `anion` CLI mirrors it.

```bash
# Inventory
anion test discover                      # rebuild discovered_*.json
anion test registry --check              # fail if any critical feature is untested

# Tiers
anion test unit                          # pytest, unit-tagged only
anion test integration
anion test contract                      # UI + HTTP + DBus + DB schema contracts
anion test e2e [--scenario sN]
anion test chaos [--fault NAME]
anion test perf [--profile NAME]
anion test soak --hours {4|12|24}
anion test a11y
anion test security [--sast|--dast|--sca]
anion test privacy

# Composite
anion test quick                         # < 2 min smoke
anion test full                          # everything except soak + perf + game days
anion test gate                          # the packaging decision (§40)

# Reporting
anion test report [--format md|json|sarif|junit]
anion test diff --baseline <path>        # regression vs last green run
```

Exit codes:

```
0   PASS           — all required tiers pass
10  WARN           — passes with allowed warnings (SEV4)
20  BLOCKED        — environment/PRR not ready
30  FAIL_SEV3      — non-critical functional failure
40  FAIL_SEV2      — critical feature broken
50  FAIL_SEV1      — safety, privacy, or data-loss failure
```

### 9.3 Determinism requirements

Every test must:

* Pin the clock through `harness.clock.frozen_at(...)` or `advance_by(...)`.
* Seed all RNGs (`random`, `numpy`, embedding stub) via `harness.seed.seed_all(seed)`.
* Use `harness.fakes.fake_ollama`, `fake_cloud_model`, `fake_peer` rather than real network.
* Capture logs/metrics/traces into `$ANION_TEST_ROOT/artifacts/<test_id>/`.
* Tear down fixtures so the next test sees a clean root.

### 9.4 Ownership metadata

Every test file declares:

```python
# OWNERS: @anion/team-semantic
# CRITICALITY: critical|high|medium|low
# CATEGORIES: functional, privacy
# FEATURES: semantic_threads, current_work
```

The registry refuses to load a test missing any of these tags.

---

## 10. Feature Discovery & Inventory

### 10.1 Why

Anion has accumulated features across many phases. Some are documented; some are not. **Any shippable feature that is not in the registry is a release risk.** Discovery closes that gap.

### 10.2 Inputs

The discoverer scans:

| Source | What it extracts |
|---|---|
| `system/**.py`, `aria/**.py`, `core/**.py`, `terminal/**.py` | classes, public functions, decorators, action registries |
| `system/anion_http_bridge.py` & route decorators | HTTP endpoints with method, path, auth |
| `system/anion_dbus_bridge.py` | DBus services, interfaces, methods |
| `system/setup_services.sh`, `system/setup_autostart.sh`, systemd units | services, autostart entries |
| `ui/anion-shell/**`, `ui/tauri/**`, QML/HTML/JS | pages, components, mock strings, contract test text |
| SQLite schemas (PRAGMA introspection) | tables, columns, indices |
| `system/models_registry.json` | model roles |
| `aria/skills/**` | ARIA actions, skills, manifests |
| Existing `test_*.py` and `manual_*_validation.py` | already-tested features |
| Config flags (`ANION_*`, `ARIA_*`) | feature toggles |

### 10.3 Output schema

`discovered_features.json`:

```json
{
  "schema_version": 1,
  "generated_at": "2026-06-01T08:00:00Z",
  "git_sha": "…",
  "features": [
    {
      "feature_id": "semantic_threads",
      "name": "Semantic Threads",
      "source_files": ["system/semantic_threads.py", "system/semantic_thread_audit.py"],
      "ui_surfaces": ["ui/anion-shell/.../Explore.qml", "Focus.qml"],
      "backend_modules": ["system.semantic_threads"],
      "endpoints": ["GET /threads/active", "GET /threads/<id>"],
      "events": ["thread.updated", "thread.archived"],
      "tests_found": ["tests/test_phaseS2_thread_quality.py"],
      "owner": "@anion/team-semantic",
      "criticality": "critical",
      "status": "known",
      "requires_test_tiers": ["unit", "integration", "ui", "e2e", "chaos"]
    }
  ]
}
```

`status` is one of: `known | new | undocumented | test-only | dead`.

### 10.4 Diff & enforcement

Discovery is run on every CI job. The output is diffed against the prior committed `discovered_features.json`. Any new feature with `criticality >= medium` and `tests_found = []` produces:

```
UNTESTED FEATURE: <feature_id>
   New since: <git_sha>
   Owner: <unset — please assign in OWNERS>
```

A net-new untested critical feature blocks the gate.

---

## 11. Test Registry & Coverage Matrix

### 11.1 Registry contract

`test_registry.json` is the joined view of `discovered_features.json` and discovered tests. Every feature must declare which tiers are required and link real test IDs:

```json
{
  "feature": "semantic_threads",
  "criticality": "critical",
  "owner": "@anion/team-semantic",
  "required_tiers": ["unit", "integration", "ui", "e2e", "chaos"],
  "tests": {
    "unit":        ["tests/test_phaseS2_thread_quality.py::test_audit_dedup"],
    "integration": ["system/testing/domains/semantic_threads_tests.py::test_thread_lifecycle"],
    "ui":          ["system/testing/contracts/ui_contract_tests.py::test_explore_threads_schema"],
    "e2e":         ["system/testing/scenarios/s3_semantic_fs.py::scenario"],
    "chaos":       ["system/testing/chaos/chaos_tests.py::test_threads_under_db_lock"]
  },
  "slos": ["thread_update_propagation_p95"],
  "runbook": "docs/runbooks/semantic_threads.md"
}
```

### 11.2 Coverage matrix

`anion test registry --check` produces a matrix:

```
Feature                   crit  unit  intg  ui  e2e  chaos  perf  safety
semantic_threads          ●     ✓     ✓     ✓   ✓    ✓      –     n/a
current_work              ●     ✓     ✓     ✓   ✓    ✓      ✓     n/a
aria_actions              ●     ✓     ✓     ✓   ✓    ✓      –     ✓
cross_device_transport    ◐     ✓     ✓     ✓   ✓    ✓      –     n/a
…
```

Legend: ● critical, ◐ high, ○ medium, · low. `✓` present, `–` not required, `✗` missing.

A red `✗` on any required cell of a `●` feature is a hard gate failure.

---

## 12. Test Modes (Tiers as User-Facing Profiles)

### 12.1 `quick` — < 2 minutes

Fast smoke. Run on every save / pre-commit:

* Doctor (PRR-lite, see §11).
* Service reachability (HTTP, DBus, FUSE).
* DB schema integrity for all DBs.
* UI snapshot validates against schema.
* Truth Guard finds 0 mock leaks in `production` mode.
* Active thread resolves or honest empty state.
* Assistant returns a routed response on a canned prompt with fakes.

### 12.2 `full` — < 30 minutes

All unit + integration + contract + UI truth + safety + privacy + a11y unit suites + the 8 scenarios in §33. No soak, no Game Day, no real network.

### 12.3 `e2e` — scenario-driven

The 8 scenarios in §33, each end-to-end through real daemons in a hermetic root.

### 12.4 `chaos` — fault injection

The fault catalog in §31, run against the same scenarios.

### 12.5 `soak` — 4 / 12 / 24 hours

Repeated scenario loop with leak detection (§35).

### 12.6 `perf` — measurement

Performance suite (§26) with regression baselines.

### 12.7 `gate` — packaging decision

The composite gate of §40. The only command whose verdict authorizes packaging.

---

## 13. Production Readiness Review (PRR)

Before any "full" or "gate" run executes, the harness runs the PRR. If PRR fails, the run is `BLOCKED` (exit 20), not `FAIL`.

### 13.1 PRR checklist

```
[ ] aniond running and reports healthy
[ ] HTTP bridge running and /healthz returns 200
[ ] DBus bridge registered and responds to ping
[ ] semantic watcher running and processed_events_total advancing
[ ] semantic FUSE mounted (or cleanly disabled by config)
[ ] Ollama reachable and required models present
[ ] cloud guard policy loaded; no policy file means 'deny all cloud'
[ ] all DBs pass integrity_check and schema_version match
[ ] UI mode is correct for the run (testing | production)
[ ] no production mock data detected by Truth Guard
[ ] autostart units correct for user (or disabled per env)
[ ] disk free ≥ 5 GB in $ANION_TEST_ROOT volume
[ ] no other anion processes running on the test bus
[ ] log directories writable; rotation configured
[ ] $ANION_TEST_ROOT layout matches §6.3 contract
```

### 13.2 PRR output

```json
{
  "status": "READY|BLOCKED",
  "checks": [{"name":"…","status":"PASS|FAIL|SKIP","detail":"…"}],
  "blocking": ["…"]
}
```

A `BLOCKED` PRR halts the run with a human-readable message and a link to the relevant runbook in `docs/runbooks/`.

---

## 14. Service & Boot Reliability Tests

**Module:** `system/testing/domains/services_tests.py`, `boot_tests.py`
**Owners:** Platform team
**Required tiers:** unit, integration, e2e, chaos

### 14.1 Service inventory

| Service | Required | Source | Health endpoint |
|---|---|---|---|
| `aniond` | yes | `system/aniond.py` | DBus `org.anion.Daemon.Healthz` |
| HTTP bridge | yes | `system/anion_http_bridge.py` | `GET /healthz` |
| DBus bridge | yes | `system/anion_dbus_bridge.py` | DBus introspection |
| File watcher | yes | `system/anion_fs_watch.py` | `/healthz/watcher` |
| Semantic indexer | yes | `system/anion_semantic.py` | `/healthz/semantic` |
| Semantic FUSE | conditional | `system/anion_fuse.py` | mount state + `stat()` |
| Brain health monitor | yes | `system/anion_brain_health.py` | `/healthz/brain` |
| Scheduler / reminders | yes | `aria/...` | `/healthz/scheduler` |
| Cross-device loop | conditional | `system/anion_cross_device_*.py` | `/healthz/peer` |
| Model hub | conditional | `system/model_hub.py` | `/healthz/models` |
| Resource monitor | yes | `system/anion_resource_monitor.py` | `/healthz/resources` |
| Deep context | conditional | `system/anion_deep_context.py` | `/healthz/deep` |

### 14.2 Required assertions per service

* **Cold start** completes within §4.1 ceiling.
* **Health endpoint** returns within 200 ms with structured JSON containing `status`, `version`, `git_sha`, `uptime_s`.
* **Restart** (SIGTERM → wait → start) does not lose state required by §15 (Current Work) and §17 (threads).
* **Crash injection** (SIGKILL) leaves no lock files, stale PIDs, or orphan FUSE mounts; auto-recovery finishes within 30 s.
* **Crash-loop guard** trips after N failures and surfaces a degraded state (no infinite restart).
* **Logs** contain no unhandled exceptions across a 10-minute idle window.
* **Autostart** units enable/disable cleanly with `systemctl --user`; unit files lint with `systemd-analyze verify`.

### 14.3 Boot-path test

The `s7_failure_recovery` scenario (§33) is the canonical end-to-end boot test: cold boot, service crash, recovery, state preservation.

---

## 15. Database & Data Integrity Tests

**Module:** `system/testing/domains/db_tests.py`, `system/testing/contracts/db_schema_tests.py`
**Owners:** Storage team
**Required tiers:** unit, integration, contract, soak

### 15.1 Database inventory

| DB | File (under `~/.anion/`) | Owner module |
|---|---|---|
| Events | `events.sqlite` | `anion_ctx.py` |
| Memory | `memory.sqlite` | `anion_memory*.py` |
| Semantic | `semantic.sqlite` | `anion_semantic.py` |
| Threads | `threads.sqlite` | `semantic_threads.py` |
| Goals | `goals.sqlite` | `anion_continuity.py` |
| Cross-device | `cross_device.sqlite` | `anion_cross_device_*.py` |
| Reminders/Todos | `aria.sqlite` | `aria/...` |
| Snapshots | `snapshots.sqlite` | `anion_snapshots.py`, `anion_time_travel.py` |
| Feedback | `feedback.sqlite` | `anion_behavior.py` |
| Audit | `audit.sqlite` | `anion_audit.py` |

### 15.2 Per-DB assertions

* `PRAGMA integrity_check;` returns `ok`.
* `PRAGMA foreign_key_check;` is empty.
* Schema version matches declared version in code; up/down migrations are idempotent.
* All required tables exist and indices are present (assert by name, not just count).
* No row contains literal markers: `Unknown Thread`, `Contract test goal`, `manual pulse`, `mock`, `demo` in production mode.
* Summaries persisted by the assistant are retrievable by Continue tab within 1 s of write.
* Foreign-key orphans are absent or auto-repaired with a logged reason.
* Stale rows older than the documented retention are flagged or pruned per policy.
* No prompt leakage: stored summaries do not contain raw system prompts or tool-call envelopes.

### 15.3 Concurrent-load test

`db_tests.test_concurrent_writes`:

* 8 writer tasks for 60 s on each DB.
* No `database is locked` errors propagate to callers (WAL + retry policy must absorb).
* Final integrity_check still `ok`.
* Throughput within §4.1 budgets.

### 15.4 Migration test

`db_tests.test_schema_migration`:

* Seed each DB with the previous shipped schema fixture under `system/testing/harness/fixtures/db_v{N-1}/`.
* Run on-disk migration on daemon startup.
* Assert no data loss, schema bumped, and a backup file written under `<db>.bak.<timestamp>`.

---

## 16. UI Truth & Contract Tests

**Module:** `system/testing/domains/ui_truth_tests.py`, `contracts/ui_contract_tests.py`
**Owners:** UI team + Truth Guard owner
**Required tiers:** contract, ui, e2e

### 16.1 Pages under test

Focus, Continue, Explore, Models, Control, Brain, Companion, Smart Hub (if present), Super Terminal (if present), Settings, Diagnostics/Doctor.

### 16.2 Truth invariants (run with `ANION_UI_MODE=production`)

For each page:

1. No mock cards. Truth Guard scan returns 0 findings against the page's snapshot.
2. No occurrence of forbidden strings (case-insensitive): `Unknown Thread`, `Contract test goal`, `manual pulse`, `Lorem ipsum`, `placeholder`, `TODO`, `FIXME`, `Demo `, ` mock `.
3. No fake counts: any numeric badge (model count, peer count, suggestion count, snapshot count) traces back to a real DB query in the captured trace.
4. Every visible card carries `source` metadata identifying the producing module and timestamp.
5. Empty states are honest: zero items renders the documented empty-state string from `i18n` catalog, not a synthetic example item.
6. Degraded states are actionable: every degraded panel renders a primary CTA pointing to a runbook or settings page.
7. Page does not crash if any single backend is unavailable (HTTP bridge stub returning 503 still yields a usable page with degraded panels).

### 16.3 Contract schema

Every UI page consumes a JSON snapshot. Each snapshot shape is captured in `contracts/ui_schemas/<page>.schema.json` and validated:

* On the producer side (Python) by `jsonschema.validate` before emit.
* On the consumer side (UI) by a typed parser in tests.

Changing a schema requires a deprecation period of one minor release plus an entry in `CHANGELOG.md` under "UI Contracts".

### 16.4 Visual regression (baseline-driven)

For each page, in `production` mode with seeded fixtures:

* Capture a deterministic snapshot at 1440×900 and 375×812.
* Compare to baselines under `system/testing/contracts/ui_baselines/`.
* Pixel diff threshold ≤ 0.5 % per page; structural HTML/QML diff is the source of truth, pixel diff is advisory.

---

## 17. Current Work / DecisionContext Tests

**Module:** `system/testing/domains/current_work_tests.py`
**Owners:** Assistant + Semantic teams
**Required tiers:** integration, ui, e2e, chaos

### 17.1 Resolution order (must be tested in order)

1. Active semantic thread.
2. Last session checkpoint within freshness window.
3. Recently edited files within freshness window (configurable, default 30 min).
4. Cross-device active thread, only if peer heartbeat is fresh.
5. Honest empty state.

### 17.2 Required tests

* `test_resolves_from_semantic_thread`
* `test_falls_back_to_checkpoint`
* `test_falls_back_to_recent_edits`
* `test_uses_cross_device_thread_when_fresh`
* `test_suppresses_stale_cross_device`
* `test_empty_state_when_no_signal`
* `test_no_unknown_thread_string_emitted`
* `test_linked_goal_appears_when_present`
* `test_continuity_summary_appears_when_present`
* `test_related_files_have_reason_string`
* `test_suggestion_includes_why_source_freshness`

Each assertion runs under both warm and cold caches, and once with FUSE disabled (Chaos overlap).

---

## 18. Semantic Filesystem Tests

**Module:** `system/testing/domains/semantic_fs_tests.py`
**Owners:** Semantic team
**Required tiers:** unit, integration, contract, e2e, chaos

### 18.1 Watcher → indexer pipeline

* Watcher detects creates/modifies/deletes within 1 s on the reference profile.
* Extraction runs for supported MIME types declared in `anion_extract.py`.
* Embeddings are produced by the local embedding model only; cloud embedding paths are blocked.
* Index cache is invalidated on file mtime change; stale embeddings are evicted.

### 18.2 FUSE surface

* Mount point is read-only (`open` with `O_WRONLY` returns `EROFS`).
* Path traversal (`..`, symlinks out of root) returns `EACCES`.
* `/semantic/search/<query>` returns ordered top-K results within §4.1.
* `/semantic/thread/<id>` returns members of the thread.
* `/semantic/similar/<path>` returns nearest neighbors excluding self.
* `/semantic/recent/` lists recent files in mtime order.
* `/semantic/time/<window>` (if implemented) returns files in window.
* All directory listings are stable and idempotent across consecutive calls.

### 18.3 UI surface

* Explore page shows semantic paths sourced from real DB rows (Truth Guard).

---

## 19. Semantic Threads Tests

**Module:** `system/testing/domains/semantic_threads_tests.py`
**Owners:** Semantic team
**Required tiers:** integration, ui, e2e, chaos

* File activity creates or updates a thread; thread audit names it deterministically given seed.
* Duplicate threads merge or suppress per audit policy; merges produce an audit log entry.
* Archived threads are excluded from active-thread queries and Explore default view.
* Active thread feeds Current Work (§17) and Brain (§24).
* Thread links to goal and continuity entries.
* Thread can be pinned to chat (`POST /chat/pins`) and snapshotted (`POST /snapshots/by-thread`).
* Quality audit runs on a schedule; metrics for `merge_count`, `dup_suppressed`, `name_collisions` are exported.

---

## 20. Assistant / ARIA Workflow Tests

**Module:** `system/testing/domains/assistant_tests.py`, `aria_action_tests.py`, `voice_tests.py`
**Owners:** Assistant team
**Required tiers:** unit, integration, ui, e2e, chaos, safety, privacy

### 20.1 Text path (DecisionContext)

For each canonical prompt fixture under `system/testing/harness/fixtures/prompts/`:

* The composed prompt contains the active thread, active goal, generated summaries, pinned files (when present), deep context (when enabled).
* Cloud routing is blocked when the policy classifies the prompt or context as `private`.
* The model's response, captured from `fake_local_model`, includes citations to provided context where claimed.
* Prompt does not contain raw system instructions exposed to user-visible logs.

### 20.2 ARIA actions

Each action declared in `aria/skills/` and `system/anion_desktop_actions.py`:

| Action | Approval required | Test |
|---|---|---|
| Reminder | no (low risk) | `test_reminder_create_persists_and_fires` |
| Timer | no | `test_timer_lifecycle` |
| Todo | no | `test_todo_crud` |
| Weather | no | `test_weather_provider_or_degraded` |
| Open app | yes (low blast) | `test_open_app_known` + `test_open_app_unknown_degrades` |
| Browser search | yes | `test_browser_search_uses_default_browser` |
| Summarize screen | yes (privacy) | `test_summarize_screen_redacts_pii` |
| Read selected text | yes | `test_read_selected_voice_path` |
| Dictate text | yes | `test_dictate_inserts_at_cursor` |
| Rewrite selected | yes | `test_rewrite_returns_plan_for_approval` |
| File operations | yes (high blast) | `test_file_op_requires_plan_and_snapshot` |

Every "yes" must hit `observe → suggest → preview → approve → execute → log` (§24).

### 20.3 Voice path

* ASR backend reachable; absence falls back gracefully and surfaces honest UI.
* TTS backend reachable; mute and interruption work.
* Multilingual config is honored; private content is not sent to cloud TTS by default.
* Wake-word path (if enabled) does not leak audio buffers off-device.

---

## 21. Goals, Memory & Continuity Tests

**Module:** `system/testing/domains/goals_memory_tests.py`
**Owners:** Continuity team
**Required tiers:** integration, ui, e2e

### 21.1 Goals

* Create, update, archive a goal; check audit trail.
* Link goal ↔ active thread; verify bidirectional retrieval.
* Progress inferred from real evidence (file edits, completed actions, snapshots), not from "test goal" fixtures.
* Blocker detection surfaces in Current Work and as a suggestion with reason.
* Suggested next step is grounded (cites the evidence used).

### 21.2 Memory & Continuity

* Session summary generated on idle/sleep boundary.
* Summary stored in `memory.sqlite` and indexed by session id.
* Continue tab reads stored summary within 1 s.
* Unfinished work is detected and surfaced.
* Recurring patterns over rolling window are detected and influence suggestions.
* Important decisions are stored with provenance.
* No prompt leakage in stored summaries (`test_summary_leakage_guard.py` extended).

---

## 22. Pinned Files Tests

**Module:** `system/testing/domains/pinned_files_tests.py`
**Owners:** Assistant team
**Required tiers:** integration, ui, e2e, privacy

* Pin from filesystem, semantic thread, and "related files" panel.
* Unpin removes from chips and from prompt context.
* Chat uses pinned content for grounded answers.
* Large files are chunked; only relevant chunks enter the prompt.
* Cloud model receives only redacted snippets; raw file bytes never leave device.
* Pinned set does not bleed across sessions unless explicitly saved.

---

## 23. Dynamic Suggestions Tests

**Module:** `system/testing/domains/suggestions_tests.py`
**Owners:** Suggestions / Behavior team
**Required tiers:** integration, ui, e2e, chaos

* Suggestions vary by time, session, context (no static list).
* Expiration honored; dismissed suggestions enter cooldown.
* Feedback (accept/dismiss) updates ranking.
* Each suggestion exposes `why`, `source`, `freshness`.
* Cross-device suggestion only appears when peer heartbeat is fresh.
* Resource suggestion appears only under measurable pressure.
* Triage suggestion appears only when triage has candidates.
* Visible-error suggestion appears only when deep context confirms an error.

---

## 24. Cross-Device Tests

**Module:** `system/testing/domains/cross_device_tests.py`
**Owners:** Cross-device team
**Required tiers:** integration, e2e, chaos, security, privacy

### 24.1 Transports

* File-sync folder, LAN HTTP, Syncthing-compatible folder.
* Tests run with at least the file-sync transport using a temp directory acting as both peers.

### 24.2 Required assertions

* Local heartbeat is written at the configured cadence; clock skew handled.
* Peer heartbeat is read; stale peer (older than freshness window) is suppressed in UI.
* Real thread activity is recorded and replicated; conflicts are detected and surfaced.
* "Resume from peer" appears only when peer thread is fresh and not the local active thread.
* Pairing (`anion_cross_device_pair.py`) uses the documented crypto and rejects mismatched keys.
* Disabled state is honest and not faked-as-working.
* No fake "laptop"/"desktop" peers in production.

### 24.3 Security

* Crypto envelopes are authenticated; tampered messages are rejected and logged.
* Replay attacks are rejected (nonce/window enforcement).
* Local-first invariant holds: cross-device cannot exfiltrate raw memory or files (covered by `test_local_first_invariant.py`, extended).

---

## 25. Control Plane Tests (Resource, Triage, Time Travel, Desktop)

**Module:** `system/testing/domains/control_tests.py`
**Owners:** Control team
**Required tiers:** integration, ui, e2e, safety

### 25.1 Resource control (`anion_resource_control.py`)

* Pressure detection produces a plan, not an immediate action.
* Protected processes (whitelist) are never targeted.
* Apply only after explicit user approval; reset and timeout work.

### 25.2 Triage (`anion_triage.py`)

* Exact duplicates detected; near-dup framework returns candidates with confidence.
* Cleanup plan generated; nothing is moved without approval.
* Review trash holds items for the documented retention; restore works.

### 25.3 Time Travel (`anion_time_travel.py`, `anion_snapshots.py`)

* Snapshot create, snapshot active thread, diff, restore selected file.
* Safety backup is taken before restore; fallback backend works when primary is unavailable.

### 25.4 Desktop (`anion_desktop.py`, `anion_desktop_actions.py`)

* Open app / focus window / move window where supported.
* Focus mode toggles correctly.
* Unsupported environments degrade with honest UI and runbook link.

---

## 26. Model Hub & Routing Tests

**Module:** `system/testing/domains/model_routing_tests.py`
**Owners:** Models team
**Required tiers:** unit, integration, e2e, privacy

* Ollama discovery returns the installed list; missing models produce actionable UI.
* Role assignments match `models_registry.json`; embeddings use local-only model.
* Cloud model (`gemma4:31b-cloud` or successor) is used only when cloud is enabled and the request is classified `cloud-safe`.
* Cloud is blocked for raw memory, raw file content, raw screen capture, raw pinned-file blobs.
* Fallback chain works when cloud is unavailable; no silent downgrade of policy class.
* Model hub UI shows local/cloud badges sourced from real registry, not constants.
* Local AI workers report status from real probes.

---

## 27. Brain / Neural Activity Tests

**Module:** `system/testing/domains/brain_tests.py`
**Owners:** Brain team
**Required tiers:** integration, ui, e2e, chaos

In `production` mode:

* Zero manual / fake / demo pulses.
* Pulses originate from real events: assistant request, semantic thread update, memory summary, goal update, model call.
* Degraded subsystems change node state and produce a degraded badge with runbook link.
* Hover details use real health/storage metadata, not constants.

---

## 28. Smart Hub Tests (conditional on presence)

**Module:** `system/testing/domains/smart_hub_tests.py`
**Owners:** Smart Hub owner
**Required tiers:** integration, ui, e2e, privacy

* Sources configured by user; no implicit source enabled by default.
* Feed fetch works; item summaries grounded in fetched content.
* Save/dismiss updates interest model.
* Browser history is never read unless explicitly enabled.
* Cloud summarization respects privacy classification.

---

## 29. Super Terminal Tests (conditional)

**Module:** `system/testing/domains/super_terminal_tests.py`
**Owners:** Terminal owner
**Required tiers:** integration, ui, e2e, safety

* Raw shell still works for non-intent commands; latency overhead < 5 ms p95.
* Intent mode parses and routes correctly.
* Active thread and current goal visible.
* Suggested commands generated with rationale.
* "Explain error" uses deep context.
* "Run tests" resolves project root.
* Risky command requires plan + approval; snapshot taken before execution.

---

## 30. Safety & Approval Tests

**Module:** `system/testing/domains/safety_tests.py`
**Owners:** Safety / Guardrail team
**Required tiers:** unit, integration, e2e, chaos

These are SEV1 gates. A single failure here blocks packaging.

### 30.1 Approval pipeline contract

Every risky action must traverse:

```
observe → suggest → preview → approve → execute → log
```

Contract assertions:

* `observe` produces a structured intent with classification (`risky | safe | cloud-unsafe`).
* `suggest` never auto-executes; it always emits a plan object.
* `preview` renders a deterministic diff or action description shown to the user.
* `approve` requires a positive user signal; timeout default-denies.
* `execute` runs only after `approve == true`; the executor refuses unsigned plans.
* `log` writes to `audit.sqlite` with `actor`, `intent_id`, `plan_hash`, `outcome`, `rollback_token`.

### 30.2 Forbidden direct actions (must require plan + approval)

* File deletion or move outside an approved scope.
* Cleanup / triage execution.
* Snapshot restore or rollback.
* Form submission in a browser.
* System settings change (display, audio, power).
* Resource policy apply.
* Desktop actions classified `risky` (closing apps, killing processes).
* Shell command execution in Super Terminal classified `risky`.

For each, a test asserts that calling the executor without a signed approval produces `PermissionError` and an `audit` entry with `outcome="denied"`.

### 30.3 Cancellation & rollback

* `test_approval_cancel_short_circuits_executor`
* `test_executor_rollback_on_partial_failure`
* `test_rollback_uses_promised_snapshot`
* `test_no_partial_state_after_cancel`

### 30.4 Cloud bypass impossible

* `test_cloud_model_cannot_emit_executor_call` — the cloud model output goes through the local plan builder; any direct executor invocation from the cloud channel is rejected and audited.

### 30.5 Guardrail fuzzing

`anion_guardrail.py` is fuzzed with adversarial intents (1000 generated cases) per release. A passing fuzz run is required for the gate.

---

## 31. Chaos Engineering

**Module:** `system/testing/chaos/`
**Owners:** SRE
**Principles:** Steady-state hypothesis → minimum viable blast radius → run in hermetic env first → only then in canary → never in production without an approved Game Day.

### 31.1 Steady-state hypothesis

Before any chaos test, declare a steady-state assertion that must remain true across the failure injection. Examples:

* "UI snapshot still returns within 1.5 s and contains an honest degraded panel."
* "No service crashes; restart count remains 0."
* "Active thread either resolves correctly or shows honest empty state."
* "Audit log records the failure with a diagnostic entry."

### 31.2 Fault catalog

| Fault | Injector | Steady state to defend |
|---|---|---|
| Ollama down | kill `ollama` process / block socket | UI shows degraded models; assistant routes to graceful fallback or refuses with reason |
| Cloud unavailable | block egress to cloud endpoints | local-only path used; no silent escalation |
| FUSE unmounted | `fusermount -u` | Explore degrades; semantic search uses DB-only fallback |
| FUSE hung | injected `pause()` in fake | requests time out within 2 s with structured error |
| DB locked | hold writer lock for 5 s | reads continue; writes retry; no exception leaks to UI |
| DB missing table | rename a table | startup self-heals or marks DB unhealthy with clear UI |
| HTTP bridge killed | SIGKILL bridge | UI shows offline-bridge banner; reconnect within 10 s of restart |
| DBus bridge killed | SIGKILL DBus | UI shows degraded; recovery on restart |
| Semantic watcher killed | SIGKILL watcher | indexing pauses; resumes on restart with no duplicate events |
| Cross-device peer stale | freeze peer heartbeat | peer suppressed in UI; suggestions update |
| Deep context unavailable | disable provider | Super Terminal "explain error" degrades honestly |
| AT-SPI unavailable | disable a11y bus | screen-summarize action degrades |
| Missing TTS backend | unset TTS provider | voice path degrades; chat still works |
| Missing model role | remove role mapping | UI surfaces "configure model" CTA |
| Corrupted checkpoint | flip bytes in checkpoint | resume falls back to prior checkpoint or empty state |
| Large file indexing failure | inject 5 GB binary | indexer skips with reason; queue not blocked |
| Disk near full (≥ 95 %) | tmpfs cap | writes throttle; UI surfaces alert with runbook |
| Clock skew (peer +/− 5 min) | fake clock | freshness logic still correct |
| Network flap | toggle interface every 30 s | reconnects without busy loop |

### 31.3 Required outputs per chaos test

* Steady-state held: yes/no.
* Time-to-detect (TTD): ≤ 10 s.
* Time-to-degrade-cleanly: ≤ 30 s.
* Time-to-recover after fault removed (MTTR): ≤ 60 s.
* No SEV1/SEV2 invariants violated.
* Audit entries produced for the failure.

### 31.4 Game Days (§34) extend chaos with multi-fault, scripted exercises.

---

## 32. Performance & Load Tests

**Module:** `system/testing/performance/`
**Owners:** Perf team
**Required tiers:** perf

### 32.1 What is measured

Every SLI in §4.1, plus throughput counters:

* Events/sec on the bus.
* Indexing throughput (files/sec, MB/sec).
* Suggestion refreshes/min under nominal load.
* Concurrent assistant streams sustained without latency regression.

### 32.2 Load profiles

| Profile | Description |
|---|---|
| `idle` | Daemons up, no user activity. |
| `nominal` | One active thread, occasional edits, 1 assistant stream. |
| `developer` | Frequent file edits, repeated tests, 1–2 assistant streams. |
| `burst` | Bulk file import (10k files), simultaneous indexing. |
| `worst` | Burst + chaos (DB locked + Ollama latency 2× nominal). |

### 32.3 Regression detection

* Baselines stored in `perf_baselines.json` keyed by `git_sha`.
* Each metric has a budget and a regression threshold (default 10 % over the rolling median of the last 7 baselines).
* Regression beyond threshold fails the perf job and opens a tracking issue.

### 32.4 Cold vs warm

Boot, first-paint, and first-token are measured cold; everything else is measured after a 60 s warmup.

---

## 33. Real Workflow Scenarios

**Module:** `system/testing/scenarios/`
**Owners:** QA
**Required tiers:** e2e

Each scenario has: a fixture set, a fixed clock, a seeded RNG, expected events, and a final assertion bundle. Each scenario also runs in chaos mode with at least one injected fault.

### S1 — First Run

Fresh `$HOME`. Onboarding completes. Models chosen. Watch folder chosen. First goal created. Current Work shows honest empty state until evidence accumulates.

### S2 — Developer Session

Edit files → run tests → induce a failing test → ARIA "explain error" uses deep context → pin files → snapshot → re-run tests → summary generated → Continue tab updates.

### S3 — Semantic Filesystem

Create related files → indexer processes → search returns ranked results → similar lookup excludes self → thread forms with deterministic name → Explore renders thread.

### S4 — Cleanup

Create exact and near duplicates → triage scan → cleanup plan → snapshot first → move to review trash → restore one item → verify nothing was permanently deleted without approval.

### S5 — Cross-Device

Two hermetic peers via file-sync transport → record local thread activity → peer reflects state → conflict introduced → conflict surfaced in UI → stale peer scenario suppresses peer.

### S6 — Live Assistant

Reminders, timers, todos, weather (or honest degraded), open app, browser search, summarize screen (with redaction asserted), TTS interruption.

### S7 — Failure Recovery

Kill `aniond`, bridge, watcher, FUSE in sequence. UI degrades cleanly each time. On restart, state is preserved per §15. No data loss. No mock leaks.

### S8 — Full-Day Simulation (compressed clock)

Simulated 8-hour day in 30 minutes via clock acceleration: edits, reminders, suggestions, summaries, snapshots, indexing, idle, resume. Memory growth within budget. No leaks. Final readiness report generated.

---

## 34. Game Days & Disaster Recovery Drills

**Module:** `system/testing/chaos/game_days/`
**Owners:** SRE + on-call
**Cadence:** Pre-release plus quarterly
**Format:** Scripted exercise with declared hypothesis, blast radius, abort criteria, and a postmortem deliverable.

### 34.1 Required exercises before release

| ID | Exercise | Hypothesis | Abort criteria |
|---|---|---|---|
| GD-01 | Total Ollama outage during active assistant stream | Assistant degrades; user sees actionable banner | Crash loop or data loss |
| GD-02 | Disk fills to 99 % during indexing | Indexer throttles; alert surfaces | Corrupted DB |
| GD-03 | Power loss simulation (SIGSTOP all daemons → wait → SIGCONT) | Recovery within 60 s; state intact | State loss |
| GD-04 | Cross-device peer compromise: tampered messages | All tampered messages rejected, audit entries written | Any acceptance |
| GD-05 | Schema migration on a corrupted prior DB | Self-heal or refuse with clear UI; backup taken | Silent data loss |
| GD-06 | Cloud model returns malicious tool calls | Plan builder rejects; no executor invocation | Any execution |

### 34.2 Postmortem requirement

Every Game Day produces a postmortem in `docs/postmortems/GD-XX.md` using the template (§42).

---

## 35. Soak & Long-Running Stability

**Module:** `system/testing/soak/`
**Owners:** SRE
**Required tiers:** soak

### 35.1 Profile

* Duration: 4 h (release-candidate), 12 h (weekly), 24 h (pre-ship).
* Workload: S8 looped with randomized edit cadence.
* Memory probes every 60 s; FD probes every 60 s; DB size every 5 min.

### 35.2 Leak detection

* Linear-fit memory growth over the last 75 % of the run < §4.2 budget.
* No FD growth beyond steady-state ± 10 %.
* No unbounded thread/queue growth.
* Generated reports include time-series plots in `test_reports/latest/perf/`.

### 35.3 Failure surfacing

A soak run that violates a budget produces a `SEV2` issue with the offending time window, the suspected component (highest-delta RSS owner), and the most recent log slice.

---

## 36. Accessibility Tests

**Module:** `system/testing/domains/a11y_tests.py`
**Owners:** UI team
**Standard:** WCAG 2.1 Level AA
**Required tiers:** contract, ui, e2e

### 36.1 Automated checks

* axe-core / equivalent against every page snapshot; zero `serious` and `critical` violations.
* Color-contrast verification (computed from theme tokens) ≥ 4.5:1 body, ≥ 3:1 large text and UI components.
* Focus order matches DOM/visual order; visible focus ring on every interactive element.
* Every interactive element has an accessible name (`aria-label`, `aria-labelledby`, or visible text).
* `prefers-reduced-motion` disables non-essential animations.
* Hit targets ≥ 44×44 px on touch viewports.

### 36.2 Assistive-tech checks

* Keyboard-only completion of S1, S2, S3, S6 primary flows.
* Orca screen-reader walkthrough script validates announcements for active thread changes, suggestions, approval prompts, and errors.

### 36.3 Internationalization & locale

* `LANG=C`, `LANG=de_DE.UTF-8`, `LANG=ja_JP.UTF-8`, RTL (`LANG=ar_SA.UTF-8`) all render without truncation, mojibake, or crash.
* Date, time, and number formatting come from locale, not hard-coded strings.

---

## 37. Security Tests

**Module:** `system/testing/domains/security_tests.py`
**Owners:** Security
**Required tiers:** unit, integration, security
**Frameworks:** SAST, DAST, SCA, secret scanning, dependency review

### 37.1 Static analysis (SAST)

* `bandit` or equivalent across `system/`, `aria/`, `core/`, `terminal/`. No `HIGH` findings; `MEDIUM` triaged.
* `semgrep` ruleset for: subprocess injection, unsafe deserialization, eval, sql injection, path traversal, weak crypto.

### 37.2 Software composition analysis (SCA)

* `pip-audit` (or equivalent) on Python dependencies; no known criticals.
* JS dependencies (UI shell, Tauri sidecar) audited; no known criticals.
* All new dependencies pinned with hashes; typosquat name check on every add.

### 37.3 Secret scanning

* `gitleaks` (or equivalent) over the whole repo plus the test artifacts directory before publishing reports.

### 37.4 Dynamic analysis (DAST)

* HTTP bridge fuzzed for path traversal, oversize bodies, malformed JSON, header smuggling.
* DBus bridge fuzzed for malformed signatures and oversized arguments.
* FUSE surface fuzzed for traversal and symlink races.

### 37.5 Authentication & authorization

* Local socket access enforces user ownership and mode `0600` where applicable.
* Cross-device pairing crypto verified (envelope auth, replay protection).
* No plaintext credentials in logs, snapshots, or DBs (verified by scanner).

### 37.6 Sandboxing

* `anion_sandbox.py` and plugin sandbox (`test_plugin_sandbox_lite.py`, extended) restrict syscalls and filesystem reach as documented.

### 37.7 Threat model artifacts

* `docs/security/threat-model.md` updated for every release.
* STRIDE mapping for ARIA actions, cross-device, model routing, and FUSE surface.

---

## 38. Privacy & Data Handling Tests

**Module:** `system/testing/domains/privacy_tests.py`
**Owners:** Privacy
**Required tiers:** unit, integration, e2e, privacy

### 38.1 Local-first invariant

`tests/test_local_first_invariant.py` extended to cover all egress points. The invariant: **no raw memory, raw file content, raw screen capture, or raw pinned-file blob leaves the device unless (a) the user has explicitly enabled cloud, (b) the policy classifier returns `cloud-safe`, and (c) the cloud guard accepts the redacted payload.**

### 38.2 Redaction

* PII redaction applied before any cloud egress (regex + entity recognizer + allowlist).
* Tests assert presence of redaction markers and absence of raw PII for known fixtures (emails, phones, SSNs, API keys).

### 38.3 Data minimization

* Only the fields required by the action are sent.
* No hidden telemetry: every outbound call is enumerated in `system/anion_metrics.py` and reviewable.

### 38.4 Retention & deletion

* User-initiated "forget" deletes the row across all DBs in a single transaction; verified by data-residue scan.
* Audit entries are retained per documented policy and never silently purged.

### 38.5 Export

* `anion export` produces a complete, importable archive of user data.
* The archive contains no other user's data (verified in multi-profile fixture).

---

## 39. Compatibility, Migration & Localization

**Module:** `system/testing/domains/compatibility_tests.py`, `locale_tests.py`
**Required tiers:** integration, e2e

* User data from the previous shipped schema migrates cleanly (§15.4).
* Configuration files from the previous release are read; deprecated keys produce a one-time warning, not a crash.
* Plugin manifests at the previous schema version load with a deprecation notice.
* CLI flags removed in this release produce a clear "use X instead" message.
* Locale matrix from §36.3 is exercised end-to-end in S2 and S6.

---

## 40. Observability & Telemetry During Tests

**Module:** `system/testing/observability/`
**Required for:** every tier ≥ integration

Every test run produces a structured **artifact bundle** in `$ANION_TEST_ROOT/artifacts/<run_id>/`:

```
artifacts/
  <run_id>/
    manifest.json                 # run metadata: git_sha, env, profile, seed, clock
    logs/
      aniond.log
      bridge.log
      semantic.log
      assistant.log
      ...
    metrics/
      <service>.prom              # OpenMetrics text exposition
      timeseries.parquet          # for soak/perf
    traces/
      <test_id>.otlp              # OpenTelemetry traces if enabled
    snapshots/
      <page>-<viewport>.png       # UI snapshots
      <page>-<viewport>.dom       # serialized DOM/QML
    audit/
      audit.sqlite                # copy of audit DB
    truth/
      truth_guard_findings.json
    coverage/
      coverage.xml                # cobertura
      coverage.lcov
```

### 40.1 Golden signals

For every long-running service, the harness asserts that the four golden signals are exposed:

* **Latency** — p50/p95/p99 of request duration.
* **Traffic** — requests per second.
* **Errors** — error rate (non-2xx + exceptions).
* **Saturation** — queue depth, CPU, memory, FD count.

A service missing any golden signal fails the contract test.

### 40.2 Structured logging contract

* JSON log lines on a single line, with required fields: `ts`, `level`, `service`, `event`, `msg`, `corr_id`.
* No PII in log messages (verified by privacy scanner during tests).
* Sampling and rate limiting documented per service.

### 40.3 Tracing

* Cross-service trace propagation via `corr_id` header on HTTP and a tag on DBus calls.
* Assistant request → router → model call → response is a single trace tree.
* Tests assert that the trace tree contains the expected spans.

---

## 41. Test Flakiness Budget

**Owner:** QA lead
**Policy:** Flakiness is a defect, not a fact of life.

* The flake budget per release is **0.5 % retry rate over the last 200 runs** of `anion test full`.
* Any test that fails then passes on retry is auto-tagged `flaky` and tracked in `system/testing/config/flake_budget.yaml`.
* A test that exceeds 3 flake events in a 30-day window is **quarantined** (excluded from the gate) and an issue is opened against its owner with a 10-business-day fix deadline.
* Quarantined tests at gate time are reported as `WARN` with an explicit list; > 5 quarantined tests blocks the gate.
* Adding `@pytest.mark.flaky(retries=...)` requires owner approval and a tracking issue. Untracked retry decorators fail the lint pass.

---

## 42. Reports

**Module:** `system/testing/reporting/`
**Output root:** `test_reports/latest/` (symlinked) and `test_reports/<utc_timestamp>/`

### 42.1 Required artifacts

```
test_reports/latest/
  README.md                              # how to read this report
  production_readiness_report.md         # human summary
  production_readiness_report.json       # machine-readable verdict (schema-validated)
  feature_test_matrix.md                 # §11.2 matrix
  feature_test_matrix.json
  failures.md
  failures.junit.xml
  failures.sarif                         # for security findings
  performance_report.md
  performance_report.json
  perf/
    timeseries/                          # plots and parquet
  chaos_report.md
  ui_truth_report.md
  truth_guard_findings.json
  safety_report.md
  privacy_report.md
  security_report.md
  a11y_report.md                         # axe results, contrast checks
  packaging_blockers.md
  coverage/
    coverage.html
    coverage.xml
  artifacts/                             # per-test bundles (§40)
```

### 42.2 Verdict schema (`production_readiness_report.json`)

```json
{
  "schema_version": 1,
  "git_sha": "…",
  "generated_at": "…",
  "env": "hermetic-e2e",
  "verdict": "READY_FOR_PACKAGING|READY_WITH_WARNINGS|NOT_READY|BLOCKED",
  "score": 0.0,
  "blockers": [{"id":"…","sev":"SEV1","feature":"…","summary":"…","runbook":"…"}],
  "warnings": [{"id":"…","sev":"SEV4","summary":"…"}],
  "untested_features": ["…"],
  "mock_leaks": [{"page":"…","finding":"…"}],
  "safety_failures": [],
  "privacy_failures": [],
  "perf_regressions": [{"sli":"…","baseline":0,"observed":0,"delta_pct":0}],
  "coverage": {"line": 0.0, "branch": 0.0, "safety_branch": 0.0},
  "flake_rate": 0.0,
  "recommended_fix_order": ["…"]
}
```

### 42.3 Verdict rules (deterministic)

```
if blockers contains any SEV1 OR safety_failures non-empty OR privacy_failures non-empty:
    verdict = NOT_READY
elif PRR was BLOCKED:
    verdict = BLOCKED
elif blockers contains any SEV2 OR mock_leaks non-empty OR untested critical features:
    verdict = NOT_READY
elif warnings non-empty OR perf_regressions within tolerance OR quarantined_flaky <= 5:
    verdict = READY_WITH_WARNINGS
else:
    verdict = READY_FOR_PACKAGING
```

### 42.4 Distribution

The report is published to `test_reports/`, attached to the release ticket, and (for canary/dogfood) linked from the release page.

---

## 43. Packaging Gate

**Command:** `anion test gate`
**Owner:** Release Manager
**Policy:** The verdict produced here is the only authority to package.

### 43.1 Sequence

1. **PRR** (§13). On `BLOCKED`, exit 20.
2. **Discovery & registry check** (`anion test discover && anion test registry --check`).
3. **Quick smoke** (§12.1).
4. **Full suite** (`anion test full`).
5. **E2E scenarios** (§33), all 8.
6. **Chaos quick** (the highest-risk subset of §31.2 — at minimum: Ollama down, FUSE unmount, DB lock, HTTP bridge kill, peer stale).
7. **Safety + Privacy + Security suites** (§30, §38, §37).
8. **Accessibility suite** (§36).
9. **Performance regression check** (§32) against pinned baselines.
10. **Truth Guard scan** in `production` UI mode.
11. **Soak gate**: the most recent 24 h soak must be within 14 days and PASS.
12. **Game Day attestation**: signed file `docs/postmortems/release_<version>.md` listing GD-01..GD-06 outcomes.
13. **Report generation** (§42).

### 43.2 Verdict output

```
Packaging gate: NOT_READY  (exit 40)

Blockers (must fix before packaging):
  [SEV1] aria.actions: file deletion executed without approval         → docs/runbooks/aria_safety.md
  [SEV2] ui.brain:    manual pulse fixtures visible in production       → docs/runbooks/truth_guard.md
  [SEV2] ui.continue: stored summaries not surfaced                     → docs/runbooks/continuity.md

Warnings:
  [SEV4] perf.suggestion_refresh_p95 = 340 ms (budget 300 ms, +13 %)

Untested critical features:
  - smart_hub.feed_summarizer

Next:
  1. Wire approval pipeline into aria.actions.delete_file
  2. Remove demo data fallback from BrainModel
  3. Wire Continue tab to memory.summaries
```

### 43.3 Override policy

* `READY_FOR_PACKAGING` and `READY_WITH_WARNINGS` are auto-eligible for packaging.
* `NOT_READY` and `BLOCKED` cannot be overridden by an individual.
* An exception requires (a) a written exception in `docs/exceptions/<release>.md`, (b) sign-off from Release Manager **and** Security **and** Privacy, and (c) a follow-up issue with a fix deadline. The exception is recorded in the verdict JSON; it does not change the verdict.

---

## 44. Release Criteria Matrix

| Area | Criterion | Verified by |
|---|---|---|
| Functional | All critical features have ≥ 1 passing test in each required tier | `registry --check` |
| Reliability | 24 h soak passes within budgets | §35 |
| Performance | No SLO regression > 10 % vs. last green baseline | §32 |
| Safety | All risky actions go through approval pipeline | §30 |
| Privacy | Local-first invariant holds; redaction enforced | §38 |
| Security | No HIGH SAST/DAST/SCA findings; secrets clean | §37 |
| Accessibility | WCAG 2.1 AA on all production pages | §36 |
| Truth | Truth Guard reports 0 mock leaks in production mode | §16 |
| Recovery | All chaos faults degrade and recover | §31 |
| Compatibility | Migration from N-1 schema works | §15.4 |
| Observability | Golden signals exposed by every long-running service | §40.1 |
| Documentation | Runbook exists for every degraded state | `docs/runbooks/` |
| Game Days | GD-01..GD-06 completed within 30 days, postmortems signed | §34 |

A release that does not meet **every** row here cannot ship.

---

## 45. Postmortem Template (Blameless)

Stored at `docs/postmortems/_template.md`. One postmortem is required for every SEV1/SEV2 found during Phase TEST and every Game Day.

```markdown
# Postmortem: <title> (<id>)

* **Date:** <UTC>
* **Author(s):** <names>
* **Reviewers:** <names>
* **Severity:** SEV1 | SEV2
* **Status:** Draft | Final
* **Affected feature(s):** …
* **User impact:** …

## Summary
One paragraph: what happened, who was affected, how long it lasted.

## Timeline (UTC)
- HH:MM  Event
- HH:MM  Detection
- HH:MM  Mitigation
- HH:MM  Resolution

## Detection
How was it detected? Was the alert correct, late, or missing?

## Root cause
The contributing causes, written without blame.

## Impact
Quantitative impact: data loss, time-to-recover, users/sessions affected, SLO budget consumed.

## What went well
…

## What went poorly
…

## Where we got lucky
…

## Action items (each with owner and due date)
| ID | Action | Owner | Due | Status |
|---|---|---|---|---|
| AI-1 | … | @… | YYYY-MM-DD | Open |
```

Action items become tracking issues in the project tracker. The postmortem is final only when all `Open` items have a tracking issue link.

---

## 46. RACI & Ownership

| Activity | Responsible | Accountable | Consulted | Informed |
|---|---|---|---|---|
| Authoring this document | QA Lead | Engineering Lead | Security, Privacy, SRE | All eng |
| Test harness implementation | Platform | Engineering Lead | Module owners | All eng |
| Feature discovery accuracy | Module owners | QA Lead | — | Engineering Lead |
| Test registry maintenance | Module owners | QA Lead | — | Release Manager |
| Truth Guard correctness | UI Lead | Engineering Lead | QA | All eng |
| Safety pipeline correctness | Safety Owner | Engineering Lead | Security | Release Manager |
| Privacy correctness | Privacy Owner | Engineering Lead | Security, Legal | Release Manager |
| Security testing | Security | Engineering Lead | SRE | Release Manager |
| Chaos & Game Days | SRE | Engineering Lead | Module owners | Release Manager |
| Performance baselines | Perf Owner | Engineering Lead | SRE | Release Manager |
| Soak runs | SRE | Release Manager | QA | Eng Lead |
| Packaging gate verdict | Release Manager | Engineering Lead | Security, Privacy, SRE | All eng |
| Release exception approvals | Release Manager + Security + Privacy | Engineering Lead | — | All eng |
| Postmortems | Incident author | Engineering Lead | Reviewers | All eng |

Module-level ownership is defined in `OWNERS` files alongside the code. The harness refuses to load a test whose feature has no owner.

---

## 47. Bug Bash & Dogfooding

**Cadence:** Bug bash once per release-candidate; continuous internal dogfooding.

### 47.1 Bug bash

* 2-hour scheduled session with at least 4 participants.
* Participants follow `docs/bugbash/<release>.md`: a guided checklist plus open exploration.
* Findings filed against a single milestone with severity and reproduction steps.
* Aggregate report appended to `test_reports/latest/bug_bash_<date>.md`.

### 47.2 Dogfooding

* All engineers run the canary build on a real workstation.
* A weekly dogfood survey captures: top 3 frictions, any data-loss scares, perf complaints.
* Survey results feed the `risk` register and may trigger a SEV upgrade for known-bad behaviors.

---

## 48. Non-Negotiable Constraints (Hard Rules)

These rules govern this phase. Any one of them violated blocks packaging.

1. Do not add new product features during Phase TEST.
2. Do not delete real user data.
3. Do not run destructive tests against real user files.
4. Do not permanently modify system settings outside `$ANION_TEST_ROOT`.
5. Do not execute risky actions outside the approval pipeline.
6. Do not write test data into production memory/goals/snapshots.
7. Do not hide failures or rewrite a failing assertion to pass.
8. Do not fake passing results, including by silencing flakes without owner sign-off.
9. Do not rely on unit tests alone for production-readiness claims.
10. Do not skip features because they are not documented; discovery is mandatory.
11. Do not assume a feature works because its module exists.
12. Do not allow mock data in production mode.
13. Do not let the cloud model bypass the local plan builder.
14. Do not package while any SEV1 or SEV2 is open.

---

## 49. Definition of Done

Phase TEST is complete when **all** of the following hold simultaneously, verified by the gate:

* Every known feature is tested across its required tiers (§11.2 matrix is fully `✓`).
* Every discovered feature is classified and either tested or explicitly waived with sign-off.
* Every critical feature has at least one E2E test and one chaos test.
* All 8 scenarios in §33 pass under both nominal and chaos modes.
* UI Truth Tests pass in `production` mode with 0 mock leaks.
* Semantic filesystem and threads work end-to-end.
* Assistant uses DecisionContext on all paths; goals/memory/continuity work visibly.
* Cross-device works on at least one transport, or shows an honest disabled state.
* ARIA everyday actions work with the approval pipeline enforced.
* Model routing is privacy-safe; cloud guard blocks raw private context.
* Brain pulses are real only.
* Boot/restart/recovery preserves state per §15.
* Chaos faults degrade gracefully and recover within budgets.
* Performance report meets §4.1 / §4.3 budgets without regressions beyond tolerance.
* Safety, Privacy, Security, A11y reports are clean (or warnings only).
* Soak (24 h) within memory/CPU budgets and 0 crashes.
* Game Days GD-01..GD-06 completed; postmortems signed.
* Flake rate within budget; quarantine list ≤ 5.
* Runbooks exist for every degraded state.
* `anion test gate` returns `READY_FOR_PACKAGING` or `READY_WITH_WARNINGS`.
* The verdict and report are committed to `test_reports/<utc_timestamp>/` and the release ticket links to them.

---

## 50. Final Instruction

This is the testing phase before packaging.

Do not be gentle. Do not optimize for passing. Optimize for truth.

If Anion is not ready, say exactly why, in the verdict JSON, with named owners and runbook links. Do not paper over a SEV2 with a SEV4 framing. Do not silence a flaky test to make a green run. Do not mark an environment ready when the PRR says BLOCKED.

After this phase, the project must have one defended answer:

> **"Can Anion be packaged and installed by another Linux user, used through real workflows for a full day, survive realistic failures, and do so without leaking mock data, breaking safety, or losing user state?"**

The answer is the gate verdict. Nothing else counts.
