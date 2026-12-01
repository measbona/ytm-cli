"""Socket client for the ytm daemon, with automatic daemon startup."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time

from .protocol import encode, log_path, socket_path


class DaemonError(RuntimeError):
    """The daemon reported an error, or could not be reached."""

    def __init__(self, message: str, code: str | None = None):
        super().__init__(message)
        self.code = code


def _connect(timeout: float) -> socket.socket:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    s.connect(socket_path())
    return s


def _exchange(payload: dict, timeout: float) -> dict:
    with _connect(timeout) as s:
        s.sendall(encode(payload))
        buf = b""
        while b"\n" not in buf:
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
    if not buf:
        raise DaemonError("daemon closed the connection without a reply")
    return json.loads(buf.split(b"\n", 1)[0])


def _spawn_daemon() -> None:
    with open(log_path(), "a") as logf:
        subprocess.Popen(
            [sys.executable, "-m", "ytm.daemon"],
            stdin=subprocess.DEVNULL,
            stdout=logf,
            stderr=logf,
            start_new_session=True,
            cwd=os.path.expanduser("~"),
            env=os.environ.copy(),
        )


def _try_ping(timeout: float = 2.0) -> bool:
    try:
        resp = _exchange({"cmd": "ping"}, timeout=timeout)
        return bool(resp.get("ok"))
    except (OSError, DaemonError, ValueError):
        return False


def ensure_daemon(wait: float = 40.0) -> None:
    """Make sure the daemon is running, spawning it if necessary."""
    if _try_ping():
        return
    _spawn_daemon()
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        if _try_ping():
            return
        time.sleep(0.3)
    raise DaemonError(f"daemon did not start — see {log_path()}")


def request(cmd: str, *, timeout: float = 30.0, autostart: bool = True, **fields) -> dict:
    """Send one command to the daemon and return its `data` payload."""
    payload = {"cmd": cmd, **fields}
    try:
        resp = _exchange(payload, timeout)
    except (FileNotFoundError, ConnectionRefusedError):
        if not autostart:
            raise DaemonError("daemon is not running")
        ensure_daemon(wait=min(timeout, 40.0))
        resp = _exchange(payload, timeout)
    if not resp.get("ok"):
        raise DaemonError(
            resp.get("message") or resp.get("error") or "unknown daemon error",
            code=resp.get("error"),
        )
    return resp.get("data") or {}
