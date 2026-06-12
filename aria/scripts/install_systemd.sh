#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════════════════
#  install_systemd.sh — ARIA systemd user-unit installer
#
#  Goals:
#   1. Make ARIA start automatically on login / boot
#   2. Restart the daemon on crash
#   3. Wait for Ollama to be reachable (when snap or systemd manages it)
#   4. Build and serve the frontend production bundle from one process
#
#  Default mode is DRY-RUN — nothing changes until you re-run with
#  `--apply`. Mirrors the conventions in ../system/setup_autostart.sh.
#
#  Optional final step (sudo) is enabling lingering so the unit starts
#  before login. The script PRINTS the command but never runs it itself.
# ═══════════════════════════════════════════════════════════════════════
set -euo pipefail

# ─── Configuration ────────────────────────────────────────────────────
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ARIA_ROOT="${ARIA_ROOT:-$(dirname "$SCRIPT_DIR")}"
ARIA_VENV_PY="${ARIA_VENV_PY:-${ARIA_ROOT}/.venv/bin/python}"
USER_UNIT_DIR="$HOME/.config/systemd/user"
BACKUP_DIR="$USER_UNIT_DIR/_aria_backup_$(date +%Y%m%d_%H%M%S)"

DRY_RUN=1
DO_BUILD=1
DO_NPM_INSTALL=0
VERBOSE=0

# ─── CLI ──────────────────────────────────────────────────────────────
print_usage() {
  cat <<USAGE
ARIA systemd installer

Usage: $(basename "$0") [--dry-run | --apply] [--no-build] [--npm-install] [--verbose]

  --dry-run      (default) Show the changes that would be made.
  --apply        Actually write unit files and reload systemd.
  --no-build     Skip 'npm run build' for the frontend (use existing dist/).
  --npm-install  Run 'npm install' before the build (first-time setup).
  --verbose      Print extra detail.
  -h, --help     Show this help.

After --apply, the daemon will run via:
  systemctl --user start aria.target
  systemctl --user status aria-backend
  journalctl --user -u aria-backend -f

For services to start before login (boot-time), also run once:
  sudo loginctl enable-linger \$USER

USAGE
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run)     DRY_RUN=1 ;;
    --apply)       DRY_RUN=0 ;;
    --no-build)    DO_BUILD=0 ;;
    --npm-install) DO_NPM_INSTALL=1 ;;
    --verbose|-v)  VERBOSE=1 ;;
    -h|--help)     print_usage; exit 0 ;;
    *) echo "Unknown arg: $1"; print_usage; exit 2 ;;
  esac
  shift
done

# ─── Output helpers (match setup_autostart.sh) ────────────────────────
C_RESET="\033[0m"; C_DIM="\033[2m"; C_BOLD="\033[1m"
C_GREEN="\033[32m"; C_YELLOW="\033[33m"; C_RED="\033[31m"; C_BLUE="\033[36m"
[[ -t 1 ]] || { C_RESET=""; C_DIM=""; C_BOLD=""; C_GREEN=""; C_YELLOW=""; C_RED=""; C_BLUE=""; }

step()    { echo -e "${C_BOLD}${C_BLUE}▸${C_RESET} ${C_BOLD}$*${C_RESET}"; }
ok()      { echo -e "  ${C_GREEN}✓${C_RESET} $*"; }
warn()    { echo -e "  ${C_YELLOW}!${C_RESET} $*"; }
err()     { echo -e "  ${C_RED}✗${C_RESET} $*"; }
note()    { echo -e "  ${C_DIM}·${C_RESET} ${C_DIM}$*${C_RESET}"; }
prefix()  {
  if [[ $DRY_RUN -eq 1 ]]; then echo -e "  ${C_DIM}[dry]${C_RESET} $*"
  else echo -e "  ${C_GREEN}[do]${C_RESET}  $*"; fi
}

# ─── Pre-flight ───────────────────────────────────────────────────────
if [[ ! -d "$ARIA_ROOT" ]]; then
  err "ARIA root not found: $ARIA_ROOT (set ARIA_ROOT to override)"
  exit 1
fi
if [[ ! -f "$ARIA_ROOT/server.py" ]]; then
  err "server.py not found at $ARIA_ROOT/server.py"
  exit 1
fi
if [[ ! -x "$ARIA_VENV_PY" ]]; then
  err "Python venv not found at $ARIA_VENV_PY"
  note "Create it with:  python3 -m venv $ARIA_ROOT/.venv && \\"
  note "                $ARIA_ROOT/.venv/bin/pip install -r $ARIA_ROOT/requirements.txt"
  exit 1
fi
if ! command -v systemctl >/dev/null 2>&1; then
  err "systemctl not found — this installer needs systemd."
  exit 1
fi

mkdir -p "$USER_UNIT_DIR"

