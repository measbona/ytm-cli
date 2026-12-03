"""Port of ASCII Magic's lib/kit.js (MIT) — grid, palettes, noise, PRNG.

https://github.com/kailashsr38/ascii-magic-art/blob/main/lib/kit.js

Everything an art piece needs to draw into a Grid and turn it into
prompt_toolkit rows of (style, char) segments, where style is an inline
"fg:#rrggbb" ("" for blank / default-ink cells).
"""

from __future__ import annotations

import math

KEYS = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
TAU = math.tau


def clamp(v, a: float = 0.0, b: float = 1.0) -> float:
    return a if v < a else b if v > b else v


def js_round(v: float) -> int:
    """JS Math.round: halves round toward +inf."""
    return math.floor(v + 0.5)


# ── deterministic PRNG + noise ─────────────────────────────────────────


def rng(seed: int = 1):
    """Deterministic PRNG (mulberry32). Same seed, same art on every load."""
    a = seed & 0xFFFFFFFF

    def gen() -> float:
        nonlocal a
        a = (a + 0x6D2B79F5) & 0xFFFFFFFF
        t = a
        t = ((t ^ (t >> 15)) * (t | 1)) & 0xFFFFFFFF
        t = (t ^ ((t + ((t ^ (t >> 7)) * (t | 61)) & 0xFFFFFFFF) & 0xFFFFFFFF)) & 0xFFFFFFFF
        return ((t ^ (t >> 14)) & 0xFFFFFFFF) * 2.3283064365386963e-10

    return gen


def _hash2(x: int, y: int, s: int) -> float:
    h = (x * 374761393 + y * 668265263 + s * 2147483647) & 0xFFFFFFFF
    h = ((h ^ (h >> 13)) * 1274126177) & 0xFFFFFFFF
    h ^= h >> 16
    return h * 2.3283064365386963e-10


def noise2(x: float, y: float, seed: int = 0) -> float:
    """2D value noise in 0..1."""
    xi = math.floor(x)
    yi = math.floor(y)
    xf = x - xi
    yf = y - yi
    xf = xf * xf * (3 - 2 * xf)
    yf = yf * yf * (3 - 2 * yf)
    a = _hash2(xi, yi, seed)
    b = _hash2(xi + 1, yi, seed)
    c = _hash2(xi, yi + 1, seed)
    d = _hash2(xi + 1, yi + 1, seed)
    t0 = a + (b - a) * xf
    t1 = c + (d - c) * xf
    return t0 + (t1 - t0) * yf


def fbm(x: float, y: float, octaves: int = 4, seed: int = 0) -> float:
    """Fractal noise — a few octaves of noise2, in 0..1."""
    v = 0.0
    amp, f, norm = 0.5, 1.0, 0.0
    for i in range(octaves):
        v += amp * noise2(x * f, y * f, seed + i * 17)
        norm += amp
        amp *= 0.5
        f *= 2
    return v / norm


# ── colour ──────────────────────────────────────────────────────────────


def palette(hexes: list[str]) -> dict[str, str]:
    """Palette mapping KEYS chars ("0".."9","a".."z",…) to hex colours."""
    return {KEYS[i]: h for i, h in enumerate(hexes)}


def gradient(stops: list[str], n: int = 10) -> list[str]:
    """A gradient palette of n interpolated hex steps across colour stops."""

    def to_rgb(h: str) -> tuple[int, int, int]:
        return (int(h[1:3], 16), int(h[3:5], 16), int(h[5:7], 16))

    rgb = [to_rgb(h) for h in stops]
    out = []
    for i in range(n):
        t = (i / (n - 1)) * (len(rgb) - 1)
        j = min(len(rgb) - 2, int(t))
        f = t - j
        c = [round(rgb[j][k] + (rgb[j + 1][k] - rgb[j][k]) * f) for k in range(3)]
        out.append("#" + "".join(f"{v:02x}" for v in c))
    return out


# ── the grid ────────────────────────────────────────────────────────────


