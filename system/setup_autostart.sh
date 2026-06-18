#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════════════════
#  setup_autostart.sh — Anion systemd user-unit installer & repair tool
#
#  Goals:
#   1. Make Anion daemons start on system boot (not just on login)
#   2. Generate a single canonical set of unit files (hyphen-named)
#   3. Heal broken symlinks and the historic aniond self-After bug
#   4. Provide an `anion-ui.target` so the UI's minimum dependencies
#      can be brought up with one command
#
#  Default mode is DRY-RUN — nothing changes until you re-run with
#  `--apply`. Most operations are idempotent and reversible.
#
#  Optional final step (requires sudo) is enabling lingering so user
#  services start at boot, before login. The script PRINTS the command
#  but never runs it itself — you stay in control.
# ═══════════════════════════════════════════════════════════════════════
set -euo pipefail

# ─── Configuration ────────────────────────────────────────────────────
ANION_ROOT="${ANION_ROOT:-$HOME/anion}"
SYSTEM_DIR="${ANION_ROOT}/system"
VENV_PY="${SYSTEM_DIR}/.venv/bin/python3"
USER_UNIT_DIR="$HOME/.config/systemd/user"
BACKUP_DIR="$USER_UNIT_DIR/_backup_$(date +%Y%m%d_%H%M%S)"

DRY_RUN=1
DO_CLEAN=0
VERBOSE=0

# ─── CLI ──────────────────────────────────────────────────────────────
print_usage() {
  cat <<USAGE
Anion autostart setup

Usage: $(basename "$0") [--dry-run | --apply] [--clean] [--verbose]

  --dry-run   (default) Diagnose and show the changes that would be made.
  --apply     Actually write/repair unit files.
  --clean     Also disable+remove the duplicate underscore-named units
              (only takes effect with --apply).
  --verbose   Print extra detail.
  -h, --help  Show this help.

After --apply, you'll typically also run (requires sudo):
  sudo loginctl enable-linger \$USER     # so services start at boot
  systemctl --user daemon-reload
  systemctl --user start anion-ui.target

USAGE
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run) DRY_RUN=1 ;;
    --apply)   DRY_RUN=0 ;;
    --clean)   DO_CLEAN=1 ;;
    --verbose|-v) VERBOSE=1 ;;
    -h|--help) print_usage; exit 0 ;;
    *) echo "Unknown arg: $1"; print_usage; exit 2 ;;
  esac
  shift
done

# ─── Output helpers ───────────────────────────────────────────────────
C_RESET="\033[0m"; C_DIM="\033[2m"; C_BOLD="\033[1m"
C_GREEN="\033[32m"; C_YELLOW="\033[33m"; C_RED="\033[31m"; C_BLUE="\033[36m"
[[ -t 1 ]] || { C_RESET=""; C_DIM=""; C_BOLD=""; C_GREEN=""; C_YELLOW=""; C_RED=""; C_BLUE=""; }

step()    { echo -e "${C_BOLD}${C_BLUE}▸${C_RESET} ${C_BOLD}$*${C_RESET}"; }
ok()      { echo -e "  ${C_GREEN}✓${C_RESET} $*"; }
warn()    { echo -e "  ${C_YELLOW}!${C_RESET} $*"; }
err()     { echo -e "  ${C_RED}✗${C_RESET} $*"; }
note()    { echo -e "  ${C_DIM}·${C_RESET} ${C_DIM}$*${C_RESET}"; }
prefix()  { if [[ $DRY_RUN -eq 1 ]]; then echo -e "  ${C_DIM}[dry]${C_RESET} $*"; else echo -e "  ${C_GREEN}[do]${C_RESET}  $*"; fi; }

# ─── Pre-flight ───────────────────────────────────────────────────────
if [[ ! -d "$SYSTEM_DIR" ]]; then
  err "Anion system dir not found: $SYSTEM_DIR (set ANION_ROOT to override)"
  exit 1
fi
if [[ ! -x "$VENV_PY" ]]; then
  warn "Python venv not found at $VENV_PY (services may fail to start)"
fi

mkdir -p "$USER_UNIT_DIR"

if [[ $DRY_RUN -eq 1 ]]; then
  echo -e "${C_DIM}╭─────────────────────────────────────────────────────╮${C_RESET}"
  echo -e "${C_DIM}│${C_RESET}  ${C_BOLD}DRY-RUN MODE${C_RESET} — no files will be modified.       ${C_DIM}│${C_RESET}"
  echo -e "${C_DIM}│${C_RESET}  Re-run with ${C_BOLD}--apply${C_RESET} to commit the changes.      ${C_DIM}│${C_RESET}"
  echo -e "${C_DIM}╰─────────────────────────────────────────────────────╯${C_RESET}"
  echo
