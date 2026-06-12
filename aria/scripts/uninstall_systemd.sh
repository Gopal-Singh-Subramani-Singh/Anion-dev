#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════════════════
#  uninstall_systemd.sh — ARIA systemd user-unit remover
#
#  Stops the daemon, disables it, backs up the unit files, and removes
#  them. Default mode is DRY-RUN.
# ═══════════════════════════════════════════════════════════════════════
set -euo pipefail

USER_UNIT_DIR="$HOME/.config/systemd/user"
BACKUP_DIR="$USER_UNIT_DIR/_aria_backup_$(date +%Y%m%d_%H%M%S)"

DRY_RUN=1

print_usage() {
  cat <<USAGE
ARIA systemd uninstaller

Usage: $(basename "$0") [--dry-run | --apply]

  --dry-run   (default) Show the changes that would be made.
  --apply     Actually stop/disable/remove the units.
  -h, --help  Show this help.

This does NOT touch ARIA's data (database, vault, .env). It only removes
the systemd unit files. Run install_systemd.sh again to bring it back.

USAGE
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run) DRY_RUN=1 ;;
    --apply)   DRY_RUN=0 ;;
    -h|--help) print_usage; exit 0 ;;
    *) echo "Unknown arg: $1"; print_usage; exit 2 ;;
  esac
  shift
done

C_RESET="\033[0m"; C_DIM="\033[2m"; C_BOLD="\033[1m"
C_GREEN="\033[32m"; C_YELLOW="\033[33m"; C_RED="\033[31m"; C_BLUE="\033[36m"
[[ -t 1 ]] || { C_RESET=""; C_DIM=""; C_BOLD=""; C_GREEN=""; C_YELLOW=""; C_RED=""; C_BLUE=""; }

step() { echo -e "${C_BOLD}${C_BLUE}▸${C_RESET} ${C_BOLD}$*${C_RESET}"; }
ok()   { echo -e "  ${C_GREEN}✓${C_RESET} $*"; }
warn() { echo -e "  ${C_YELLOW}!${C_RESET} $*"; }
note() { echo -e "  ${C_DIM}·${C_RESET} ${C_DIM}$*${C_RESET}"; }
prefix(){ if [[ $DRY_RUN -eq 1 ]]; then echo -e "  ${C_DIM}[dry]${C_RESET} $*"; else echo -e "  ${C_GREEN}[do]${C_RESET}  $*"; fi; }

if [[ $DRY_RUN -eq 1 ]]; then
  echo -e "${C_DIM}╭─────────────────────────────────────────────────────╮${C_RESET}"
  echo -e "${C_DIM}│${C_RESET}  ${C_BOLD}DRY-RUN MODE${C_RESET} — no files will be modified.       ${C_DIM}│${C_RESET}"
  echo -e "${C_DIM}│${C_RESET}  Re-run with ${C_BOLD}--apply${C_RESET} to commit the changes.      ${C_DIM}│${C_RESET}"
  echo -e "${C_DIM}╰─────────────────────────────────────────────────────╯${C_RESET}"
  echo
fi

step "Phase 1 — Plan"
TARGETS=(
  "aria-backend.service"
  "aria.target"
)
ANY_FOUND=0
for t in "${TARGETS[@]}"; do
  if [[ -f "$USER_UNIT_DIR/$t" ]]; then
    ANY_FOUND=1
    prefix "stop + disable + remove $t"
  else
    note "$t not present (already removed?)"
  fi
done
if [[ -d "$USER_UNIT_DIR/aria-backend.service.d" ]]; then
  ANY_FOUND=1
  prefix "remove drop-in dir aria-backend.service.d/"
fi
if [[ $ANY_FOUND -eq 0 ]]; then
  ok "Nothing to remove. ARIA is not installed via systemd."
  exit 0
fi
prefix "systemctl --user daemon-reload"
echo

if [[ $DRY_RUN -eq 1 ]]; then
  step "Dry-run complete"
  echo "  Re-run with ${C_BOLD}--apply${C_RESET} to commit."
  exit 0
fi

# ─── Apply ───────────────────────────────────────────────────────────
step "Phase 2 — Apply"

mkdir -p "$BACKUP_DIR"
ok "Backup dir: $BACKUP_DIR"

# Stop + disable individually so a failure on one doesn't abort the rest.
for t in "${TARGETS[@]}"; do
  if [[ -f "$USER_UNIT_DIR/$t" ]]; then
    systemctl --user stop "$t" >/dev/null 2>&1 || true
    systemctl --user disable "$t" >/dev/null 2>&1 || true
    cp -a "$USER_UNIT_DIR/$t" "$BACKUP_DIR/" 2>/dev/null || true
    rm -f "$USER_UNIT_DIR/$t"
    ok "removed $t"
  fi
done

if [[ -d "$USER_UNIT_DIR/aria-backend.service.d" ]]; then
  cp -a "$USER_UNIT_DIR/aria-backend.service.d" "$BACKUP_DIR/" 2>/dev/null || true
  rm -rf "$USER_UNIT_DIR/aria-backend.service.d"
  ok "removed aria-backend.service.d/"
fi

systemctl --user daemon-reload
ok "daemon-reload"

echo
step "Done"
ok "ARIA's systemd units removed."
ok "Backup of removed files: $BACKUP_DIR"
echo
echo -e "  ARIA's data was NOT touched:"
echo -e "    ${C_BOLD}data/aria.sqlite${C_RESET}, ${C_BOLD}vault/${C_RESET}, ${C_BOLD}.env${C_RESET} are intact."
echo
echo -e "  Reinstall with: ${C_BOLD}$(dirname "$(readlink -f "$0")")/install_systemd.sh --apply${C_RESET}"
echo