class Grid:
    """One character + one colour key per cell, with an optional z-buffer."""

    def __init__(self, cols: int, rows: int) -> None:
        self.cols = cols
        self.rows = rows
        self.ch: list[str] = [" "] * (cols * rows)
        self.co: list[str] = [" "] * (cols * rows)
        self.z: list[float] = [-math.inf] * (cols * rows)

    def clear(self, ch: str = " ", co: str = " ") -> "Grid":
        self.ch[:] = [ch] * (self.cols * self.rows)
        self.co[:] = [co] * (self.cols * self.rows)
        self.z[:] = [-math.inf] * (self.cols * self.rows)
        return self

    def inside(self, x: int, y: int) -> bool:
        return 0 <= x < self.cols and 0 <= y < self.rows

    def set(self, x, y, ch: str, co: str | None = None) -> None:
        x, y = math.floor(x), math.floor(y)
        if not self.inside(x, y):
            return
        i = x + y * self.cols
        self.ch[i] = ch
        if co is not None:
            self.co[i] = co

    def set_z(self, x, y, z: float, ch: str, co: str | None = None) -> None:
        """Depth-tested put: only draws when z is nearer (larger)."""
        x, y = math.floor(x), math.floor(y)
        if not self.inside(x, y):
            return
        i = x + y * self.cols
        if z <= self.z[i]:
            return
        self.z[i] = z
        self.ch[i] = ch
        if co is not None:
            self.co[i] = co

    def get(self, x, y) -> str:
        x, y = math.floor(x), math.floor(y)
        if not self.inside(x, y):
            return " "
        return self.ch[x + y * self.cols]

    def text(self, x, y, s: str, co: str | None = None) -> None:
        for i, c in enumerate(s):
            self.set(x + i, y, c, co)

    def block(self, x, y, s: str, co: str | None = None, solid: bool = False) -> None:
        for r, line in enumerate(s.split("\n")):
            for i, c in enumerate(line):
                if solid or c != " ":
                    self.set(x + i, y + r, c, co)

    def hline(self, x0: int, x1: int, y: int, ch: str = "─", co=None) -> None:
        for x in range(min(x0, x1), max(x0, x1) + 1):
            self.set(x, y, ch, co)

    def vline(self, x: int, y0: int, y1: int, ch: str = "│", co=None) -> None:
        for y in range(min(y0, y1), max(y0, y1) + 1):
            self.set(x, y, ch, co)

    def box(self, x: int, y: int, w: int, h: int, style: str = "light", co=None) -> None:
        s = {
            "light": "┌┐└┘─│",
            "heavy": "┏┓┗┛━┃",
            "double": "╔╗╚╝═║",
            "round": "╭╮╰╯─│",
            "ascii": "++++-|",
        }.get(style, style)
        self.hline(x + 1, x + w - 2, y, s[4], co)
        self.hline(x + 1, x + w - 2, y + h - 1, s[4], co)
        self.vline(x, y + 1, y + h - 2, s[5], co)
        self.vline(x + w - 1, y + 1, y + h - 2, s[5], co)
        self.set(x, y, s[0], co)
        self.set(x + w - 1, y, s[1], co)
        self.set(x, y + h - 1, s[2], co)
        self.set(x + w - 1, y + h - 1, s[3], co)

    def fill(self, x: int, y: int, w: int, h: int, ch: str = " ", co=None) -> None:
        for j in range(h):
            for i in range(w):
                self.set(x + i, y + j, ch, co)

    def line(self, x0: float, y0: float, x1: float, y1: float, ch="*", co=None) -> None:
        """Bresenham line (coords rounded first, like the original)."""
        x0, y0, x1, y1 = js_round(x0), js_round(y0), js_round(x1), js_round(y1)
        dx, dy = abs(x1 - x0), -abs(y1 - y0)
        sx = 1 if x0 < x1 else -1
        sy = 1 if y0 < y1 else -1
        err = dx + dy
        for _ in range(4000):
            self.set(x0, y0, ch(x0, y0) if callable(ch) else ch, co)
            if x0 == x1 and y0 == y1:
                break
            e2 = 2 * err
            if e2 >= dy:
                err += dy
                x0 += sx
            if e2 <= dx:
                err += dx
                y0 += sy

    def circle(self, cx: float, cy: float, r: float, ch: str = "o", co=None,
               aspect: float = 0.5) -> None:
        """Ellipse outline, corrected for tall cells when aspect=0.5."""
        n = max(12, math.ceil(r * 8))
        for i in range(n):
            a = (i / n) * TAU
            self.set(round(cx + math.cos(a) * r), round(cy + math.sin(a) * r * aspect), ch, co)

    def shade(self, fn) -> None:
        """Call fn(x, y, u, v) per cell; return [ch, co] to write, else falsy."""
        for y in range(self.rows):
            for x in range(self.cols):
                r = fn(x, y, x / (self.cols - 1), y / (self.rows - 1))
                if r:
                    self.set(x, y, r[0], r[1])

    def segments(self, pal: dict[str, str]) -> list[list[tuple[str, str]]]:
        """Coalesce the frame into prompt_toolkit rows of (style, text) runs."""
        out: list[list[tuple[str, str]]] = []
        for y in range(self.rows):
            row: list[tuple[str, str]] = []
            run: list[str] = []
            run_style: str | None = None
            base = y * self.cols
            for x in range(self.cols):
                ch = self.ch[base + x]
                co = self.co[base + x]
                st = "" if ch == " " or co not in pal else f"fg:{pal[co]}"
                if st == run_style:
                    run.append(ch)
                else:
                    if run_style is not None:
                        row.append((run_style, "".join(run)))
                    run = [ch]
                    run_style = st
            if run_style is not None:
                row.append((run_style, "".join(run)))
            out.append(row)
        return out
