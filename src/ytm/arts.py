"""Selectable ASCII-art animations for the panel's art view.

Ten pieces: the default extruded word spin plus nine animations ported from
ASCII Magic (MIT) by Kailash:
https://github.com/kailashsr38/ascii-magic-art

Every piece exposes factory(cols, rows, word, zoom) -> draw(t) -> rows, so
expensive statics (noise fields, sprite masks, orbit tables) are built once
per terminal size instead of on every frame.  A piece that renders text
(art.text) receives the user's `ym set text` word; the rest ignore it.
"""

from __future__ import annotations

import math
from typing import Callable, NamedTuple

from . import ascii_art
from .artkit import (
    KEYS,
    TAU,
    Grid,
    clamp,
    fbm,
    gradient,
    js_round,
    noise2,
    palette,
    rng,
)

DEFAULT_ART = "extruded-spin"


class Art(NamedTuple):
    slug: str
    name: str
    text: bool  # True when the piece renders the customizable word
    factory: Callable[[int, int, str, float], Callable[[float], list]] | None
    # None = the built-in extruded word spin (renders via ascii_art.render)


class _Pal:
    """Collects named colour groups the way each piece's JS builds them."""

    def __init__(self) -> None:
        self.hexes: list[str] = []
        self.idx: dict[str, int] = {}

    def add(self, name: str, colors: list[str]) -> None:
        self.idx[name] = len(self.hexes)
        self.hexes.extend(colors)

    def k(self, name: str, i: int = 0) -> str:
        return KEYS[self.idx[name] + i]

    def build(self) -> dict[str, str]:
        return palette(self.hexes)


def _fit(cols: int, rows: int, dcols: int, drows: int, zoom: float) -> float:
    """Scale factor: piece design size → this panel, times the art_size zoom."""
    return clamp(min(cols / dcols, rows / drows) * zoom, 0.25, 1.6)


# ── 1. kinetic-word-slam ────────────────────────────────────────────────
# Big words zoom in from the camera and slam into place with a screen shake
# and a burst of dust.  Text-bearing: the word is slammed one chunk at a time.


def _kinetic_factory(cols: int, rows: int, word: str, zoom: float):
    g = Grid(cols, rows)
    pal = palette([
        "#ffffff", "#ffd166", "#ff5a5f", "#7ee787", "#79c0ff",
        "#8b949e", "#3a3f4a", "#d2a8ff", "#202530",
    ])
    colors = ["0", "1", "2", "4", "3", "7"]
    chunks = [word[i:i + 4] for i in range(0, len(word), 4)] or [word]
    seq = [(c, colors[i % len(colors)]) for i, c in enumerate(chunks)]
    masks = []
    for w, _co in seq:
        mw, mh, cells = ascii_art._text_mask(w)
        masks.append((mw, mh, cells))
    n = len(seq)
    beat = 1.05
    r = rng(8)
    dust = [(r() * 2 - 1, r() * 0.6 + 0.2, r()) for _ in range(40)]

    def fit_of(m, cap: float = 2.6) -> float:
        mw, mh, _cells = m
        base = min((cols - 6) / (mw * 3), (rows - 6) / (mh * 1.5), cap)
        return max(0.25, base * zoom)

    def draw_mask(m, scale: float, cx: float, cy: float, ch: str, co: str):
        mw, mh, cells = m
        cw = scale * 3
        chh = scale * 1.5
        w = mw * cw
        h = mh * chh
        x0 = math.floor(cx - w / 2)
        y0 = math.floor(cy - h / 2)
        xa, xb = max(0, x0), min(cols - 1, math.floor(x0 + w))
        ya, yb = max(0, y0), min(rows - 1, math.floor(y0 + h))
        for y in range(ya, yb + 1):
            for x in range(xa, xb + 1):
                key = (math.floor((x - x0) / cw), math.floor((y - y0) / chh))
                if key in cells:
                    g.set(x, y, ch, co)
        return x0, y0, w, h

    def draw(t: float):
        g.clear()
        cyc = t % (beat * n)
        i = min(n - 1, math.floor(cyc / beat))
        lt = cyc - i * beat
        co = seq[i][1]
        m = masks[i]
        prev = masks[(i + n - 1) % n]
        in_t = 0.22
        fit = fit_of(m)
        shake_x = shake_y = 0
        if lt > in_t:
            d = lt - in_t
            a = math.exp(-d * 9) * 3
            shake_x = js_round(math.sin(d * 70) * a)
            shake_y = js_round(math.cos(d * 55) * a * 0.5)
        cx = cols / 2 + shake_x
        cy = rows / 2 + shake_y
        if lt < in_t:
            # speed lines while the word flies in
            for k in range(36):
                a = (k / 36) * math.pi * 2 + i
                r0 = 8 + (1 - lt / in_t) * 30
                rr = r0
                while rr < r0 + 8:
                    g.set(cols / 2 + math.cos(a) * rr * 2,
                          rows / 2 + math.sin(a) * rr * 0.9, "·", "5")
                    rr += 1
            # the previous word shrinks away behind
            ps = max(0.2, fit_of(prev, 2.6) * (1 - lt / in_t))
            draw_mask(prev, ps, cols / 2, rows / 2, "▒", "6")
        e = lt / in_t if lt < in_t else 1.0
        scale = fit * (1 + (1 - e) ** 2 * 5)
        if lt >= in_t:
            draw_mask(m, fit, cx + 1, cy + 1, "▓", "8")
        box = draw_mask(m, scale, cx, cy, "▓" if lt < in_t else "█", co)
        # dust burst from the base on impact
        if in_t < lt < in_t + 0.7:
            d = lt - in_t
            base = box[1] + box[3]
            for vx, vy, sp in dust:
                x = cols / 2 + vx * (box[2] / 2 + d * 50 * (0.5 + sp))
                y = base - vy * d * 30 + d * d * 30
                if y < base + 1:
                    g.set(x, y, "▒" if d < 0.3 else "░", "5")
        # beat ticker at the bottom
        for k in range(n):
            g.text(math.floor(cols / 2) - n * 2 + k * 4, rows - 1,
                   "■" if k == i else "□", co if k == i else "6")
        return g.segments(pal)

    return draw


# ── 2. orbiting-planets ─────────────────────────────────────────────────
# Seven lit planets sweep along tilted elliptical orbits around a boiling
# sun, inner worlds racing the outer ones.

_ORB = _Pal()
_ORB.add("bg", gradient(["#05061a", "#0e1542", "#1d2468", "#3a2c82", "#6c3c92"], 10))
_ORB.add("star", ["#8fa3ff", "#ffffff"])
_ORB.add("sun", gradient(["#9a2a07", "#e8590c", "#f99a1c", "#fcd34d", "#fff3c4"], 8))
_ORB.add("orbit", ["#2c3a78", "#4a60b4"])
_PL = [
    dict(a=10.5, r=2.0, e=0.2, c=["#3f3f46", "#71717a", "#a1a1aa", "#e4e4e7"]),
    dict(a=15, r=2.7, e=0.03, c=["#6b4a22", "#b98a4a", "#e2c48a", "#fbf0d2"]),
    dict(a=20.5, r=3.1, e=0.05, c=["#0b2a5a", "#1e5bb8", "#3fa34d", "#d6eeff"], earth=True),
    dict(a=26, r=2.4, e=0.12, c=["#5a1a0e", "#a8381c", "#dc6b3c", "#f8b48a"]),
    dict(a=34, r=5.0, e=0.05, c=["#5b3a1e", "#a0652e", "#d9a066", "#f6e2bd"], bands=True),
    dict(a=43, r=3.9, e=0.06, c=["#5e4b2a", "#a68b54", "#d8c08a", "#f6ebcc"], bands=True, ring=True),
    dict(a=50, r=3.3, e=0.04, c=["#123a5a", "#1a6a9a", "#4ab0d8", "#d0f4ff"]),
]
for _i, _p in enumerate(_PL):
    _ORB.add(f"p{_i}", _p["c"])
