#!/bin/sh
# uninstall.sh — remove the ytm-cli app (keeps your data: profile, settings, logs).
# Usage: ./uninstall.sh [--purge]
#   --purge  also delete ~/.config/ytm and ~/.cache/ytm (signed-in profile, settings, logs)
set -eu

cd "$(dirname "$0")"

say()  { printf '\033[1;32m==>\033[0m %s\n' "$*"; }
info() { printf '    %s\n' "$*"; }

purge=false
for arg in "$@"; do
  case "$arg" in
    --purge) purge=true ;;
    -h|--help)
      echo "usage: ./uninstall.sh [--purge]"
      echo "  --purge  also delete ~/.config/ytm and ~/.cache/ytm"
      exit 0 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done

# --- stop the daemon --------------------------------------------------------
say "stopping ym daemon"
if command -v ym >/dev/null 2>&1; then
  ym quit 2>/dev/null || true
  info "daemon stopped (or was not running)"
elif [ -x .venv/bin/ym ]; then
  .venv/bin/ym quit 2>/dev/null || true
  info "daemon stopped (or was not running)"
else
  info "ym not found — skipping daemon stop"
fi

# --- remove symlink ---------------------------------------------------------
say "removing $HOME/.local/bin/ym"
rm -f "$HOME/.local/bin/ym"

# --- uninstall package ------------------------------------------------------
if [ -x .venv/bin/pip ]; then
  say "uninstalling ytm-cli from .venv"
  .venv/bin/pip uninstall -y ytm-cli >/dev/null 2>&1 || info "not installed"
  info ".venv kept — delete it with: rm -rf .venv"
else
  info "no .venv found — nothing to uninstall"
fi

# --- user data --------------------------------------------------------------
if $purge; then
  say "purging user data"
  rm -rf "$HOME/.config/ytm" "$HOME/.cache/ytm"
  info "deleted ~/.config/ytm and ~/.cache/ytm (profile, settings, logs)"
else
  say "keeping user data (reinstall stays signed in)"
  info "~/.config/ytm   profile, settings"
  info "~/.cache/ytm    logs"
  info "remove it all later with: ./uninstall.sh --purge"
fi

# --- playwright browsers (shared — left alone) ------------------------------
info "~/.cache/ms-playwright kept (shared with other Playwright projects)"

say "uninstalled"