fi

# ─── Service catalogue ────────────────────────────────────────────────
# Canonical hyphen-named units. UI-critical first.

declare -A SERVICES_DESC SERVICES_EXEC SERVICES_AFTER SERVICES_REQUIRES SERVICES_RESTART SERVICES_TARGET SERVICES_ENV
SERVICE_ORDER=()

add_service() {
  local name="$1" desc="$2" exec="$3" after="${4:-}" requires="${5:-}" restart="${6:-on-failure}" target="${7:-anion.target}" env="${8:-}"
  SERVICES_DESC[$name]="$desc"
  SERVICES_EXEC[$name]="$exec"
  SERVICES_AFTER[$name]="$after"
  SERVICES_REQUIRES[$name]="$requires"
  SERVICES_RESTART[$name]="$restart"
  SERVICES_TARGET[$name]="$target"
  SERVICES_ENV[$name]="$env"
  SERVICE_ORDER+=("$name")
}

# UI-critical (anion-ui.target)
add_service "aniond"        "Anion Daemon"                   "${VENV_PY} ${SYSTEM_DIR}/aniond.py"                "network.target"                ""                  "always" "anion-ui.target" "PYTHONUNBUFFERED=1"
add_service "anion-bridge"  "Anion HTTP Bridge"              "${VENV_PY} ${SYSTEM_DIR}/anion_http_bridge.py"     "network.target aniond.service" "aniond.service"   "always" "anion-ui.target" "PYTHONUNBUFFERED=1"

# ollama is conditional: skip if snap is already managing it (port 11434 bound).
if ss -tln 2>/dev/null | grep -q '127.0.0.1:11434' && [[ -d "/snap/ollama" ]]; then
  note "ollama already managed by snap on :11434 — skipping ollama.service"
else
  add_service "ollama"        "Ollama AI Runtime"              "$(command -v ollama 2>/dev/null || echo /snap/bin/ollama) serve" "network.target" "" "always" "anion-ui.target" "OLLAMA_HOST=127.0.0.1:11434"
fi

# Supporting services (anion.target)
add_service "anion-agentd"      "Anion Background Agent"          "${VENV_PY} ${SYSTEM_DIR}/anion_agentd.py"           "aniond.service" "" "always"     "anion.target" "ANION_AGENT_IDLE_SECS=25 ANION_AGENT_MIN_TICK=30 ANION_AGENT_POLL_SECS=5"
add_service "anion-ctx"         "Anion Extended Context Engine"   "${VENV_PY} ${SYSTEM_DIR}/anion_ctx.py"              "network.target" "" "on-failure" "anion.target" ""
add_service "anion-semantic"    "Anion Semantic Indexer"          "${VENV_PY} ${SYSTEM_DIR}/anion_semantic.py"         "aniond.service" "" "always"     "anion.target" ""
add_service "anion-extract"     "Anion Semantic Text Extractor"   "${VENV_PY} ${SYSTEM_DIR}/anion_extract.py"          "anion-semantic.service" "" "always" "anion.target" ""
add_service "anion-embed"       "Anion Semantic Embedder"         "${VENV_PY} ${SYSTEM_DIR}/anion_embed.py"            "anion-extract.service" "" "always" "anion.target" ""
add_service "anion-fswatch"     "Anion FS Watcher"                "${VENV_PY} ${SYSTEM_DIR}/anion_fs_watch.py"         "aniond.service" "" "always"     "anion.target" ""
add_service "anion-search"      "Anion D-Bus Search API"          "${VENV_PY} ${SYSTEM_DIR}/anion_search_dbus.py"      "aniond.service" "" "always"     "anion.target" ""
add_service "anion-fuse"        "Anion Semantic FUSE Filesystem"  "${VENV_PY} ${SYSTEM_DIR}/anion_fuse.py $HOME/semantic" "anion-search.service" "" "on-failure" "anion.target" ""

