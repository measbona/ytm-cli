"""Extruded Word Spin — the word "MARTIN" swinging in 3D as colored ASCII.

Python port of ASCII Magic's "Extruded Word Spin" (MIT) by Kailash:
https://github.com/kailashsr38/ascii-magic-art/blob/main/pieces/extruded-word-spin.js
(uses lib/kit.js helpers: Grid z-buffer, gradient palettes, rotX/rotY).

Renders rows of (style, char) cells ready for prompt_toolkit, where style is
an inline "fg:#rrggbb" (or "" for blank cells).
"""

from __future__ import annotations

import math

DEFAULT_WORD = "YTM"
REF_COLS, REF_ROWS = 104, 32  # size of the original piece
DEPTH = 1.6
SCALE = 2.7
SHADE = "░▒▓█"
LIGHT = (0.32, 0.42, 0.85)

# art_size setting → zoom multiplier (small is the default)
ZOOMS = {"small": 0.55, "medium": 0.78, "large": 1.0}

# 5x7 block font, transcribed from the original piece.
FONT7 = {
    "A": ".###.|#...#|#...#|#####|#...#|#...#|#...#",
    "B": "####.|#...#|#...#|####.|#...#|#...#|####.",
    "C": ".###.|#...#|#....|#....|#....|#...#|.###.",
    "D": "####.|#...#|#...#|#...#|#...#|#...#|####.",
    "E": "#####|#....|#....|####.|#....|#....|#####",
    "F": "#####|#....|#....|####.|#....|#....|#....",
    "G": ".###.|#...#|#....|#.###|#...#|#...#|.####",
    "H": "#...#|#...#|#...#|#####|#...#|#...#|#...#",
    "I": "#####|..#..|..#..|..#..|..#..|..#..|#####",
    "J": "..###|...#.|...#.|...#.|#..#.|#..#.|.##..",
    "K": "#...#|#..#.|#.#..|##...|#.#..|#..#.|#...#",
    "L": "#....|#....|#....|#....|#....|#....|#####",
    "M": "#...#|##.##|#.#.#|#.#.#|#...#|#...#|#...#",
    "N": "#...#|##..#|#.#.#|#.#.#|#..##|#...#|#...#",
    "O": ".###.|#...#|#...#|#...#|#...#|#...#|.###.",
    "P": "####.|#...#|#...#|####.|#....|#....|#....",
    "Q": ".###.|#...#|#...#|#...#|#.#.#|#..#.|.##.#",
    "R": "####.|#...#|#...#|####.|#.#..|#..#.|#...#",
    "S": ".###.|#...#|#....|.###.|....#|#...#|.###.",
    "T": "#####|..#..|..#..|..#..|..#..|..#..|..#..",
    "U": "#...#|#...#|#...#|#...#|#...#|#...#|.###.",
    "V": "#...#|#...#|#...#|#...#|#...#|.#.#.|..#..",
    "W": "#...#|#...#|#...#|#.#.#|#.#.#|##.##|#...#",
    "X": "#...#|#...#|.#.#.|..#..|.#.#.|#...#|#...#",
    "Y": "#...#|#...#|.#.#.|..#..|..#..|..#..|..#..",
    "Z": "#####|....#|...#.|..#..|.#...|#....|#####",
    "0": ".###.|#...#|#..##|#.#.#|##..#|#...#|.###.",
    "1": "..#..|.##..|..#..|..#..|..#..|..#..|.###.",
    "2": ".###.|#...#|....#|...#.|..#..|.#...|#####",
    "3": "####.|....#|....#|.###.|....#|....#|####.",
    "4": "...#.|..##.|.#.#.|#..#.|#####|...#.|...#.",
    "5": "#####|#....|####.|....#|....#|#...#|.###.",
    "6": ".###.|#....|#....|####.|#...#|#...#|.###.",
    "7": "#####|....#|...#.|..#..|.#...|.#...|.#...",
    "8": ".###.|#...#|#...#|.###.|#...#|#...#|.###.",
    "9": ".###.|#...#|#...#|.####|....#|....#|.###.",
    ":": ".....|..#..|..#..|.....|..#..|..#..|.....",
    "!": "..#..|..#..|..#..|..#..|..#..|.....|..#..",
    ".": ".....|.....|.....|.....|.....|.....|..#..",
    "-": ".....|.....|.....|.###.|.....|.....|.....",
    "?": ".###.|#...#|....#|...#.|..#..|.....|..#..",
    "'": "..#..|..#..|.....|.....|.....|.....|.....",
    " ": ".....|.....|.....|.....|.....|.....|.....",
}