_ORB_PAL = _ORB.build()
_TILT = 0.62


def _kepler(m: float, e: float) -> float:
    e_ = m
    for _ in range(5):
        e_ -= (e_ - e * math.sin(e_) - m) / (1 - e * math.cos(e_))
    return e_


def _planets_factory(cols: int, rows: int, word: str, zoom: float):
    g = Grid(cols, rows)
    pal = _ORB_PAL
    s = _fit(cols, rows, 110, 38, zoom)
    cx, cy = cols / 2, rows / 2
    sun_r = 5.6 * s
    K = _ORB.k
    pl = [dict(p, a=p["a"] * s, r=p["r"] * s) for p in _PL]
    r = rng(11)
    stars = [(math.floor(r() * cols), math.floor(r() * rows), r() * TAU, r())
             for _ in range(130)]
    phase0 = [r() * TAU for _ in pl]
    # static background noise, computed once
    bgn = [fbm(x * 0.035, y * 0.08, 4, 3)
           for y in range(rows) for x in range(cols)]

    def draw_planet(p, i, px, py, lit_v, t):
        rad, ry = p["r"], p["r"] * 0.5
        k = f"p{i}"
        for y in range(math.floor(py - ry - 1), math.ceil(py + ry + 1) + 1):
            for x in range(math.floor(px - rad - 1), math.ceil(px + rad + 1) + 1):
                nx = (x + 0.5 - px) / rad
                ny = (y + 0.5 - py) / ry
                q = nx * nx + ny * ny
                if q > 1:
                    continue
                nz = math.sqrt(1 - q)
                lum = clamp(0.22 + 0.85 * (nx * lit_v[0] + ny * lit_v[1] + nz * lit_v[2]))
                idx = 0 if lum < 0.2 else 1 + min(2, math.floor(lum * 3))
                if p.get("bands") and idx > 0 and math.sin(ny * 7 + nx * 0.6) > 0.35:
                    idx = max(1, idx - 1)
                if p.get("earth") and idx > 0:
                    land = fbm(nx * 2.2 + t * 0.4 + i, ny * 2.2, 2) > 0.52
                    idx = 3 if lum > 0.85 else 2 if land else 1
                g.set(x, y, "█" if lum > 0.55 else "▓" if lum > 0.25 else "▒", K(k, idx))
        g.set(px, py, "█", K(k, 3))

    def ring(p, i, px, py, front):
        for st in range(120):
            a = (st / 120) * TAU
            if (math.sin(a) > 0) != front:
                continue
            for f in (1.55, 1.95, 2.35):
                rx = p["r"] * f
                g.set(px + math.cos(a) * rx, py + math.sin(a) * rx * 0.5 * 0.42,
                      "═" if f == 1.95 else "─", K(f"p{i}", 2 if f == 1.55 else 3))

    def draw(t: float):
        g.clear()
        # background nebula, sun glow, corona and surface
        for y in range(rows):
            for x in range(cols):
                dx = x + 0.5 - cx
                dy = (y + 0.5 - cy) * 2
                d = math.hypot(dx, dy)
                if d < sun_r:
                    boil = fbm(x * 0.32 + t * 0.7, y * 0.65 - t * 0.5, 3)
                    v = clamp(1.05 - (d / sun_r) * 0.55 + (boil - 0.5) * 0.9)
                    g.set(x, y, "█" if v > 0.45 else "▓", K("sun", min(7, math.floor(v * 8))))
                elif d < sun_r + 4.5 * s:
                    a = math.atan2(dy, dx)
                    c = (1 - (d - sun_r) / (4.5 * s)) * (0.55 + 0.6 * fbm(a * 2.5 + 10, t * 0.8, 2))
                    g.set(x, y, "▓" if c > 0.6 else "▒" if c > 0.35 else "░",
                          K("sun", min(4, math.floor(c * 5))))
                else:
                    glow = math.exp(-d / (16 * s))
                    v = clamp(bgn[y * cols + x] * 1.15 - 0.15 + glow * 0.6)
                    g.set(x, y, "▒" if v > 0.5 else "░", K("bg", min(9, math.floor(v * 10))))
        for sx, sy, ph, b in stars:
            if math.hypot(sx - cx, (sy - cy) * 2) < sun_r + 5 * s:
                continue
            tw = 0.5 + 0.5 * math.sin(t * (1 + b * 2) + ph)
            g.set(sx, sy, "+" if b > 0.85 and tw > 0.6 else "·" if tw > 0.5 else ".",
                  K("star", 1 if b > 0.6 and tw > 0.5 else 0))
        # orbits
        for p in pl:
            b = p["a"] * math.sqrt(1 - p["e"] * p["e"])
            n = max(4, round(p["a"] * 7))
            for st in range(n):
                e = (st / n) * TAU
                X = p["a"] * (math.cos(e) - p["e"])
                Z = b * math.sin(e)
                x = cx + X
                y = cy + Z * 0.5 * _TILT
                if math.hypot(x - cx, (y - cy) * 2) < sun_r + 1 * s:
                    continue
                g.set(x, y, "·", K("orbit", 1 if Z > 0 else 0))
        # planets, far ones before the sun is repainted over them
        pos = []
        for i, p in enumerate(pl):
            period = 3.6 * (p["a"] / (10.5 * s)) ** 1.5 if s else 3.6
            e = _kepler(phase0[i] + (t / period) * TAU, p["e"])
            b = p["a"] * math.sqrt(1 - p["e"] * p["e"])
            X = p["a"] * (math.cos(e) - p["e"])
            Z = b * math.sin(e)
            d = math.hypot(X, Z) or 1
            lv = [-X / d, -(Z / d) * 0.55, -(Z / d) * 0.8 + 0.12]
            l = math.hypot(*lv)
            lv = [v / l for v in lv]
            pos.append(dict(p=p, i=i, Z=Z, L=lv, x=cx + X, y=cy + Z * 0.5 * _TILT))
        pos.sort(key=lambda o: o["Z"])

        def paint(o):
            if o["p"].get("ring"):
                ring(o["p"], o["i"], o["x"], o["y"], False)
            draw_planet(o["p"], o["i"], o["x"], o["y"], o["L"], t)
            if o["p"].get("ring"):
                ring(o["p"], o["i"], o["x"], o["y"], True)

        for o in pos:
            if o["Z"] < 0:
                paint(o)
        # repaint the sun disc over far planets
        for y in range(math.floor(cy - sun_r / 2 - 1), math.ceil(cy + sun_r / 2 + 1) + 1):
            for x in range(math.floor(cx - sun_r - 1), math.ceil(cx + sun_r + 1) + 1):
                d = math.hypot(x + 0.5 - cx, (y + 0.5 - cy) * 2)
                if d >= sun_r:
                    continue
                boil = fbm(x * 0.32 + t * 0.7, y * 0.65 - t * 0.5, 3)
                v = clamp(1.05 - (d / sun_r) * 0.55 + (boil - 0.5) * 0.9)
                near = any(o["Z"] < 0 and abs(o["x"] - x) <= o["p"]["r"] + 1
                           and abs(o["y"] - y) <= o["p"]["r"] * 0.5 + 1 for o in pos)
                if near:
                    g.set(x, y, "█" if v > 0.45 else "▓", K("sun", min(7, math.floor(v * 8))))
        for o in pos:
            if o["Z"] >= 0:
                paint(o)
        return g.segments(pal)

    return draw


