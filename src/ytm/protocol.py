"""Shared helpers: filesystem locations, socket framing, small formatters."""

from __future__ import annotations

import json
import os
import pathlib


def config_dir() -> pathlib.Path:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(pathlib.Path.home(), ".config")
    p = pathlib.Path(base) / "ytm"
    p.mkdir(parents=True, exist_ok=True)
    return p


def profile_dir() -> pathlib.Path:
    """Chromium persistent profile (keeps you logged into YouTube Music)."""
    return config_dir() / "profile"


def cache_dir() -> pathlib.Path:
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(pathlib.Path.home(), ".cache")
    p = pathlib.Path(base) / "ytm"
    p.mkdir(parents=True, exist_ok=True)
    return p


def socket_path() -> str:
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime:
        d = pathlib.Path(runtime) / "ytm"
        d.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(d, 0o700)
        except OSError:
            pass
        return str(d / "ymd.sock")
    return str(cache_dir() / "ymd.sock")


def log_path() -> pathlib.Path:
    return cache_dir() / "ymd.log"


def encode(msg: dict) -> bytes:
    """One JSON message per line."""
    return (json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8")


def fmt_time(seconds) -> str:
    try:
        s = int(float(seconds or 0))
    except (TypeError, ValueError):
        s = 0
    if s < 0:
        s = 0
    return f"{s // 60}:{s % 60:02d}"