def _gradient(stops: list[str], n: int) -> list[str]:
    """Port of kit.js gradient(): n interpolated hex steps across colour stops."""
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


FACE = _gradient(["#4a1d6b", "#a03ccf", "#ff6ad5", "#ffd1f0"], 8)
SIDE = _gradient(["#0f2a4a", "#2a5f9e", "#4fa8ff", "#c8e6ff"], 8)
PALETTE: dict[str, str] = {str(i): FACE[i] for i in range(8)}
PALETTE.update({k: SIDE[i] for i, k in enumerate("89abcdef")})
PALETTE["g"] = "#2a2f3a"  # floor dots


def _text_mask(word: str, sx: int = 1, sy: int = 1, gap: int = 1) -> tuple[int, int, set]:
    """Rasterise a word: font pixels become sx×sy cells, letters gap cells apart."""
    cw = 5 * sx + gap
    w = len(word) * cw - gap
    h = 7 * sy
    cells: set[tuple[int, int]] = set()
    for k, ch in enumerate(word.upper()):
        glyph = FONT7.get(ch, FONT7[" "]).split("|")
        for j in range(7):
            for i in range(5):
                if glyph[j][i] == "#":
                    for a in range(sy):
                        for b in range(sx):
                            cells.add((k * cw + i * sx + b, j * sy + a))
    return w, h, cells


def _build_points(word: str) -> list[tuple]:
    """Sample points on every exposed face of every voxel (world coordinates)."""
    w, h, cells = _text_mask(word)
    pts: list[tuple] = []
    s = 5

    def add(fx: float, fy: float, fz: float, n: tuple, face: int) -> None:
        pts.append((fx - w / 2, h / 2 - fy, fz, n[0], n[1], n[2], face))

    def at(x: int, y: int) -> bool:
        return (x, y) in cells

    for x, y in sorted(cells):
        for i in range(s):
            for j in range(s):
                u = (i + 0.5) / s
                v = (j + 0.5) / s
                add(x + u, y + v, DEPTH / 2, (0, 0, 1), 1)
                add(x + u, y + v, -DEPTH / 2, (0, 0, -1), 1)
                dz = (v - 0.5) * DEPTH
                if not at(x - 1, y):
                    add(x, y + u, dz, (-1, 0, 0), 0)
                if not at(x + 1, y):
                    add(x + 1, y + u, dz, (1, 0, 0), 0)
                if not at(x, y - 1):
                    add(x + u, y, dz, (0, 1, 0), 0)
                if not at(x, y + 1):
                    add(x + u, y + 1, dz, (0, -1, 0), 0)
    return pts


def clean_word(text: str) -> str:
    """Uppercase, keep only glyphs the block font has, cap length. Fallback YTM."""
    out = "".join(c for c in (text or "").upper() if c in FONT7)[:12]
    return out or DEFAULT_WORD


_POINTS_CACHE: dict[str, list[tuple]] = {}


def _points(word: str) -> list[tuple]:
    pts = _POINTS_CACHE.get(word)
    if pts is None:
        pts = _build_points(word)
        _POINTS_CACHE[word] = pts
    return pts


def _js_round(v: float) -> int:
    return math.floor(v + 0.5)  # JS Math.round: halves toward +inf