# ── 3. tethered-astronaut ───────────────────────────────────────────────
# An astronaut drifting on a tether beside a station hull, the earth
# turning slowly below.

_AST = _Pal()
_AST.add("bg", gradient(["#010104", "#04061a", "#081032"], 4))
_AST.add("star", ["#7a84b0", "#dce4ff"])
_AST.add("sea", gradient(["#020a1e", "#062a5a", "#0c4a8c", "#2a7ac0", "#5aa8e0"], 8))
_AST.add("land", gradient(["#1a2a10", "#3a5a20", "#6a7a3a", "#a89a60"], 4))
_AST.add("cloud", gradient(["#6a7a90", "#b8c8dc", "#f4f8ff"], 4))
_AST.add("air", gradient(["#0a2a6a", "#3a7ae0", "#9ad0ff"], 3))
_AST.add("hull", gradient(["#16181e", "#2e323c", "#4e5462", "#7e8696", "#b8c0cc", "#e8eef4"], 8))
_AST.add("suit", gradient(["#2a2e36", "#6a707c", "#b4bac4", "#e8ecf0", "#ffffff"], 6))
_AST.add("visor", ["#3a2400", "#a06a10", "#ffc850"])
_AST.add("accent", ["#c8402a", "#2a6ad0", "#ffd860"])
_AST_PAL = _AST.build()

# astronaut sprite: each letter is a colour role, space is transparent
_BODY = [
    "      BBwwwww       ",
    "     BwWWWWWWw      ",
    "    BwWVVvvvvWw     ",
    "    BwWVvvvvvWw     ",
    "    BwWvvvvvvWw     ",
    "     BwWWWWWWw      ",
    "   sBBwWWWWWWWws    ",
    "  sw BwWRRbbWWWws   ",
    " sw  BwWWWWWWWw sw  ",
    " Ww  BwWWWWWWWw  Ww ",
    "     swWWWWWWWs     ",
    "     swWWs sWWs     ",
    "     swWW   sWWs    ",
    "     sBBB   sBBBs   ",
]
_WAVE = [
    "                 Ww ",
    "                sw  ",
    "               sw   ",
]
_ROLE = {
    "W": ("█", "suit", 4), "w": ("▓", "suit", 3), "s": ("▒", "suit", 1),
    "V": ("▓", "visor", 2), "v": ("█", "visor", 0),
    "B": ("▓", "hull", 4), "R": ("█", "accent", 0), "b": ("█", "accent", 1),
}


def _fill(g, x0: float, y0: float, w: float, h: float, ch: str, co: str) -> None:
    """Fill a rect given in panel cells (floats ok), like a scaled block."""
    xa, ya = math.floor(x0), math.floor(y0)
    xb = max(xa, math.floor(x0 + w) - 1)
    yb = max(ya, math.floor(y0 + h) - 1)
    for yy in range(ya, yb + 1):
        for xx in range(xa, xb + 1):
            g.set(xx, yy, ch, co)


def _stamp(g, X: float, Y: float, mask: list[str], s: float, pal: _Pal,
           j_off: int = 0, skip_col: int | None = None,
           j_from: int | None = None, j_to: int | None = None) -> None:
    """Draw a role-lettered sprite mask scaled by s (design cells → panel)."""
    for j, row in enumerate(mask):
        if j_from is not None and j < j_from:
            continue
        if j_to is not None and j > j_to:
            continue
        for i, c in enumerate(row):
            if c == " " or (skip_col is not None and i >= skip_col):
                continue
            ch, grp, k = _ROLE[c]
            _fill(g, X + i * s, Y + (j + j_off) * s, s, s, ch, pal.k(grp, k))


