"""Persistent settings — survive `ym quit` across sessions.

Stored as JSON at ~/.config/ytm/config.json:
  {"text": "YTM", "art_size": "small", "art": "extruded-spin",
   "volume": 100, "transition": "volume"}

`volume` is written by the daemon (ym volume / panel -,+ keys) while the
others belong to the panel and CLI — so long-lived writers (the panel)
must go through `update()` with only their own keys, or they'd clobber
a volume change made meanwhile by another process.
"""

from __future__ import annotations

import json

from . import arts
from .ascii_art import DEFAULT_WORD, ZOOMS, clean_word
from .protocol import config_dir

DEFAULTS = {"text": DEFAULT_WORD, "art_size": "small", "art": arts.DEFAULT_ART,
            "volume": 100, "transition": "volume"}

# How auto mode moves between tracks: a volume fade (duck out, fade in),
# a hard cut with no transition, or — once it lands — a real crossfade.
TRANSITIONS = ("volume", "off")


def _path():
    return config_dir() / "config.json"


def _volume(v) -> int:
    try:
        n = int(float(v))
    except (TypeError, ValueError):
        return DEFAULTS["volume"]
    return n if 0 <= n <= 100 else DEFAULTS["volume"]


def _transition(v) -> str:
    return v if v in TRANSITIONS else DEFAULTS["transition"]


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
    art = data.get("art")
    if art in arts.SLUGS:
        cfg["art"] = art
    if "volume" in data:
        cfg["volume"] = _volume(data["volume"])
    if "transition" in data:
        cfg["transition"] = _transition(data["transition"])
    return cfg


def save(cfg: dict) -> dict:
    """Persist the settings we know about; returns the sanitised dict."""
    out = {
        "text": clean_word(str(cfg.get("text") or "")),
        "art_size": cfg.get("art_size")
        if cfg.get("art_size") in ZOOMS
        else DEFAULTS["art_size"],
        "art": cfg.get("art")
        if cfg.get("art") in arts.SLUGS
        else DEFAULTS["art"],
        "volume": _volume(cfg.get("volume")),
        "transition": _transition(cfg.get("transition")),
    }
    try:
        _path().write_text(json.dumps(out, indent=2) + "\n")
    except OSError:
        pass
    return out


def update(**changes) -> dict:
    """Merge `changes` into the persisted config, reading it fresh first.

    Use this instead of load()+save() when the process holds an older copy —
    it keeps keys other processes changed (notably volume) intact.
    """
    cfg = load()
    cfg.update(changes)
    return save(cfg)