if [[ $DRY_RUN -eq 1 ]]; then
  echo -e "${C_DIM}╭─────────────────────────────────────────────────────╮${C_RESET}"
  echo -e "${C_DIM}│${C_RESET}  ${C_BOLD}DRY-RUN MODE${C_RESET} — no files will be modified.       ${C_DIM}│${C_RESET}"
  echo -e "${C_DIM}│${C_RESET}  Re-run with ${C_BOLD}--apply${C_RESET} to commit the changes.      ${C_DIM}│${C_RESET}"
  echo -e "${C_DIM}╰─────────────────────────────────────────────────────╯${C_RESET}"
  echo
fi

# ─── Phase 1: diagnose ────────────────────────────────────────────────
step "Phase 1 — Diagnose"

# Linger
LINGER_VAL="$(loginctl show-user "$USER" 2>/dev/null | awk -F= '/^Linger=/{print $2}')"
if [[ "$LINGER_VAL" == "yes" ]]; then
  ok "Lingering already enabled — services will start at boot."
else
  warn "Lingering is OFF — services only start on login (not boot)."
  note "After --apply, optionally:  ${C_BOLD}sudo loginctl enable-linger \$USER${C_RESET}"
fi

# Ollama detection (for After=)
OLLAMA_AFTER=""
OLLAMA_DESC=""
if ss -tln 2>/dev/null | grep -q '127.0.0.1:11434'; then
  if [[ -d "/snap/ollama" ]]; then
    OLLAMA_DESC="snap"
    ok "Ollama detected on :11434 (snap-managed) — ARIA unit won't start its own."
  else
    OLLAMA_DESC="other"
    ok "Ollama detected on :11434 — using After=network-online.target only."
  fi
  OLLAMA_AFTER="network-online.target"
elif systemctl --user list-unit-files 2>/dev/null | grep -q '^ollama.service'; then
  OLLAMA_AFTER="ollama.service network-online.target"
  OLLAMA_DESC="systemd user"
  ok "Ollama detected as a systemd user service — adding After=ollama.service."
elif systemctl list-unit-files 2>/dev/null | grep -q '^ollama.service'; then
  OLLAMA_AFTER="network-online.target"
  OLLAMA_DESC="systemd system"
  ok "Ollama detected as a systemd system service — ARIA will start after network."
  note "(System-level Ollama can't be in the user unit's After=; OK in practice.)"
else
  OLLAMA_AFTER="network-online.target"
  OLLAMA_DESC="not found"
  warn "Ollama not detected anywhere. ARIA will start, but model calls will fail"
  warn "until Ollama is reachable on \$OLLAMA_BASE_URL."
fi

# Existing units
EXISTING=()
for f in aria-backend.service aria.target; do
  [[ -f "$USER_UNIT_DIR/$f" ]] && EXISTING+=("$f")