def _astronaut_factory(cols: int, rows: int, word: str, zoom: float):
    g = Grid(cols, rows)
    pal = _AST_PAL
    K = _AST.k
    s = _fit(cols, rows, 100, 36, zoom)
    r = rng(4)
    stars = [(math.floor(r() * cols), math.floor(r() * rows * 0.75),
              1 if r() < 0.3 else 0) for _ in range(70)]
    # earth centre/radius in (x, 2y) units, design (64, 196) r=146 around
    # a canvas centred at (50, rows); scaled about the canvas centre.
    ex = cols / 2 + 14 * s
    ey = rows + 160 * s
    er = 146 * s

    def draw(t: float):
        g.clear()
        for y in range(rows):
            base = y * cols
            key = K("bg", min(2, math.floor((y / rows) * 3)))
            for x in range(cols):
                g.ch[base + x] = "░"
                g.co[base + x] = key
        for x, y, b in stars:
            g.set(x, y, "+" if b else "·", K("star", b))
        # earth: oceans, land and clouds that drift as it turns
        for y in range(rows):
            for x in range(cols):
                dx = x + 0.5 - ex
                dy = (y + 0.5) * 2 - ey
                d = math.hypot(dx, dy)
                if d < er:
                    mu = math.sqrt(1 - (d / er) ** 2)
                    u = dx / (er * (0.4 + mu * 0.6))
                    v = dy / er
                    lit = clamp(0.25 + 0.75 * (0.6 - u * 0.5 - v * 0.2) * mu ** 0.3)
                    lnd = fbm(u * 5 + t * 0.02, v * 6, 4, 3)
                    cl = fbm(u * 7 + t * 0.035, v * 10, 4, 8)
                    if cl > 0.56:
                        g.set(x, y, "█" if cl > 0.64 else "▓",
                              K("cloud", min(2, math.floor(lit * 3))))
                    elif lnd > 0.58:
                        g.set(x, y, "▓", K("land", min(3, math.floor(lit * 4))))
                    else:
                        g.set(x, y, "▓" if lnd > 0.5 else "█",
                              K("sea", min(7, math.floor(lit * 8))))
                elif d < er + 3 * s:
                    av = 1 - (d - er) / (3 * s)
                    g.set(x, y, "▓" if av > 0.6 else "▒" if av > 0.3 else "░",
                          K("air", min(2, math.floor(av * 3))))
        # station hull: a big panelled cylinder entering from the left
        for y in range(rows):
            yd = y / s
            edge_d = 18 + js_round(3 * math.sin(yd * 0.09 + 0.4))
            if yd > 26:
                edge_d -= (yd - 26) * 2
            if edge_d <= 0:
                continue
            edge = edge_d * s
            boundary = math.floor(edge)
            yi = math.floor(yd)
            for x in range(cols):
                if x > edge:
                    continue
                xd = x / s
                shade = clamp(0.25 + 0.7 * (xd / edge_d) - 0.15 * abs(yd - 12) / 12)
                ch = "█" if shade > 0.6 else "▓" if shade > 0.4 else "▒"
                co = K("hull", min(7, math.floor(shade * 8)))
                xi = math.floor(xd)
                if x == boundary:
                    ch, co = "█", K("hull", 6)
                else:
                    if yi % 7 == 0 and xd < edge_d:
                        ch, co = "─", K("hull", 1)
                    if xi % 9 == 4 and xd < edge_d:
                        ch, co = "│", K("hull", 1)
                if yi % 7 == 3 and xi % 9 == 1:
                    ch, co = "•", K("hull", 5)
                g.set(x, y, ch, co)
        # hatch with a warm light, the tether anchor
        for j, line in enumerate("╔════╗\n║▓▓▓▓║\n║▓▓▓▓║\n╚════╝".split("\n")):
            for i, c in enumerate(line):
                if c != " ":
                    _fill(g, 11 * s + i * s, 9 * s + j * s, s, s, c, K("hull", 7))
        _fill(g, 12 * s, 10 * s, 4 * s, 2 * s, "▓", K("accent", 2))
        # astronaut drifts in a slow figure eight
        ax = cols / 2 + 9 * s * math.sin(t * 0.21)
        ay = rows / 2 + (5 + 3 * math.sin(t * 0.33 + 1) - 18) * s
        hx, hy = 17 * s, 10.5 * s
        # tether: a sagging curve with a slow travelling wave
        tx, ty = ax + 6 * s, ay + 10 * s
        midx = (hx + tx) / 2 + 3 * s * math.sin(t * 0.5)
        midy = max(hy, ty) + 7 * s + 2 * s * math.sin(t * 0.4)
        px, py = hx, hy
        for i in range(1, 81):
            sg = i / 80
            wave = math.sin(sg * 9 - t * 1.6) * 0.9 * math.sin(sg * math.pi) * s
            x = (1 - sg) ** 2 * hx + 2 * sg * (1 - sg) * midx + sg * sg * tx
            y = (1 - sg) ** 2 * hy + 2 * sg * (1 - sg) * midy + sg * sg * ty + wave
            dx, dy = x - px, y - py
            if abs(dy) * 2 < abs(dx) * 0.5:
                ch = "─"
            elif abs(dx) < abs(dy) * 0.6:
                ch = "│"
            else:
                ch = "╲" if (dx > 0) == (dy > 0) else "╱"
            g.set(x, y, ch, K("suit", 3))
            px, py = x, y
        # sprite, with an arm that waves now and then
        waving = math.sin(t * 0.9) > 0.5
        X, Y = js_round(ax), js_round(ay)
        _stamp(g, X, Y, _BODY, s, _AST,
               skip_col=15 if waving else None,
               j_from=8 if waving else None, j_to=9 if waving else None)
        if waving:
            _stamp(g, X, Y, _WAVE, s, _AST, j_off=5)
        return g.segments(pal)

    return draw


# ── 4. spiral-galaxy ────────────────────────────────────────────────────
# A tilted two-armed spiral galaxy turning slowly, with a warm core, blue
# arms and pink star nurseries.

_GAL = _Pal()
_GAL.add("bg", gradient(["#020309", "#060a1c", "#0e1230", "#181a40"], 6))
_GAL.add("core", gradient(["#3a2410", "#8a5a24", "#d8a050", "#f6d898", "#fff4dc", "#ffffff"], 10))
_GAL.add("arm", gradient(["#0a1030", "#1c2c6a", "#3456a8", "#6488d8", "#a8c0f4", "#e8f0ff"], 12))
_GAL.add("pink", ["#8a2a6a", "#d4509a", "#ff9ccc"])
_GAL.add("star", ["#8fa0e0", "#ffffff"])
_GAL_PAL = _GAL.build()
_SH = "░▒▓█"


def _galaxy_factory(cols: int, rows: int, word: str, zoom: float):
    g = Grid(cols, rows)
    pal = _GAL_PAL
    K = _GAL.k
    s = _fit(cols, rows, 104, 40, zoom)
    cx, cy = cols / 2, rows / 2
    flat, rot = 0.52, 0.32
    cr, sr = math.cos(rot), math.sin(rot)
    pitch, w_speed = 0.36, 0.12
    r = rng(17)
    stars = [(math.floor(r() * cols), math.floor(r() * rows), r() * TAU, r())
             for _ in range(120)]
    dstars = []
    for _ in range(160):
        rad = 4 + r() * 40
        arm = math.pi if r() < 0.5 else 0.0
        dstars.append((rad, arm + math.log(rad) / pitch + (r() - 0.5) * 0.7, r() * TAU))
    haze = [fbm(x * 0.05, y * 0.12, 3, 2) for y in range(rows) for x in range(cols)]

    def draw(t: float):
        g.clear()
        spin = t * w_speed
        cs, ss = math.cos(-spin), math.sin(-spin)
        for y in range(rows):
            for x in range(cols):
                dx = (x + 0.5 - cx) / s
                dy = (y + 0.5 - cy) * 2 / s
                u = dx * cr + dy * sr
                w = (-dx * sr + dy * cr) / flat
                rad = math.hypot(u, w) + 0.001
                # galaxy frame (co-rotating)
                gu = u * cs - w * ss
                gw = u * ss + w * cs
                th = math.atan2(gw, gu)
                arm_ph = 2 * (th - math.log(rad) / pitch)
                arm = (0.5 + 0.5 * math.cos(arm_ph)) ** 2.2
                lane = (0.5 + 0.5 * math.cos(arm_ph + 0.9)) ** 6
                clump = fbm(gu * 0.18 + 40, gw * 0.18, 3, 5)
                bulge = math.exp(-rad / 6) * 1.4
                disk = (math.exp(-rad / 24) * (0.22 + 1.25 * arm * (0.45 + clump))
                        * (1 - 0.55 * lane * clamp(rad / 8)))
                inten = clamp(bulge + disk)
                if inten < 0.07:
                    v = clamp(haze[y * cols + x] * 0.8 - 0.1 + inten * 2)
                    g.set(x, y, "▒" if v > 0.5 else "░", K("bg", min(5, math.floor(v * 6))))
                    continue
                ch = _SH[min(3, math.floor(inten * 5))]
                warm = clamp(bulge / (bulge + disk + 0.001) * 1.4 - 0.2)
                if warm > 0.5:
                    g.set(x, y, ch, K("core", min(9, math.floor(inten * 10))))
                elif arm > 0.6 and clump > 0.62 and rad > 9:
                    g.set(x, y, ch, K("pink", min(2, math.floor((clump - 0.62) * 14))))
                else:
                    g.set(x, y, ch, K("arm", min(11, math.floor(1 + inten * 14 + warm * 3))))
        for sx, sy, ph, b in stars:
            if g.get(sx, sy) != "░":
                continue
            tw = 0.5 + 0.5 * math.sin(t * (1 + b * 2) + ph)
            g.set(sx, sy, "+" if b > 0.85 and tw > 0.5 else "·" if tw > 0.4 else ".",
                  K("star", 1 if b > 0.5 else 0))
        for rad, a0, ph in dstars:
            a = a0 + spin
            u = math.cos(a) * rad
            w = math.sin(a) * rad * flat
            x = cx + (u * cr - w * sr) * s
            y = cy + (u * sr + w * cr) * s / 2
            tw = math.sin(t * 2 + ph)
            if tw > -0.3:
                g.set(x, y, "*" if tw > 0.6 else "·", K("star", 1))
        return g.segments(pal)

    return draw


