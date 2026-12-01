"""Neon-styled search results list (max 10 rows).

Returns *inner* rows (segment lists) — the panel wraps every view in the
shared frame, so no borders live here.
"""

from __future__ import annotations

RAIL_WIDTH = 18  # album art (16) + gap (2)

SEP = "─"


def _art_rail(art_lines, row_index: int, reserve: bool) -> list[tuple[str, str]]:
    """Left rail segments for this row: art line, blank space, or nothing."""
    if art_lines is not None and row_index < len(art_lines):
        return list(art_lines[row_index]) + [("", " " * 2)]
    if reserve:
        return [("", " " * RAIL_WIDTH)]
    return []


def _hint_rows() -> list[list[tuple[str, str]]]:
    return [
        [
            ("class:hint", " ↑/↓ select   "),
            ("class:key", "1-9,0"),
            ("class:hint", " pick   "),
            ("class:key", "Enter"),
            ("class:hint", " play   "),
            ("class:key", "/"),
            ("class:hint", " search again   "),
            ("class:key", "Esc"),
            ("class:hint", " back"),
        ]
    ]


def render_results(
    state,
    art_lines: list[list[tuple[str, str]]] | None = None,
    reserve_rail: bool = False,
    width: int = 40,
) -> list[list[tuple[str, str]]]:
    rows: list[list[tuple[str, str]]] = []

    # Header: art rail + query title
    header: list[tuple[str, str]] = []
    if art_lines is not None or reserve_rail:
        header += _art_rail(art_lines, 0, reserve_rail)
    header += [
        ("class:prompt", "🔍 RESULTS  "),
        ("class:track", f'"{state.query}"'),
    ]
    rows.append(header)

    if state.loading:
        row: list[tuple[str, str]] = []
        if art_lines is not None or reserve_rail:
            row += _art_rail(art_lines, 1, reserve_rail)
        row.append(("class:dim", " ⏳ Searching…"))
        rows.append(row)
        rows.append([("class:sep", SEP * max(10, width))])
        rows += _hint_rows()
        return rows

    if state.error:
        row = []
        if reserve_rail:
            row += [("", " " * RAIL_WIDTH)]
        row.append(("class:err", f" ⚠ {state.error}"))
        rows.append(row)
        rows.append([("class:sep", SEP * max(10, width))])
        return rows

    if not state.results:
        row = []
        if reserve_rail:
            row += [("", " " * RAIL_WIDTH)]
        row.append(("class:dim", " No results found."))
        rows.append(row)
        rows.append([("class:sep", SEP * max(10, width))])
        rows += _hint_rows()
        return rows

    for i, r in enumerate(state.results):
        selected = i == state.sel
        row = []
        # Art rail spans the first few rows of the list area; rows beyond the
        # art keep blank padding so the list column stays aligned.
        if art_lines is not None or reserve_rail:
            row += _art_rail(art_lines, i + 1, reserve_rail)
        marker = "▶" if selected else " "
        num = "0" if i == 9 else str(i + 1)
        style = "class:sel" if selected else "class:rowtitle"
        row.append((style, f" {marker} {num}. {r.get('title') or '?'}"))
        if r.get("artist"):
            artist_style = "class:sel" if selected else "class:rowartist"
            row.append((artist_style, f" — {r['artist']}"))
        if r.get("duration"):
            row.append(("class:num", f"  [{r['duration']}]"))
        rows.append(row)

    rows.append([("", "")])
    rows.append([("class:sep", SEP * max(10, width))])
    rows += _hint_rows()
    return rows
