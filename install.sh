#!/bin/sh
# install.sh — set up ytm-cli: venv, package, Chromium, ~/.local/bin/ym symlink.
# Works on Ubuntu/Debian and macOS. Run from anywhere: ./install.sh
set -eu

cd "$(dirname "$0")"

os="$(uname -s)"

say()  { printf '\033[1;32m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33mwarn:\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31merror:\033[0m %s\n' "$*" >&2; exit 1; }

# --- preflight --------------------------------------------------------------
command -v python3 >/dev/null 2>&1 || die \
  "python3 not found — Ubuntu: sudo apt install python3 python3-venv · macOS: brew install python"

python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' || die \
  "Python 3.10+ required (found $(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])'))"

# --- venv -------------------------------------------------------------------
if [ ! -x .venv/bin/python ]; then
  say "creating .venv"
  python3 -m venv .venv
else
  say "reusing existing .venv"
fi

# --- package ----------------------------------------------------------------
say "installing ytm-cli (editable)"
.venv/bin/pip install --quiet --upgrade pip
.venv/bin/pip install --quiet -e .

# --- browser ----------------------------------------------------------------
say "installing Playwright Chromium"
.venv/bin/playwright install chromium

if [ "$os" = "Linux" ]; then
  say "installing Chromium system dependencies (needs root)"
  if [ "$(id -u)" -eq 0 ]; then
    .venv/bin/playwright install-deps chromium || \
      warn "install-deps failed — run manually: .venv/bin/playwright install-deps chromium"
  elif command -v sudo >/dev/null 2>&1; then
    sudo -v && sudo .venv/bin/playwright install-deps chromium || \
      warn "install-deps failed — run manually: sudo .venv/bin/playwright install-deps chromium"
  else
    warn "sudo not available — run: .venv/bin/playwright install-deps chromium"
  fi
else
  say "macOS: skipping install-deps (not needed)"
fi

# --- symlink ----------------------------------------------------------------
bindir="$HOME/.local/bin"
say "linking ym -> $bindir/ym"
mkdir -p "$bindir"
ln -sf "$(pwd)/.venv/bin/ym" "$bindir/ym"

# --- PATH -------------------------------------------------------------------
case ":$PATH:" in
  *":$bindir:"*) ;;
  *)
    shell_name="$(basename "${SHELL:-/bin/sh}")"
    case "$shell_name" in
      zsh)  rcfile="$HOME/.zshrc" ;;
      bash) rcfile="$HOME/.bashrc" ;;
      *)    rcfile="$HOME/.profile" ;;
    esac
    warn "$bindir is not in your PATH — add this line to $rcfile:"
    printf '        export PATH="%s:$PATH"\n' "$bindir"
    ;;
esac

# --- done -------------------------------------------------------------------
say "installed"
if "$bindir/ym" --help >/dev/null 2>&1; then
  echo "    next steps:"
  echo "      ym status          # first run stays headless (no window)"
  echo "      ym play daft punk"
else
  echo "    run: $bindir/ym --help"
fi
if [ "$os" = "Darwin" ]; then
  echo "    note: 'ym login' copies the session from your default browser —"
  echo "          allow the Keychain prompt; if it reports Full Disk Access,"
  echo "          enable it for your terminal (System Settings → Privacy)"
fi