# ── 5. earth-rotating ───────────────────────────────────────────────────
# A tilted globe turning in sunlight, continents, clouds and ice, city
# lights on the night side.

_EARTH = _Pal()
_EARTH.add("bg", gradient(["#020308", "#060a1c", "#0c1230", "#141a40"], 6))
_EARTH.add("star", ["#8090d0", "#ffffff"])
_EARTH.add("sea", gradient(["#041030", "#0a2a6a", "#1450a8", "#2a7ad0", "#62a8ec"], 8))
_EARTH.add("land", gradient(["#0c2a10", "#1e5a22", "#3a8a34", "#6aac48", "#a8c870"], 8))
_EARTH.add("sand", gradient(["#4a3418", "#9a7840", "#d8b878", "#f0dca8"], 5))
_EARTH.add("ice", ["#a8b8cc", "#e4ecf6", "#ffffff"])
_EARTH.add("cloud", gradient(["#6a7890", "#b8c4d4", "#ffffff"], 4))
_EARTH.add("night", ["#070c1e", "#0e1a3a", "#16261c"])
_EARTH.add("city", ["#c08a30", "#ffd270"])
_EARTH.add("dusk", ["#5a2a1a", "#c8642a"])
_EARTH.add("atmo", gradient(["#0a2a6a", "#2a6ad8", "#7ab8ff"], 4))
_EARTH_PAL = _EARTH.build()


def _earth_factory(cols: int, rows: int, word: str, zoom: float):
    g = Grid(cols, rows)
    pal = _EARTH_PAL
    K = _EARTH.k
    s = _fit(cols, rows, 96, 40, zoom)
    cx, cy = cols / 2, rows / 2
    rad = 34 * s
    lv = [-0.78, -0.25, 0.58]
    l = math.hypot(*lv)
    light = [v / l for v in lv]
    tilt = 0.41
    ct, st = math.cos(tilt), math.sin(tilt)
    r = rng(23)
    stars = [(math.floor(r() * cols), math.floor(r() * rows), r() * TAU, r())
             for _ in range(140)]
    bgn = [fbm(x * 0.04, y * 0.09, 3, 12) for y in range(rows) for x in range(cols)]

    def draw(t: float):
        g.clear()
        spin = t * 0.35
        cs, ss = math.cos(spin), math.sin(spin)
        for y in range(rows):
            for x in range(cols):
                dx = x + 0.5 - cx
                dy = (y + 0.5 - cy) * 2
                d = math.hypot(dx, dy) / rad
                if d >= 1:
                    # space, with a thin atmosphere glow at the limb
                    glow = (1.09 - d) / 0.09 if d < 1.09 else 0.0
                    lit = clamp(0.4 + ((dx * light[0] + dy * light[1]) / (rad * d)) * 0.8)
                    if glow > 0 and lit > 0.15:
                        g.set(x, y, "▒" if glow > 0.5 else "░",
                              K("atmo", min(3, math.floor(glow * lit * 4))))
                        continue
                    v = clamp(bgn[y * cols + x] * 0.8 - 0.1)
                    g.set(x, y, "▒" if v > 0.45 else "░", K("bg", min(5, math.floor(v * 6))))
                    continue
                nx, ny = dx / rad, dy / rad
                nz = math.sqrt(1 - d * d)
                lum = nx * light[0] + ny * light[1] + nz * light[2]
                # into the body frame: undo axial tilt, then spin about the pole
                ax = nx * ct + ny * st
                ay = -nx * st + ny * ct
                bx = ax * cs + nz * ss
                bz = -ax * ss + nz * cs
                by = ay
                h = 0.5 * (fbm(bx * 1.3 + bz * 0.6 + 5, by * 1.6 + 2, 4, 1)
                           + fbm(bz * 1.3 - bx * 0.6 + 9, by * 1.6 - bx * 0.4, 4, 2))
                land = h > 0.53
                lat = abs(by)
                ice = lat > 0.86 or (lat > 0.74 and land)
                dry = land and fbm(bx * 2 + 3, bz * 2 + by, 2, 3) > 0.55 and lat < 0.5
                cl = fbm(bx * 2.2 - bz * 0.7 + t * 0.04, by * 3.2 + bz * 0.9, 3, 4)
                cloud = clamp((cl - 0.55) * 4)
                if lum < -0.06:
                    # night side
                    if land and not ice and fbm(bx * 9, by * 9 + bz * 9, 2, 7) > 0.6:
                        g.set(x, y, "•" if lum < -0.25 else "·",
                              K("city", 1 if h > 0.6 else 0))
                    else:
                        g.set(x, y, "▒" if land else "░",
                              K("night", 2 if land else 1))
                    continue
                sh = clamp(lum * 1.15 + 0.12)
                if lum < 0.08:
                    g.set(x, y, "▒", K("dusk", 1 if lum > 0.01 else 0))
                    continue
                if cloud > 0.35:
                    g.set(x, y, "█" if cloud > 0.75 else "▓",
                          K("cloud", min(3, math.floor(sh * cloud * 4.4))))
                    continue
                if ice:
                    g.set(x, y, "█", K("ice", min(2, math.floor(sh * 3))))
                elif dry:
                    g.set(x, y, "█", K("sand", min(4, math.floor(sh * 5))))
                elif land:
                    g.set(x, y, "█", K("land", min(7, math.floor(sh * (0.6 + h) * 7))))
                else:
                    spec = clamp(lum) ** 10
                    g.set(x, y, "▓" if spec > 0.5 else "█",
                          K("sea", min(7, math.floor(sh * 6 + spec * 3))))
        for sx, sy, ph, b in stars:
            if g.get(sx, sy) != "░":
                continue
            tw = 0.5 + 0.5 * math.sin(t * (1 + b * 2) + ph)
            g.set(sx, sy, "+" if b > 0.85 and tw > 0.5 else "·" if tw > 0.35 else ".",
                  K("star", 1 if b > 0.5 else 0))
        return g.segments(pal)

    return draw


# ── 6. orbital-gravity ──────────────────────────────────────────────────
# Three equal stars chasing each other along a figure-eight orbit over
# their gravity well contours.

_GRAV = _Pal()
_GRAV.add("field", gradient(["#05060e", "#0a0e22", "#121a3a", "#1c2a56", "#2a3e74"], 8))
_GRAV.add("line", gradient(["#1e2a52", "#3a5294", "#6a8ad0"], 3))
_GRAV.add("b0", gradient(["#5a1a0a", "#c8501a", "#ffa040", "#fff0c0"], 6))
_GRAV.add("b1", gradient(["#0a2a5a", "#1a6ad0", "#5ab8ff", "#e0f6ff"], 6))
_GRAV.add("b2", gradient(["#3a0a4a", "#9a2ab0", "#e070ff", "#ffe0ff"], 6))
_GRAV.add("ui", ["#5a6478", "#a8b0c0"])
_GRAV_PAL = _GRAV.build()

