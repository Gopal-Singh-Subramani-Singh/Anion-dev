# 24-Hour Soak Runbook

> **Owner:** SRE / Release Engineering
> **Audience:** Whoever is launching the pre-release soak
> **Pre-requisite:** §44 release-criteria matrix is otherwise green (gate, full, e2e, chaos, security, a11y, Game Days all passing)

This runbook explains how to launch, monitor, and interpret a 24-hour soak run for Anion. The soak is the **last unticked row** in the §44 release matrix.

## What the soak does

`system/testing/soak/soak_runner.py` runs three concurrent activities for the configured duration:

1. **Cycle worker** — repeats `python3 anion_test.py full` every `--cycle-min` minutes (default 5). Each cycle's stdout/stderr is appended to `cycles.log`. A cycle that fails or times out is recorded but the run continues.
2. **Leak detector** — samples per-process RSS, FD count, CPU%, and DB sizes every `--sample-s` seconds (default 60) via `/proc`. Output: one CSV row per sample in `leak.csv`.
3. **Heartbeat** — writes one line every 5 minutes to `heartbeat.log` so you can monitor progress with `tail -f`.

When the deadline hits (or on SIGINT/SIGTERM) the runner runs the leak-detector analyser and writes `soak_report.md` + `soak_report.json`.

All artefacts land in `test_reports/soak/<run_id>/`.

## Pre-flight checklist

Run through this once before launching the 24h. Each line should be ✅ before you start.

- [ ] `anion test gate` returns `READY_FOR_PACKAGING` on a fresh run.
- [ ] `anion test full` passes (≤ 1 acceptable degraded).
- [ ] No other heavy workload is running on this host (build, training, etc.). The reference profile expects a quiet host.
- [ ] At least 5 GB free in `~/.anion/` and in the partition holding `test_reports/`.
- [ ] `aniond`, `anion-bridge`, `ollama` are running (check `systemctl --user status anion.target` or `anion status`).
- [ ] Time on the host is correct (`timedatectl status`).
- [ ] If running over SSH: launch through `tmux`, `screen`, `nohup`, or `systemd-run --user --scope` so the soak survives the SSH session ending.
- [ ] Notifications: optional, but consider `mail`/`ntfy` on completion (see end of this doc).

## Launch — pick one of these

### Option A: tmux (recommended for interactive operators)

```bash
tmux new -s soak -d \
  'cd ~/anion && python3 system/testing/soak/soak_runner.py --hours 24 \
     2>&1 | tee /tmp/anion-soak-$(date +%Y%m%dT%H%M%S).log; \
   echo "soak finished at $(date -u +%FT%TZ); rc=$?"; \
   read -t 60'

# Reattach later:
tmux attach -t soak

# Monitor without attaching:
tmux capture-pane -t soak -p
```

### Option B: nohup + disown (no tmux)

```bash
cd ~/anion
LOG=/tmp/anion-soak-$(date +%Y%m%dT%H%M%S).log
nohup python3 system/testing/soak/soak_runner.py --hours 24 \
  >>"$LOG" 2>&1 &
echo $! > /tmp/anion-soak.pid
disown

# Tail:
tail -f "$LOG"

# Stop early:
kill -TERM "$(cat /tmp/anion-soak.pid)"
```

### Option C: systemd-run (most robust)

```bash
cd ~/anion
systemd-run --user --scope --unit anion-soak \
  python3 system/testing/soak/soak_runner.py --hours 24

# Status:
systemctl --user status anion-soak
journalctl --user -u anion-soak -f

# Stop:
systemctl --user stop anion-soak
```

### Option D: anion CLI shortcut

```bash
anion test soak --hours 24
```

This calls the embedded soak mode in the harness (cycle-only, no leak detector). Use Option A/B/C if you want the full leak-detector pipeline — they are the canonical 24-h paths.

## Tuning knobs

| Flag | Default | Notes |
|---|---|---|
| `--hours` | required | use `--minutes 5` for a smoke |
| `--cycle-min` | 5 | minutes between cycle starts; 5 is a good balance, 1 is hot loop, 15 is gentle |
| `--sample-s` | 60 | leak-detector sample interval; 60 keeps `leak.csv` reasonable (~1500 rows / process / 24 h) |
| `--mode` | `full` | use `quick` for a low-impact soak; `e2e` for stress |
| `--target` | `aniond,anion_http_bridge,anion-bridge,anion_agentd,ollama` | repeatable; matches by basename, /proc Name, `/path/aniond.py`, or `-m system.anion_http_bridge` |
| `--run-id` | UTC timestamp | overrides the run directory name |

## Monitoring during the run

```bash
# Live: cycle output streaming
tail -f test_reports/soak/<run_id>/cycles.log

# Live: heartbeat (one line / 5 minutes)
tail -f test_reports/soak/<run_id>/heartbeat.log

# Live: latest leak samples
tail -f test_reports/soak/<run_id>/leak.csv | column -ts,

# Snapshot: cycle pass/fail count so far
grep -c "^--- cycle .* done rc=0" test_reports/soak/<run_id>/cycles.log
grep -c "^--- cycle .* done rc=[^0]" test_reports/soak/<run_id>/cycles.log

# Snapshot: partial leak analysis (does NOT need the run to finish)
python3 -m system.testing.soak.leak_detector \
  --analyse \
  --out test_reports/soak/<run_id>/leak.csv \
  --growth-budget-pct-per-24h 5
```