# DBus Microservices (Phase 8A)
add_service "anion-workspace"   "Anion D-Bus Workspace API"       "${VENV_PY} ${SYSTEM_DIR}/anion_workspace.py"        "aniond.service" "" "always"     "anion.target" ""
add_service "anion-triage"      "Anion D-Bus Triage API"          "${VENV_PY} ${SYSTEM_DIR}/anion_triage.py"           "aniond.service" "" "always"     "anion.target" ""
add_service "anion-intent"      "Anion D-Bus Intent API"          "${VENV_PY} ${SYSTEM_DIR}/anion_intent.py"           "aniond.service" "" "always"     "anion.target" ""
add_service "anion-coordinator" "Anion D-Bus Coordinator API"     "${VENV_PY} ${SYSTEM_DIR}/anion_coordinator.py"      "aniond.service" "" "always"     "anion.target" ""
add_service "anion-devices"     "Anion D-Bus Devices API"         "${VENV_PY} ${SYSTEM_DIR}/anion_devices.py"          "aniond.service" "" "always"     "anion.target" ""
add_service "anion-clipboard-sync" "Anion D-Bus Clipboard Sync"   "${VENV_PY} ${SYSTEM_DIR}/anion_clipboard_sync.py"   "aniond.service" "" "always"     "anion.target" ""
add_service "anion-snapshots"   "Anion D-Bus Snapshots API"       "${VENV_PY} ${SYSTEM_DIR}/anion_snapshots.py"        "aniond.service" "" "always"     "anion.target" ""
add_service "anion-memory"      "Anion D-Bus Memory API"          "${VENV_PY} ${SYSTEM_DIR}/anion_memory.py"           "aniond.service" "" "always"     "anion.target" ""
add_service "anion-assistant"   "Anion D-Bus Assistant API"       "${VENV_PY} ${SYSTEM_DIR}/anion_assistant.py"        "aniond.service" "" "always"     "anion.target" ""
add_service "anion-graph"       "Anion D-Bus Graph API"           "${VENV_PY} ${SYSTEM_DIR}/anion_graph.py"            "aniond.service" "" "always"     "anion.target" ""
add_service "anion-sync"        "Anion D-Bus Sync API"            "${VENV_PY} ${SYSTEM_DIR}/anion_sync.py"             "aniond.service" "" "always"     "anion.target" ""
add_service "anion-qos"         "Anion D-Bus QoS API"             "${VENV_PY} ${SYSTEM_DIR}/anion_qos.py"              "aniond.service" "" "always"     "anion.target" ""
add_service "anion-awareness"   "Anion Awareness Engine"          "${VENV_PY} ${SYSTEM_DIR}/anion_awareness.py"        "aniond.service" "" "always"     "anion.target" ""

# ─── Diagnose phase ───────────────────────────────────────────────────
step "Phase 1 — Diagnose"

# 1a. Linger
LINGER_VAL="$(loginctl show-user "$USER" 2>/dev/null | awk -F= '/^Linger=/{print $2}')"
if [[ "$LINGER_VAL" == "yes" ]]; then
  ok "Lingering already enabled — services will start at boot."
else
  warn "Lingering is OFF — services only start on login (not boot)."
  note "After --apply, run:  ${C_BOLD}sudo loginctl enable-linger \$USER${C_RESET}"
fi

# 1b. Broken default.target.wants symlinks
DEAD_LINKS=()
if [[ -d "$USER_UNIT_DIR/default.target.wants" ]]; then
  while IFS= read -r -d '' link; do
    [[ -L "$link" && ! -e "$link" ]] && DEAD_LINKS+=("$link")
  done < <(find "$USER_UNIT_DIR/default.target.wants" -maxdepth 1 -type l -print0 2>/dev/null)