_PER, _DT, _SPEED, _TR = 6.32591398, 1 / 600, 0.75, 520
_X0 = [[0.97000436, -0.24308753], [-0.97000436, 0.24308753], [0.0, 0.0]]
_V3 = [-0.93240737, -0.86473146]
_V0 = [[-_V3[0] / 2, -_V3[1] / 2], [-_V3[0] / 2, -_V3[1] / 2], list(_V3)]


def _acc(p: list[list[float]]) -> list[list[float]]:
    a = [[0.0, 0.0] for _ in range(3)]
    for i in range(3):
        for j in range(i + 1, 3):
            dx = p[j][0] - p[i][0]
            dy = p[j][1] - p[i][1]
            r2 = dx * dx + dy * dy
            inv = 1 / (r2 * math.sqrt(r2))
            a[i][0] += dx * inv
            a[i][1] += dy * inv
            a[j][0] -= dx * inv
            a[j][1] -= dy * inv
    return a


def _integrate() -> tuple[int, list[float]]:
    """One full period with velocity Verlet; the orbit is periodic."""
    ns = math.ceil(_PER / _DT)
    tab = [0.0] * (ns * 6)
    p = [q[:] for q in _X0]
    v = [q[:] for q in _V0]
    a = _acc(p)
    for n in range(ns):
        for i in range(3):
            tab[n * 6 + i * 2] = p[i][0]
            tab[n * 6 + i * 2 + 1] = p[i][1]
        for i in range(3):
            v[i][0] += a[i][0] * _DT / 2
            v[i][1] += a[i][1] * _DT / 2
            p[i][0] += v[i][0] * _DT
            p[i][1] += v[i][1] * _DT
        a = _acc(p)
        for i in range(3):
            v[i][0] += a[i][0] * _DT / 2
            v[i][1] += a[i][1] * _DT / 2
    return ns, tab


_NS, _TAB = _integrate()


def _at(n: int, i: int) -> tuple[float, float]:
    k = n % _NS
    return _TAB[k * 6 + i * 2], _TAB[k * 6 + i * 2 + 1]


def _gravity_factory(cols: int, rows: int, word: str, zoom: float):
    g = Grid(cols, rows)
    pal = _GRAV_PAL
    K = _GRAV.k
    s = _fit(cols, rows, 96, 32, zoom)
    cx, cy = cols / 2, rows / 2
    scale = 36 * s

    def scr(x: float, y: float):
        return cx + x * scale, cy - y * scale * 0.5 * 1.4

    def draw(t: float):
        lt = (t * _SPEED) % _PER
        n = math.floor(lt / _DT)
        p = [_at(n, i) for i in range(3)]
        g.clear()
        # gravitational potential, shaded with contour lines
        for y in range(rows):
            for x in range(cols):
                wx = (x + 0.5 - cx) / scale
                wy = -(y + 0.5 - cy) / (scale * 0.7)
                phi = 0.0
                for i in range(3):
                    phi += 1 / math.sqrt((wx - p[i][0]) ** 2 + (wy - p[i][1]) ** 2 + 0.004)
                lvp = math.log(phi)
                c = (lvp * 4) % 1
                v = clamp((lvp - 0.6) * 0.38)
                if c < 0.12 and v > 0.1:
                    g.set(x, y, "·", K("line", min(2, math.floor(v * 3))))
                else:
                    g.set(x, y, "▓" if v > 0.62 else "▒" if v > 0.3 else "░",
                          K("field", min(7, math.floor(v * 8))))
        # trails
        for i in range(3):
            for st in range(_TR - 1, 0, -1):
                f = st / _TR
                if f > 0.55:
                    continue
                x, y = scr(*_at(n - st * 4, i))
                g.set(x, y, "█" if f < 0.08 else "▓" if f < 0.2 else "▒" if f < 0.38 else "░",
                      K(f"b{i}", max(0, 4 - math.floor(f * 9))))
        # the bodies
        for i in range(3):
            x, y = scr(*p[i])
            X, Y = js_round(x), js_round(y)
            g.text(X - 2, Y, "▐███▌", K(f"b{i}", 4))
            g.text(X - 1, Y - 1, "▄█▄", K(f"b{i}", 3))
            g.text(X - 1, Y + 1, "▀█▀", K(f"b{i}", 3))
            g.set(X, Y, "█", K(f"b{i}", 5))
        g.text(2, rows - 1, f"figure-eight · T = {_PER:.3f} · t = {lt:.2f}",
               K("ui", 0))
        return g.segments(pal)

    return draw


# ── 7. heartbeat-rule ───────────────────────────────────────────────────
# An ECG heartbeat trace swept across a rule like a bedside monitor.

_HB_GRAD = gradient(
    ["#0f2a17", "#1b5e2e", "#2ea043", "#7ee787", "#d8ffe0", "#ffffff"], 12)
_HB_PAL = palette([*_HB_GRAD, "#ff7b72", "#9a3b3b", "#8b949e"])


def _gs(u: float, m: float, s: float) -> float:
    return math.exp(-((u - m) / s) ** 2)


def _beat(u: float) -> float:
    return (0.6 * _gs(u, 0.15, 0.035) - 0.5 * _gs(u, 0.3, 0.014)
            + 3.4 * _gs(u, 0.34, 0.016) - 1.5 * _gs(u, 0.385, 0.016)
            + 1.0 * _gs(u, 0.6, 0.05))


