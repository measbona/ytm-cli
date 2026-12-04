"""Update check: how far behind origin/main is this checkout?

The daemon runs `check_behind()` in the background (at startup and every
few hours) and publishes the count in its `status` reply — the panel shows
a label and `ym status` prints a line when it's > 0.  Applying the update
is still a human step: `./update.sh`.

Every failure mode is normal and returns None (no label, no noise): a zip
install has no .git, offline machines can't fetch, and a passphrase-protected
SSH key must never hang the daemon (BatchMode + a hard timeout).
"""

from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path

log = logging.getLogger("ymd.update")

CHECK_INTERVAL = 6 * 60 * 60  # seconds between re-checks
_TIMEOUT = 15  # seconds per git call — a hung fetch must not stall us


def repo_root() -> Path | None:
    """The git checkout this install came from, or None (zip install)."""
    # Editable install: ytm/__file__ lives at <repo>/src/ytm/update.py, so
    # walking up finds the checkout.  A non-editable install lands in
    # site-packages and finds nothing.
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / ".git").exists():  # dir, or a worktree's .git file
            return parent
    return None


def _git(args: list[str], root: Path) -> subprocess.CompletedProcess:
    # Never prompt (a passphrase question would hang the daemon), never
    # wait on a dead network forever.
    env = dict(
        os.environ,
        GIT_TERMINAL_PROMPT="0",
        GIT_SSH_COMMAND="ssh -oBatchMode=yes -oConnectTimeout=5",
    )
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        timeout=_TIMEOUT,
        env=env,
    )


def check_behind(root: Path | None = None) -> int | None:
    """Commits this checkout is behind origin/main; None if unknown.

    Uses a real fetch (not just ls-remote) so the count is exact: local
    unpushed commits don't count as "behind", only commits we lack.
    `root` defaults to the checkout this install came from (tests pass one).
    """
    root = root or repo_root()
    if root is None:
        return None
    try:
        fetched = _git(["fetch", "--quiet", "origin"], root)
        if fetched.returncode != 0:
            log.debug("update check: fetch failed: %s", fetched.stderr.strip())
            return None
        counted = _git(["rev-list", "--count", "HEAD..origin/main"], root)
        if counted.returncode != 0:
            log.debug("update check: rev-list failed: %s", counted.stderr.strip())
            return None
        return max(0, int(counted.stdout.strip()))
    except (subprocess.TimeoutExpired, OSError, ValueError) as e:
        log.debug("update check: %s", e)
        return None