fi
if [[ ${#DEAD_LINKS[@]} -gt 0 ]]; then
  warn "Found ${#DEAD_LINKS[@]} broken symlink(s) in default.target.wants/"
  for l in "${DEAD_LINKS[@]}"; do
    note "$(basename "$l") → $(readlink "$l")"
  done
else
  ok "default.target.wants/ has no dead symlinks."
fi

# 1c. aniond self-reference
SELF_REF=0
if grep -q '^After=aniond.service' "$USER_UNIT_DIR/aniond.service" 2>/dev/null; then
  warn "aniond.service has a self-reference: After=aniond.service (will heal via drop-in)"
  SELF_REF=1
fi

# 1d. Duplicate underscore units
UNDERSCORE_UNITS=()
while IFS= read -r f; do
  UNDERSCORE_UNITS+=("$(basename "$f")")
done < <(find "$USER_UNIT_DIR" -maxdepth 1 -name 'anion_*.service' -type f 2>/dev/null)
if [[ ${#UNDERSCORE_UNITS[@]} -gt 0 ]]; then
  warn "Duplicate underscore-named units present: ${#UNDERSCORE_UNITS[@]}"
  if [[ $VERBOSE -eq 1 ]]; then
    for u in "${UNDERSCORE_UNITS[@]}"; do note "$u"; done
  fi
  note "Pass --clean (with --apply) to disable+remove them."
else
  ok "No duplicate underscore-named units."
fi

# 1e. Stale .save files
STALE=()
shopt -s nullglob
for f in "$USER_UNIT_DIR"/*.service.save; do
  STALE+=("$f")
done
shopt -u nullglob
if [[ ${#STALE[@]} -gt 0 ]]; then
  warn "Stale .service.save files: ${#STALE[@]} (harmless, will be moved to backup)"
fi

echo

# ─── Plan phase ───────────────────────────────────────────────────────
step "Phase 2 — Plan changes"
PLAN=()
PLAN+=("Backup existing units → $BACKUP_DIR")
PLAN+=("Generate anion-ui.target  (UI minimum: aniond + anion-bridge + ollama)")
PLAN+=("Generate anion.target     (anion-ui + supporting services)")
for name in "${SERVICE_ORDER[@]}"; do
  PLAN+=("Generate ${name}.service  (${SERVICES_DESC[$name]})")
done
if [[ $SELF_REF -eq 1 ]]; then
  PLAN+=("Add aniond.service.d/no-self-after.conf to neutralise self-reference")
fi
if [[ ${#DEAD_LINKS[@]} -gt 0 ]]; then
  PLAN+=("Remove ${#DEAD_LINKS[@]} broken symlink(s) in default.target.wants/")
fi
PLAN+=("systemctl --user daemon-reload")
PLAN+=("systemctl --user enable anion.target anion-ui.target  (and each service)")
if [[ $DO_CLEAN -eq 1 && ${#UNDERSCORE_UNITS[@]} -gt 0 ]]; then
  PLAN+=("Disable + remove ${#UNDERSCORE_UNITS[@]} duplicate underscore units")
fi

for p in "${PLAN[@]}"; do prefix "$p"; done
echo

# ─── Execute (or stop) ────────────────────────────────────────────────
if [[ $DRY_RUN -eq 1 ]]; then
  step "Dry-run complete"
  ok "No files were modified."
  echo
  echo "  Re-run with ${C_BOLD}--apply${C_RESET} to commit."
  echo "  Optionally add ${C_BOLD}--clean${C_RESET} to also remove the duplicate underscore units."
  echo
  exit 0
fi

# ─── Apply: backup ────────────────────────────────────────────────────
step "Phase 3 — Apply"
mkdir -p "$BACKUP_DIR"
ok "Backup dir: $BACKUP_DIR"

backup_one() {
  local f="$1"
  [[ -e "$f" ]] || return 0
  cp -a "$f" "$BACKUP_DIR/" 2>/dev/null || true
}

# Backup the canonical units we're about to overwrite + targets + drop-ins
for name in "${SERVICE_ORDER[@]}"; do
  backup_one "$USER_UNIT_DIR/${name}.service"
done
backup_one "$USER_UNIT_DIR/anion.target"
backup_one "$USER_UNIT_DIR/anion-ui.target"
[[ -d "$USER_UNIT_DIR/aniond.service.d" ]] && cp -a "$USER_UNIT_DIR/aniond.service.d" "$BACKUP_DIR/" 2>/dev/null || true

# ─── Generate targets ─────────────────────────────────────────────────
cat > "$USER_UNIT_DIR/anion-ui.target" <<EOF
[Unit]
Description=Anion UI minimum dependencies (daemon + bridge + ollama)
Requires=default.target
After=default.target

[Install]
WantedBy=default.target
EOF
ok "wrote anion-ui.target"

cat > "$USER_UNIT_DIR/anion.target" <<EOF
[Unit]
Description=Anion OS — full daemon suite
Requires=anion-ui.target
After=anion-ui.target

[Install]
WantedBy=default.target
EOF
ok "wrote anion.target"

# ─── Generate services ────────────────────────────────────────────────
gen_unit() {
  local name="$1"
  local desc="${SERVICES_DESC[$name]}"
  local exec="${SERVICES_EXEC[$name]}"
  local after="${SERVICES_AFTER[$name]}"
  local requires="${SERVICES_REQUIRES[$name]}"
  local restart="${SERVICES_RESTART[$name]}"
  local target="${SERVICES_TARGET[$name]}"
  local env="${SERVICES_ENV[$name]}"

  local out="$USER_UNIT_DIR/${name}.service"
  {
    echo "[Unit]"
    echo "Description=${desc}"
    [[ -n "$after" ]] && echo "After=${after}"
    [[ -n "$requires" ]] && echo "Requires=${requires}"
    echo
    echo "[Service]"
    echo "Type=simple"
    echo "WorkingDirectory=${SYSTEM_DIR}"
    echo "ExecStart=${exec}"
    echo "Restart=${restart}"
    echo "RestartSec=3"
    if [[ -n "$env" ]]; then
      for kv in $env; do echo "Environment=${kv}"; done
    fi
    # crash-loop guard (be lenient in dev)
    echo "StartLimitIntervalSec=300"
    echo "StartLimitBurst=10"
    echo
    echo "[Install]"
    echo "WantedBy=${target}"
  } > "$out"
  ok "wrote ${name}.service"
}

for name in "${SERVICE_ORDER[@]}"; do gen_unit "$name"; done

# ─── Drop-in to neutralise the legacy After=aniond.service self-ref ──
mkdir -p "$USER_UNIT_DIR/aniond.service.d"
cat > "$USER_UNIT_DIR/aniond.service.d/no-self-after.conf" <<EOF
# Generated by setup_autostart.sh
# Empty After= to clear any inherited self-reference from older units.
[Unit]
After=
After=network.target
EOF
ok "wrote aniond.service.d/no-self-after.conf"

# ─── Heal broken default.target.wants symlinks ────────────────────────
if [[ ${#DEAD_LINKS[@]} -gt 0 ]]; then
  for l in "${DEAD_LINKS[@]}"; do
    cp -a "$l" "$BACKUP_DIR/" 2>/dev/null || true
    rm -f "$l"
    ok "removed broken symlink: $(basename "$l")"
  done
fi

# ─── Move stale .save files into backup ───────────────────────────────
for f in "${STALE[@]:-}"; do
  [[ -n "$f" && -e "$f" ]] || continue
  mv "$f" "$BACKUP_DIR/" 2>/dev/null || true
  ok "archived $(basename "$f")"
done

# ─── Optional: clean underscore units ─────────────────────────────────
if [[ $DO_CLEAN -eq 1 && ${#UNDERSCORE_UNITS[@]} -gt 0 ]]; then
  step "Phase 3b — Removing duplicate underscore units"
  for u in "${UNDERSCORE_UNITS[@]}"; do
    systemctl --user disable "$u" >/dev/null 2>&1 || true
    backup_one "$USER_UNIT_DIR/$u"
    rm -f "$USER_UNIT_DIR/$u"
    ok "removed $u"
  done
  # Also clean anion.target.wants symlinks pointing to underscore units
  if [[ -d "$USER_UNIT_DIR/anion.target.wants" ]]; then
    find "$USER_UNIT_DIR/anion.target.wants" -maxdepth 1 -name 'anion_*.service' -type l -delete 2>/dev/null || true
    ok "pruned anion.target.wants/ underscore symlinks"
  fi
fi

# ─── Reload + enable ──────────────────────────────────────────────────
step "Phase 4 — Reload & enable"
systemctl --user daemon-reload
ok "daemon-reload"

systemctl --user enable anion-ui.target anion.target >/dev/null 2>&1 || true
ok "enabled targets"

for name in "${SERVICE_ORDER[@]}"; do
  systemctl --user enable "${name}.service" >/dev/null 2>&1 || true
done
ok "enabled all services"

# ─── Final summary ────────────────────────────────────────────────────
echo
step "Done"
ok "Canonical units installed under $USER_UNIT_DIR"
ok "Backup of replaced files: $BACKUP_DIR"
echo
echo -e "  Bring everything up now:"
echo -e "    ${C_BOLD}systemctl --user start anion-ui.target${C_RESET}   # UI minimum"
echo -e "    ${C_BOLD}systemctl --user start anion.target${C_RESET}      # full suite"
echo
if [[ "$LINGER_VAL" != "yes" ]]; then
  echo -e "  ${C_YELLOW}For services to start at boot (before login)${C_RESET}, also run:"
  echo -e "    ${C_BOLD}sudo loginctl enable-linger \$USER${C_RESET}"
  echo
fi
echo -e "  Convenience CLI: ${C_BOLD}$ANION_ROOT/scripts/anion up | down | status | logs${C_RESET}"
echo