def _heartbeat_factory(cols: int, rows: int, word: str, zoom: float):
    g = Grid(cols, rows)
    pal = _HB_PAL
    x0 = 6
    w = cols - x0
    period = 30
    oy = max(0, (rows - 7) // 2)
    base = 4 + oy

    def y_at(x: float) -> float:
        return base - _beat(((x - x0) / period % 1 + 1) % 1)

    # precompute the trace: for each column, a list of (row, char)
    trace: list[list[tuple[int, str]]] = []
    for x in range(x0, cols):
        lo, hi = math.inf, -math.inf
        sv = 0.0
        while sv <= 1:
            yv = y_at(x + sv)
            lo, hi = min(lo, yv), max(hi, yv)
            sv += 0.125
        r0, r1 = js_round(y_at(x)), js_round(y_at(x + 1))
        a, b = js_round(lo), js_round(hi)
        cells: list[tuple[int, str]] = []
        if a == b:
            cells.append((a, "─"))
        elif b - a == 1 and r0 != r1:
            diag = "╱" if r1 < r0 else "╲"
            cells.append((min(r0, r1), diag))
            cells.append((max(r0, r1), diag))
        else:
            cells.extend((rr, "│") for rr in range(a, b + 1))
        trace.append(cells)
    spike = js_round(0.34 * period)
    r_cols = [x - x0 for x in range(x0, cols) if (x - x0) % period == spike]

    def draw(t: float):
        g.clear()
        cur = (t * 30) % w
        for i in range(w):
            age = ((cur - i) % w + w) % w
            if age > w * 0.82:
                continue  # the gap ahead of the sweep
            v = max(0.0, 1 - age / (w * 0.82))
            k = KEYS[min(11, math.floor(1 + v * v * 10))]
            for rr, ch in trace[i]:
                g.set(x0 + i, rr, ch, KEYS[11] if age < 1 else k)
        # heart beats as the sweep crosses each spike
        since = 99.0
        for rc in r_cols:
            d = ((cur - rc) % w + w) % w
            if d < since:
                since = d
        hot = since < 4
        g.set(2, 2 + oy, "♥", "c" if hot else "d")
        if hot:
            g.set(1, 2 + oy, "·", "c")
            g.set(3, 2 + oy, "·", "c")
        g.text(1, 4 + oy, "72", "e")
        g.text(1, 5 + oy, "bpm", "e")
        return g.segments(pal)

    return draw


# ── 8. pulse-line ───────────────────────────────────────────────────────
# Pulses of light with glowing tails racing along a thin line.


def _pulse_factory(cols: int, rows: int, word: str, zoom: float):
    g = Grid(cols, rows)
    cy_grad = gradient(
        ["#21262d", "#1f4f7a", "#2f8fd8", "#79c0ff", "#d6ecff", "#ffffff"], 10)
    or_grad = gradient(
        ["#21262d", "#6a3a14", "#c46a22", "#ffa657", "#ffe1c2", "#ffffff"], 10)
    pal = palette([*cy_grad, *or_grad])
    oy = max(0, (rows - 3) // 2)
    row = 1 + oy
    span = cols + 40

    def draw(t: float):
        g.clear()
        pa = ((t * 34) % span) - 10           # cyan, left to right
        pb = cols - (((t * 26 + 50) % span) - 10)  # orange, right to left
        for x in range(1, cols - 1):
            da, db = pa - x, x - pb
            ia = math.exp(-da / 7) if da >= 0 else math.exp(da * 1.5)
            ib = math.exp(-db / 7) if db >= 0 else math.exp(db * 1.5)
            i, base = (ia, 0) if ia >= ib else (ib, 10)
            if i < 0.06:
                g.set(x, row, "─", KEYS[0])
                continue
            head = abs(da if ia >= ib else db) < 0.6
            ch = "●" if head else "━" if i > 0.35 else "─"
            g.set(x, row, ch, KEYS[base + min(9, 1 + math.floor(i * 9))])
            if i > 0.3:
                k = KEYS[base + min(9, math.floor(i * 6))]
                g.set(x, row - 1, "▁", k)
                g.set(x, row + 1, "▔", k)
        cap_a = max(math.exp(-abs(pa - (cols - 1)) / 3),
                    math.exp(-abs(pb - (cols - 1)) / 3))
        cap_b = max(math.exp(-abs(pa) / 3), math.exp(-abs(pb) / 3))
        g.set(0, row, "◆", KEYS[2 + math.floor(cap_b * 7)])
        g.set(cols - 1, row, "◆", KEYS[2 + math.floor(cap_a * 7)])
        return g.segments(pal)

    return draw


# ── 9. bouncing-slime ───────────────────────────────────────────────────
# A glossy green slime blob hops on a dungeon floor, squashing on landing
# and stretching as it leaps.

_SL: list[str] = []


def _sl_add(colors: list[str]) -> int:
    i = len(_SL)
    _SL.extend(colors)
    return i


_WALL = _sl_add(gradient(["#0c0a16", "#16122a", "#221c3c", "#30284e", "#3e3460"], 10))
_BRICK = _sl_add(["#0a0812", "#1a1626"])
_FLOOR = _sl_add(gradient(["#14121e", "#221e30", "#322c44", "#443c58"], 4))
_SLIME = _sl_add(gradient(
    ["#0a4a1e", "#127028", "#1e9a32", "#36c044", "#6ade5a", "#b4f68a"], 12))
_GLOSS = _sl_add(["#e8ffd8", "#ffffff"])
_EYE = _sl_add(["#06140a", "#ffffff"])
_PINK = _sl_add(["#ff8aa0"])
_TORCH = _sl_add(["#ff8a2a", "#ffc84a", "#fff2a0"])
_SL_PAL = palette(_SL)
_HOP = 1.3


def _ell(cx: float, cy: float, rx: float, ry: float, fn) -> None:
    for y in range(math.floor(cy - ry), math.ceil(cy + ry) + 1):
        for x in range(math.floor(cx - rx), math.ceil(cx + rx) + 1):
            dx = (x + 0.5 - cx) / rx
            dy = (y + 0.5 - cy) / ry
            d = dx * dx + dy * dy
            if d <= 1:
                fn(x, y, dx, dy, d)


def _slime_factory(cols: int, rows: int, word: str, zoom: float):
    g = Grid(cols, rows)
    pal = _SL_PAL
    s = _fit(cols, rows, 60, 26, zoom)
    floor_y = rows - 5

    def sx(xd: float) -> float:
        return cols / 2 + (xd - 30) * s

    def sy(yd: float) -> float:
        return floor_y + (yd - 21) * s

    # static dungeon background, built once per size
    bg: list[tuple[str, str]] = []
    for y in range(rows):
        for x in range(cols):
            if y >= floor_y:
                n = noise2(x * 0.3, y, 4)
                ch = "▄" if y == floor_y else "▓" if n > 0.6 else "█"
                if y == floor_y:
                    tier = 3
                elif y >= rows - 2:
                    tier = 0
                else:
                    tier = 1 + (1 if n > 0.5 else 0)
                bg.append((ch, KEYS[_FLOOR + tier]))
            else:
                yd = 21 + (y - floor_y) / s
                xd = 30 + (x - cols / 2) / s
                yi, xi = math.floor(yd), math.floor(xd)
                mortar = yi % 3 == 2 or (xi + (math.floor(yi / 3) % 2) * 4) % 8 == 0
                glow = (math.exp(-math.hypot((xi - 8) / 2, yi - 6) / 9)
                        + math.exp(-math.hypot((xi - 52) / 2, yi - 6) / 9))
                v = clamp(0.12 + glow * 0.55 + (fbm(xi * 0.1, yi * 0.2, 2, 3) - 0.5) * 0.25)
                if mortar:
                    bg.append(("▒", KEYS[_BRICK + (1 if v > 0.4 else 0)]))
                else:
                    bg.append(("█", KEYS[_WALL + min(9, math.floor(v * 10))]))
    lane = [22, 30, 38, 30]

    def draw(t: float):
        for i, (ch, co) in enumerate(bg):
            g.ch[i] = ch
            g.co[i] = co
        # torches
        for txd in (8, 52):
            tx = sx(txd)
            g.text(math.floor(tx) - 1, js_round(sy(8)), "▀█▀", KEYS[_BRICK])
            g.set(tx, sy(9), "█", KEYS[_BRICK])
            f = math.floor(t * 9 + txd) % 3
            g.text(math.floor(tx) - 1, js_round(sy(7)),
                   ["▄█▄", "▟█▖", "▗█▙"][f], KEYS[_TORCH])
            g.set(tx, sy(6), "▘" if f == 1 else "▝", KEYS[_TORCH + 1])
            g.set(tx, sy(7), "█", KEYS[_TORCH + 2])
        n = math.floor(t / _HOP)
        u = (t % _HOP) / _HOP
        # horizontal path: hop right then back left over a 4 hop cycle
        x0d, x1d = lane[n % 4], lane[(n + 1) % 4]
        h, sqx, sqy, cxd = 0.0, 1.0, 1.0, x0d
        if u < 0.18:
            k = u / 0.18
            sqx = 1 + math.sin(k * math.pi) * 0.35
            sqy = 1 - math.sin(k * math.pi) * 0.35
        elif u < 0.82:
            k = (u - 0.18) / 0.64
            h = 4 * k * (1 - k) * 6
            cxd = x0d + (x1d - x0d) * k
            sqx = 0.85 + abs(k - 0.5) * 0.2
            sqy = 1.2 - abs(k - 0.5) * 0.3
        else:
            k = (u - 0.82) / 0.18
            cxd = x1d
            sqx = 1 + math.sin(k * math.pi) * 0.4
            sqy = 1 - math.sin(k * math.pi) * 0.38
        cx = sx(cxd)
        rx = 11 * sqx * s
        ry = 7 * sqy * s
        base = floor_y - h * s
        # shadow
        sw = max(3, 9 - h * 0.6) * s
        _ell(cx, sy(21.6), sw, 0.8 * s,
             lambda x, y, dx, dy, d: g.set(x, y, "▓", KEYS[_FLOOR]))
        # splash drops right after landing
        if u > 0.82 or u < 0.12:
            k = (u - 0.82) / 0.3 if u > 0.82 else (u + 0.18) / 0.3
            for sgn in (-1, 1):
                for vx, vy in ((7, 5), (11, 3)):
                    pxd = cxd + sgn * (11 * sqx * 0.8 + vx * k)
                    pyd = 20 - vy * k + 14 * k * k
                    if pyd < 21:
                        g.set(sx(pxd), sy(pyd), "●", KEYS[_SLIME + 7])
        # body: an ellipse sliced flat where it meets the ground
        cy = base - ry * 0.7
        for y in range(math.floor(cy - ry), math.floor(base) + 1):
            for x in range(math.floor(cx - rx * 1.3), math.floor(cx + rx * 1.3) + 1):
                dy = (y + 0.5 - cy) / ry
                dx = (x + 0.5 - cx) / (rx * (1 + max(0, dy) * 0.3))
                wob = math.sin(t * 7 + dx * 3) * 0.05
                if dx * dx + dy * dy > 1 + wob:
                    continue
                lit = clamp(0.42 - dy * 0.35 - dx * 0.3
                            + math.sqrt(max(0.0, 1 - dx * dx - dy * dy)) * 0.35)
                ch = "▓" if dx * dx + dy * dy > 0.82 else "█"
                g.set(x, y, ch, KEYS[_SLIME + min(11, math.floor(lit * 12))])
        # gloss
        g.text(js_round(cx - rx * 0.6), js_round(cy - ry * 0.65), "▄▄▄", KEYS[_GLOSS])
        g.set(js_round(cx - rx * 0.7), js_round(cy - ry * 0.65) + 1, "▀", KEYS[_GLOSS])
        # face
        look = -1 if h > 1 else 0
        bp = t % 3.3
        blink = abs(bp - 2.4) < 0.1 and h < 1
        ey = js_round(cy - ry * 0.3 + look * 0.5)
        for exd in (cxd - 3.6 * sqx, cxd + 3.6 * sqx):
            ex = sx(exd)
            if blink:
                g.text(js_round(ex - 1), ey + 1, "▀▀▀", KEYS[_EYE])
                continue
            _ell(ex, ey + 1, 2.2 * s, 2.0 * s,
                 lambda x, y, dx, dy, d: g.set(x, y, "█", KEYS[_EYE]))
            g.text(js_round(ex - 1), ey + look * 0.5, "▄", KEYS[_EYE + 1])
            g.set(js_round(ex - 1), ey + 1, "█", KEYS[_EYE + 1])
        g.text(js_round(cx - (6 * sqx + 1) * s), ey + 2, "▄▄", KEYS[_PINK])
        g.text(js_round(cx + 6 * sqx * s), ey + 2, "▄▄", KEYS[_PINK])
        my = ey + 3
        if h > 2:
            g.text(js_round(cx - 1), my, "▄▄", KEYS[_EYE])
            g.text(js_round(cx - 1), my + 1, "▀▀", KEYS[_EYE])
        else:
            g.text(js_round(cx - 1.5), my, "▀▄▄▀", KEYS[_EYE])
        return g.segments(pal)

    return draw


# ── registry ────────────────────────────────────────────────────────────

ART_LIST: list[Art] = [
    Art(DEFAULT_ART, "Extruded Word Spin", True, None),
    Art("kinetic-word-slam", "Kinetic Word Slam", True, _kinetic_factory),
    Art("orbiting-planets", "Orbiting Planets", False, _planets_factory),
    Art("tethered-astronaut", "Tethered Spacewalk", False, _astronaut_factory),
    Art("spiral-galaxy", "Spiral Galaxy", False, _galaxy_factory),
    Art("earth-rotating", "Rotating Earth", False, _earth_factory),
    Art("orbital-gravity", "Three-Body Orbit", False, _gravity_factory),
    Art("heartbeat-rule", "Heartbeat Rule", False, _heartbeat_factory),
    Art("pulse-line", "Pulse Line", False, _pulse_factory),
    Art("bouncing-slime", "Bouncy Slime", False, _slime_factory),
]
ARTS: dict[str, Art] = {a.slug: a for a in ART_LIST}
SLUGS: list[str] = [a.slug for a in ART_LIST]

_CACHE: dict[tuple, Callable[[float], list]] = {}
_FRAMES: dict[tuple, tuple[float, list]] = {}

# Heavy pieces redraw below the panel's 10fps: their fbm fields make a
# frame cost tens of milliseconds, and 5–6fps still reads as animation.
_SLOW_FPS = {
    "orbiting-planets": 5,
    "tethered-astronaut": 5,
    "spiral-galaxy": 5,
    "earth-rotating": 5,
    "bouncing-slime": 6,
}


def get_art(slug: str) -> Art:
    return ARTS.get(str(slug)) or ARTS[DEFAULT_ART]


def supports_text(slug: str) -> bool:
    return get_art(slug).text


def render_art(slug: str, t: float, cols: int, rows: int, word: str,
               zoom: float) -> list[list[tuple[str, str]]]:
    """One frame of `slug` at time `t` — rows of (style, char) segments."""
    art = get_art(slug)
    cols = max(20, cols)
    rows = max(6, rows)
    if art.factory is None:
        return ascii_art.render(t, cols, rows, word=word, zoom=zoom)
    key = (art.slug, cols, rows, word, zoom)
    draw = _CACHE.get(key)
    if draw is None:
        if len(_CACHE) > 64:
            _CACHE.clear()
            _FRAMES.clear()
        draw = art.factory(cols, rows, word, zoom)
        _CACHE[key] = draw
    fps = _SLOW_FPS.get(art.slug)
    if fps is None:
        return draw(t)
    tq = math.floor(t * fps) / fps
    hit = _FRAMES.get(key)
    if hit is not None and hit[0] == tq:
        return hit[1]
    frame = draw(tq)
    _FRAMES[key] = (tq, frame)
    return frame
