"""Album art rendered as colored half-block characters.

Each character cell shows two vertical pixels using U+2584 (lower half block):
the foreground color paints the bottom pixel, the background paints the top.
Fetching happens in background threads; rendering is cached, so the UI never
blocks on network I/O.
"""

from __future__ import annotations

import io
import threading

import requests

BLOCK = "▄"  # lower half block

_cache: dict[tuple[str, int, int], list[list[tuple[str, str]]]] = {}
_inflight: set[tuple[str, int, int]] = set()
_lock = threading.Lock()


def _fetch(url: str) -> bytes | None:
    try:
        resp = requests.get(
            url,
            timeout=6,
            headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64)"},
        )
        if resp.status_code != 200 or len(resp.content) > 2_000_000:
            return None
        return resp.content
    except Exception:  # noqa: BLE001 — art is best effort
        return None


def _render(url: str, width: int, height: int) -> list[list[tuple[str, str]]] | None:
    data = _fetch(url)
    if not data:
        return None
    try:
        from PIL import Image

        img = Image.open(io.BytesIO(data)).convert("RGB")
        img = img.resize((width, height * 2), Image.LANCZOS)
        px = img.load()
    except Exception:  # noqa: BLE001 — corrupt/unsupported image
        return None

    lines: list[list[tuple[str, str]]] = []
    for y in range(height):
        row: list[tuple[str, str]] = []
        for x in range(width):
            tr, tg, tb = px[x, y * 2]
            br, bg, bb = px[x, y * 2 + 1]
            style = f"fg:#{br:02x}{bg:02x}{bb:02x} bg:#{tr:02x}{tg:02x}{tb:02x}"
            row.append((style, BLOCK))
        lines.append(row)
    return lines


def prefetch(url: str | None, width: int = 16, height: int = 8) -> None:
    """Start fetching/rendering in the background (no-op if already done/running)."""
    if not url or not url.startswith("http"):
        return
    key = (url, width, height)
    with _lock:
        if key in _cache or key in _inflight:
            return
        _inflight.add(key)

    def work() -> None:
        try:
            lines = _render(url, width, height)
            if lines is not None:
                with _lock:
                    _cache[key] = lines
        finally:
            with _lock:
                _inflight.discard(key)

    threading.Thread(target=work, daemon=True).start()


def get(url: str | None, width: int = 16, height: int = 8) -> list[list[tuple[str, str]]] | None:
    """Non-blocking lookup — returns None until the background render is ready."""
    if not url or not url.startswith("http"):
        return None
    with _lock:
        return _cache.get((url, width, height))


def clear() -> None:
    with _lock:
        _cache.clear()