done
if [[ ${#EXISTING[@]} -gt 0 ]]; then
  warn "Existing units will be backed up: ${EXISTING[*]}"
fi

# Frontend dist state
DIST_DIR="$ARIA_ROOT/frontend/dist"
HAS_DIST=0
if [[ -f "$DIST_DIR/index.html" ]]; then
  HAS_DIST=1
  ok "Frontend dist is present at $DIST_DIR"
else
  if [[ $DO_BUILD -eq 1 ]]; then
    note "Frontend dist missing — will be built (--no-build to skip)."
  else
    warn "Frontend dist missing and --no-build set; daemon will return 404 on '/'"
  fi
fi

echo

# ─── Phase 2: plan ────────────────────────────────────────────────────
step "Phase 2 — Plan changes"
PLAN=()
PLAN+=("Backup existing units → $BACKUP_DIR  (if any)")
if [[ $DO_BUILD -eq 1 && $HAS_DIST -eq 0 ]]; then
  if [[ $DO_NPM_INSTALL -eq 1 ]]; then
    PLAN+=("cd $ARIA_ROOT/frontend && npm install")
  fi
  PLAN+=("cd $ARIA_ROOT/frontend && npm run build")
elif [[ $DO_BUILD -eq 1 && $HAS_DIST -eq 1 ]]; then
  PLAN+=("Skipping frontend build — dist already present (use --no-build to keep)")
fi
PLAN+=("Generate aria.target")
PLAN+=("Generate aria-backend.service  (After=${OLLAMA_AFTER})")
PLAN+=("systemctl --user daemon-reload")
PLAN+=("systemctl --user enable aria.target aria-backend.service")

for p in "${PLAN[@]}"; do prefix "$p"; done
echo

# ─── Stop here if dry-run ─────────────────────────────────────────────
if [[ $DRY_RUN -eq 1 ]]; then
  step "Dry-run complete"
  ok "No files were modified."
  echo
  echo "  Re-run with ${C_BOLD}--apply${C_RESET} to commit."
  echo
  exit 0
fi

# ─── Phase 3: apply ──────────────────────────────────────────────────
step "Phase 3 — Apply"
mkdir -p "$BACKUP_DIR"
ok "Backup dir: $BACKUP_DIR"

backup_one() {
  local f="$1"
  [[ -e "$f" ]] || return 0
  cp -a "$f" "$BACKUP_DIR/" 2>/dev/null || true
}

backup_one "$USER_UNIT_DIR/aria-backend.service"
backup_one "$USER_UNIT_DIR/aria.target"
[[ -d "$USER_UNIT_DIR/aria-backend.service.d" ]] && \
  cp -a "$USER_UNIT_DIR/aria-backend.service.d" "$BACKUP_DIR/" 2>/dev/null || true

# ─── Build frontend if requested ──────────────────────────────────────
if [[ $DO_BUILD -eq 1 && $HAS_DIST -eq 0 ]]; then
  step "Phase 3a — Build frontend"
  if ! command -v npm >/dev/null 2>&1; then
    err "npm not found — install Node.js or pass --no-build."
    exit 1
  fi
  if [[ $DO_NPM_INSTALL -eq 1 ]]; then
    ( cd "$ARIA_ROOT/frontend" && npm install )
    ok "npm install"
  fi
  ( cd "$ARIA_ROOT/frontend" && npm run build )
  if [[ ! -f "$DIST_DIR/index.html" ]]; then
    err "Build did not produce $DIST_DIR/index.html"
    exit 1
  fi
  ok "frontend built at $DIST_DIR"
fi

# ─── Generate aria.target ─────────────────────────────────────────────
cat > "$USER_UNIT_DIR/aria.target" <<EOF
[Unit]
Description=ARIA — voice-first AI assistant
Requires=default.target anion.target
After=default.target anion.target

[Install]
WantedBy=default.target
EOF
ok "wrote aria.target"

# ─── Generate aria-backend.service ────────────────────────────────────
cat > "$USER_UNIT_DIR/aria-backend.service" <<EOF
[Unit]
Description=ARIA backend (FastAPI + WebSocket voice loop + static frontend)
After=${OLLAMA_AFTER}
PartOf=aria.target
# Crash-loop guard (these belong in [Unit], not [Service], since systemd v229)
StartLimitIntervalSec=300
StartLimitBurst=10

[Service]
Type=simple
WorkingDirectory=${ARIA_ROOT}
ExecStart=${ARIA_VENV_PY} ${ARIA_ROOT}/server.py
Restart=always
RestartSec=3
# unbuffered stdout so journalctl shows logs in real time
Environment=PYTHONUNBUFFERED=1
# Make sure the .env in ARIA_ROOT is picked up by python-dotenv
Environment=ARIA_ROOT=${ARIA_ROOT}
# StandardOutput / StandardError default to journal — explicit for clarity
StandardOutput=journal
StandardError=journal
# Soft hardening (this is a user unit; no system-wide containment)
NoNewPrivileges=true
ProtectSystem=full

[Install]
WantedBy=aria.target
EOF
ok "wrote aria-backend.service"

# ─── Reload + enable ──────────────────────────────────────────────────
step "Phase 4 — Reload & enable"
systemctl --user daemon-reload
ok "daemon-reload"

systemctl --user enable aria.target aria-backend.service >/dev/null 2>&1 || true
ok "enabled aria.target and aria-backend.service"

# ─── Final summary ────────────────────────────────────────────────────
echo
step "Done"
ok "Units installed under $USER_UNIT_DIR"
ok "Backup of replaced files: $BACKUP_DIR"
ok "Ollama dependency mode: $OLLAMA_DESC"
echo
echo -e "  Start ARIA now:"
echo -e "    ${C_BOLD}systemctl --user start aria.target${C_RESET}"
echo
echo -e "  Inspect / follow logs:"
echo -e "    ${C_BOLD}systemctl --user status aria-backend${C_RESET}"
echo -e "    ${C_BOLD}journalctl --user -u aria-backend -f${C_RESET}"
echo
echo -e "  Open the UI:"
echo -e "    ${C_BOLD}http://127.0.0.1:8340${C_RESET}        (one process, one URL)"
echo
echo -e "  Probe Ollama via ARIA:"
echo -e "    ${C_BOLD}curl -s http://127.0.0.1:8340/api/health/ollama | jq${C_RESET}"
echo
if [[ "$LINGER_VAL" != "yes" ]]; then
  echo -e "  ${C_YELLOW}For ARIA to start at boot (before login)${C_RESET}, also run once:"
  echo -e "    ${C_BOLD}sudo loginctl enable-linger \$USER${C_RESET}"
  echo
fi
echo -e "  Uninstall:"
echo -e "    ${C_BOLD}$SCRIPT_DIR/uninstall_systemd.sh --apply${C_RESET}"
echo