def render(
    t: float,
    cols: int,
    rows: int,
    word: str = DEFAULT_WORD,
    zoom: float = 1.0,
) -> list[list[tuple[str, str]]]:
    """One frame at time `t` — rows of (style, char) cells."""
    cols = max(20, cols)
    rows = max(10, rows)
    word = clean_word(word)
    # Fit: keep the original proportions when there is room, scale down otherwise.
    fit = min(cols / REF_COLS, (rows - 6) / (REF_ROWS - 6))
    scale = SCALE * max(0.25, fit) * max(0.2, zoom)
    # Never let a long word overflow the width.
    word_w = max(1, len(word) * 6 - 1)
    scale = min(scale, cols * 0.94 / word_w)
    pts = _points(word)

    chars = [[" "] * cols for _ in range(rows)]
    styles = [[""] * cols for _ in range(rows)]
    zbuf = [[-1e30] * cols for _ in range(rows)]

    def put(x: int, y: int, z: float, ch: str, style: str) -> None:
        if 0 <= x < cols and 0 <= y < rows and z > zbuf[y][x]:
            zbuf[y][x] = z
            chars[y][x] = ch
            styles[y][x] = style

    def put_plain(x: int, y: int, ch: str, style: str) -> None:
        if 0 <= x < cols and 0 <= y < rows:
            chars[y][x] = ch
            styles[y][x] = style

    # Floor grid scrolling under the word.
    floor_style = f"fg:{PALETTE['g']}"
    for y in range(rows - 6, rows):
        k = y - (rows - 7)
        for x in range(cols):
            px = (x - cols / 2) / k
            if abs(px - _js_round(px / 4) * 4) < 0.18 or (y + int(t * 4)) % 3 == 0:
                put_plain(x, y, "·", floor_style)

    ay = math.sin(t * 0.9) * 0.62
    ax = 0.25 + math.sin(t * 0.6) * 0.12
    center_y = rows / 2 - 2

    cosy, siny = math.cos(ay), math.sin(ay)
    cosx, sinx = math.cos(ax), math.sin(ax)

    for px_, py, pz, nx, ny, nz, face in pts:
        # rotY then rotX (same for point and normal)
        x1 = px_ * cosy + pz * siny
        y1 = py
        z1 = -px_ * siny + pz * cosy
        X, Y, Z = x1, y1 * cosx - z1 * sinx, y1 * sinx + z1 * cosx

        nx1 = nx * cosy + nz * siny
        ny1 = ny
        nz1 = -nx * siny + nz * cosy
        NX, NY, NZ = nx1, ny1 * cosx - nz1 * sinx, ny1 * sinx + nz1 * cosx

        if NZ < -0.05:
            continue
        k = 48 / (48 - Z)
        sx = int(cols / 2 + X * scale * k)
        sy = int(center_y - Y * scale * 0.5 * k * 1.15)
        lit = 0.2 + 0.8 * max(0.0, NX * LIGHT[0] + NY * LIGHT[1] + NZ * LIGHT[2])
        b = min(7, int(lit * 7.99))
        ch = SHADE[min(3, int(lit * 4))]
        key = ("01234567" if face else "89abcdef")[b]
        put(sx, sy, Z, ch, f"fg:{PALETTE[key]}")

    # Coalesce runs of equal style into prompt_toolkit segments.
    out: list[list[tuple[str, str]]] = []
    for y in range(rows):
        row: list[tuple[str, str]] = []
        run_chars: list[str] = []
        run_style: str | None = None
        for x in range(cols):
            st = styles[y][x]
            if st == run_style:
                run_chars.append(chars[y][x])
            else:
                if run_style is not None:
                    row.append((run_style, "".join(run_chars)))
                run_chars = [chars[y][x]]
                run_style = st
        if run_style is not None:
            row.append((run_style, "".join(run_chars)))
        out.append(row)
    return out