The partial analyser respects the `min_window_hours` gate: under one wall-hour of data, every process verdict is `INDETERMINATE` (not `PASS`), so you can't accidentally claim victory at hour 1.

## Abort criteria

Abort the soak (SIGINT/SIGTERM) if any of these happen mid-run:

| Trigger | Why |
|---|---|
| `aniond` or `anion-bridge` enters a crash-loop (Restarts > 5 in journal) | The system isn't surviving its own services; the soak result is invalid. |
| `cycles.log` shows the same SEV1/SEV2 failure 3 cycles in a row | A real bug — soak data past this point isn't useful, fix and restart. |
| Disk free under `~/.anion/` falls below 1 GB | DBs may corrupt. Stop, free space, restart. |
| Host is rebooted, suspends, or the user logs out without a `--user --scope` unit / linger enabled | Soak is invalidated; relaunch from scratch. |
| Partial leak analysis at hour ≥ 4 reports `verdict: FAIL` consistently across 2 consecutive checks | Leak is real, no point waiting another 20 hours. |

When you abort, the runner still writes a final `soak_report.md` + `.json` from the data it has.

## Acceptance criteria

A soak passes if **all** of these hold on the final report:

| Metric | Target |
|---|---|
| Cycle pass rate | 100 % (zero `cycles_fail`) |
| Per-process RSS growth (linear fit, last 75 %) | ≤ 5 % per 24 h |
| FD count growth | ≤ 10 % per 24 h, no monotonic upward trend |
| Leak verdict | `PASS` (not `WARN`, not `FAIL`) |
| `aniond` / `anion-bridge` / `ollama` uptime | ≥ 99.9 % (no crash, no restart) |
| `cycles.log` unhandled exceptions | 0 — repeating tracebacks |
| DB integrity_check at end | `ok` for every DB |
| Heartbeat lag | ≤ 6 minutes (5 nominal + 1 slack) for any 5-minute slot |

The auto-generated report covers the first four directly. The other four require the operator to look at logs and run a final `anion test gate`.

## After the run — sign-off

```bash
# 1. Re-render report (forces fresh analysis with current budget).
python3 -m system.testing.soak.leak_detector \
  --analyse --out test_reports/soak/<run_id>/leak.csv > /tmp/leak.json

# 2. Sanity: gate is still green after a day of soak.
python3 anion_test.py gate

# 3. DB integrity sweep.
for db in ~/.anion/*.db ~/.anion/context/events.db; do
  echo -n "$db: "
  sqlite3 "$db" "PRAGMA integrity_check" | head -1
done

# 4. If everything is ok, sign off in the postmortem.
cat > docs/postmortems/SOAK-$(date +%Y%m%d).md <<EOF
# Postmortem: 24-Hour Soak ($(date +%Y-%m-%d))
* Status: Final
* Verdict: PASS
* Run dir: test_reports/soak/<run_id>/
* Cycles: <total>/<total> (100% pass)
* Leak verdict: PASS
* Sign-off: <your-name>, $(date -u +%FT%TZ)
EOF
```

## Common failure modes and fixes

| Symptom | Likely cause | Fix |
|---|---|---|
| `cycles_fail` grows but always the same test | Real product regression | Open a SEV2 issue with the failing test ID + log slice; abort soak. |
| RSS growth flagged on `aniond` only | Memory leak in a python service | Profile with `tracemalloc` overnight; bisect against previous good build. |
| RSS growth on `ollama` | Model warm cache (expected first hour, not after) | Check Ollama version notes; consider running with `OLLAMA_KEEP_ALIVE=2h`. |
| FD count climbs linearly | Unclosed sockets/files in a daemon | `ls -l /proc/<pid>/fd` snapshots at hour 0 and hour 12 to identify the leaking handle type. |
| Cycle wall time creeps upward | DB without `VACUUM` or growing event log | Check DB sizes in `leak.csv` — large growth means run `VACUUM`. |
| All cycles INDETERMINATE in final report | Soak ran for less than 1 wall hour | Re-run for ≥ 1 hour minimum; 24 h is the canonical run. |

## Smoke (5 minutes) — sanity check before launching 24h

```bash
python3 system/testing/soak/soak_runner.py --minutes 5 \
  --cycle-min 1 --sample-s 10
```

The smoke succeeds when:
- 4–5 cycles complete and all pass.
- `leak.csv` has ≥ 100 rows.
- The final verdict is `INDETERMINATE` (not `FAIL`) — this is **expected** because the analysis window is below 1 hour.

If the smoke fails, fix that first; do not start a 24-hour run on a broken pipeline.

## Optional: notification on completion

```bash
# Replace the launch command with this wrapper:
(
  python3 system/testing/soak/soak_runner.py --hours 24
  RC=$?
  if command -v ntfy >/dev/null 2>&1; then
    ntfy publish anion-soak "soak finished rc=$RC at $(date -u)"
  elif command -v mail >/dev/null 2>&1; then
    echo "soak rc=$RC" | mail -s "Anion soak done" "$USER@localhost"
  fi
) &
disown
```

## Artefacts produced

```
test_reports/soak/<run_id>/
  cycles.log              # streamed stdout/stderr from each `anion test full`
  heartbeat.log           # one line every 5 minutes
  leak.csv                # one row per sample (proc + db rows)
  leak.analysis.json      # populated when --analyse runs
  soak_report.md          # human summary
  soak_report.json        # machine summary
```

These are the canonical evidence for the 24-h soak row in the §44 release matrix. Attach `soak_report.md` to the release ticket; commit a short postmortem to `docs/postmortems/`.
