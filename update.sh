#!/bin/sh
# update.sh — fetch the latest ytm-cli and refresh the install.
# Guards: must be a git checkout with a clean tree (zip installs: re-download
# and run ./install.sh instead).  Installs before restarting the daemon, so a
# failed install leaves the old daemon serving.
set -eu

cd "$(dirname "$0")"

say()  { printf '\033[1;32m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33mwarn:\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31merror:\033[0m %s\n' "$*" >&2; exit 1; }

# --- guards -------------------------------------------------------------------
[ -d .git ] || die \
  "not a git checkout — re-download ytm-cli and run ./install.sh"

[ -z "$(git status --porcelain)" ] || die \
  "local changes present — commit or stash them first (git status)"

# --- pull ---------------------------------------------------------------------
before="$(git rev-parse --short HEAD)"
git pull --ff-only
after="$(git rev-parse --short HEAD)"

if [ "$before" = "$after" ]; then
  say "already up to date ($after)"
else
  say "updated $before -> $after"
fi

# --- install ------------------------------------------------------------------
./install.sh

# --- restart the daemon --------------------------------------------------------
# The daemon keeps running the OLD code until it restarts; any later `ym`
# command would talk to it, so quit it now (harmless if it isn't running).
# If install.sh failed above, we never got here and the old daemon survives.
if command -v ym >/dev/null 2>&1 && ym quit >/dev/null 2>&1; then
  say "old daemon stopped — it restarts with the new code on your next command"
else
  say "daemon will pick up the new code on its next start"
fi

say "done — run: ym"
