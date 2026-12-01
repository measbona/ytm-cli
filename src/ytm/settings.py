"""Persistent panel settings — survive `ym quit` across sessions.

Stored as JSON at ~/.config/ytm/config.json:
  {"text": "YTM", "art_size": "small"}
"""

from __future__ import annotations

import json

from .ascii_art import DEFAULT_WORD, ZOOMS, clean_word
from .protocol import config_dir

DEFAULTS = {"text": DEFAULT_WORD, "art_size": "small"}


def _path():
    return config_dir() / "config.json"


def load() -> dict:
    cfg = dict(DEFAULTS)
    try:
        data = json.loads(_path().read_text())
        if not isinstance(data, dict):
            return cfg
    except (OSError, ValueError):
        return cfg
    text = clean_word(str(data.get("text") or ""))
    if text:
        cfg["text"] = text
    size = data.get("art_size")
    if size in ZOOMS:
        cfg["art_size"] = size
    return cfg


def save(cfg: dict) -> dict:
    """Persist the settings we know about; returns the sanitised dict."""
    out = {
        "text": clean_word(str(cfg.get("text") or "")),
        "art_size": cfg.get("art_size")
        if cfg.get("art_size") in ZOOMS
        else DEFAULTS["art_size"],
    }
    try:
        _path().write_text(json.dumps(out, indent=2) + "\n")
    except OSError:
        pass
    return out
