"""Interactive keybind panel — a neon remote control for YouTube Music.

Keys: Space play/pause · n next · p prev · / search · q quit
Search: type a query, Enter → 10-result list, ↑/↓ or 1-9,0 to pick, Enter plays.

Views: a compact now-playing ticker (status line + timestamp + key hints),
the search prompt, and the results list. Every view is drawn inside a neon frame.
"""

from __future__ import annotations

import asyncio
import time

from prompt_toolkit import Application
from prompt_toolkit.application import get_app
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.filters import Condition, has_focus
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import HSplit, Layout, Window
from prompt_toolkit.layout.containers import ConditionalContainer
from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl
from prompt_toolkit.styles import Style
from prompt_toolkit.utils import get_cwidth

from . import ascii_art, art, arts, settings
from .client import DaemonError, request
from .protocol import fmt_time
from .search_ui import render_results

MAX_RESULTS = 10
ART_W = 16
ART_H_SMALL = 4  # results preview

STYLE = Style.from_dict(
    {
        # frame & chrome
        "frame": "fg:#3d4a7a",
        "state": "bold #00ff88",
        "statepaused": "bold #ffcc33",
        "err": "bold #ff4d6d",
        "dim": "#5a68b8",
        "noten": "#00cccc",
        "sep": "#2c3766",
        # track info
        "track": "bold #00ffff",
        "artist": "bold #ff55ff",
        "album": "#8a94d6",
        # timestamp
        "time": "#00e0b0",
        # keys / notices
        "hint": "#5a68b8",
        "key": "bold #ff55ff",
        "notice": "bold #ffcc33",
        # search & results
        "prompt": "bold #ff55ff",
        "rowtitle": "#d6dcff",
        "rowartist": "#8a94d6",
        "sel": "bold #00ffff bg:#141d4a",
        "num": "#5a68b8",
        "inputline": "bg:#0e1538 fg:#00ffff",
    }
)


class PanelState:
    def __init__(self) -> None:
        self.mode = "panel"  # panel | search | results
        self.status: dict | None = None
        self.error: str | None = None  # status-level error (shown prominently)
        self.notice: str | None = None  # transient action feedback
        self.connecting = True
        self.query = ""
        self.results: list[dict] = []
        self.sel = 0
        self.loading = False
        self.art_view = False  # ASCII animation view (toggled with `a`)


def _friendly(e: Exception) -> str:
    if isinstance(e, DaemonError):
        return str(e)
    if isinstance(e, TimeoutError):
        return "timed out talking to the daemon"
    return f"connection error: {e}"


class Panel:
    def __init__(self) -> None:
        self.state = PanelState()
        self._search_gen = 0
        self._search_return_to = "panel"  # view to restore when input is cancelled
        self._input_kind = "search"       # "search" | "text" (shared input line)
        self._fetching = False
        self.settings = settings.load()   # {"text", "art_size", "art"} — persisted
        self.kb = KeyBindings()

        # multiline=False is essential: with the default (True), Enter inserts
        # a newline instead of calling accept_handler.
        self.search_buffer = Buffer(
            name="search", multiline=False, accept_handler=self._on_search_accept
        )
        self.main_control = FormattedTextControl(self._render, focusable=True, show_cursor=False)
        self.search_control = BufferControl(buffer=self.search_buffer)

        # Key bindings read the controls above, so register them afterwards.
        self._register_keys()

        main_window = Window(self.main_control, wrap_lines=False, dont_extend_height=True)
        search_window = ConditionalContainer(
            Window(self.search_control, height=1, style="class:inputline"),
            filter=Condition(lambda: self.state.mode in ("search", "text")),
        )

        self.app = Application(
            layout=Layout(HSplit([main_window, search_window])),
            key_bindings=self.kb,
            style=STYLE,
            full_screen=True,
            mouse_support=False,
        )

    # ---------- key bindings ----------

    def _register_keys(self) -> None:
        kb = self.kb
        st = self.state

        def mode(m: str):
            return Condition(lambda: st.mode == m)

        @kb.add("c-c")
        @kb.add("c-d")
        def _(event):
            event.app.exit()

        # panel mode — single-key remote control
        @kb.add(" ", filter=mode("panel"))
        def _(event):
            self._spawn(self._action("toggle"))

        @kb.add("n", filter=mode("panel"))
        def _(event):
            self._spawn(self._action("next"))

        @kb.add("p", filter=mode("panel"))
        def _(event):
            self._spawn(self._action("prev"))

        @kb.add("/", filter=mode("panel"))
        def _(event):
            self._enter_input("search")

        @kb.add("t", filter=mode("panel"))
        def _(event):
            if not arts.supports_text(str(self.settings.get("art") or "")):
                st.notice = "this art has no text"
                self._invalidate()
                return
            self._enter_input("text")

        @kb.add("x", filter=mode("panel"))
        def _(event):
            cur = str(self.settings.get("art") or arts.DEFAULT_ART)
            idx = arts.SLUGS.index(cur) if cur in arts.SLUGS else 0
            nxt = arts.SLUGS[(idx + 1) % len(arts.SLUGS)]
            self.settings = settings.update(art=nxt)
            st.notice = f"art: {arts.get_art(nxt).name}"
            self._invalidate()

        @kb.add("s", filter=mode("panel"))
        def _(event):
            sizes = ("small", "medium", "large")
            cur = self.settings.get("art_size", "small")
            nxt = sizes[(sizes.index(cur) + 1) % len(sizes)] if cur in sizes else "small"
            self.settings = settings.update(art_size=nxt)
            st.notice = f"art size: {nxt}"
            self._invalidate()

        # volume: - / + step by 10, m toggles mute
        @kb.add("-", filter=mode("panel"))
        def _(event):
            self._spawn(self._volume(delta=-10))

        @kb.add("+", filter=mode("panel"))
        @kb.add("=", filter=mode("panel"))
        def _(event):
            self._spawn(self._volume(delta=10))

        @kb.add("m", filter=mode("panel"))
        def _(event):
            self._spawn(self._volume(mute=True))

        @kb.add("g", filter=mode("panel"))
        def _(event):
            self._spawn(self._auto_toggle())

        @kb.add("q", filter=mode("panel"))
        def _(event):
            event.app.exit()

        @kb.add("a", filter=mode("panel"))
        def _(event):
            st.art_view = not st.art_view
            self._invalidate()

        # search prompt
        # `eager`: a lone Escape must fire NOW.  Without it the processor
        # waits (timeoutlen) for a possible second key — and prompt_toolkit's
        # default emacs bindings claim combos like ESC a (backward-sentence),
        # which would swallow the Escape and strand us in the input line.
        @kb.add("escape", filter=has_focus(self.search_buffer), eager=True)
        def _(event):
            st.mode = self._search_return_to
            st.notice = None
            event.app.layout.focus(self.main_control)
            self._invalidate()

        # results list
        @kb.add("up", filter=mode("results"))
        @kb.add("k", filter=mode("results"))
        def _(event):
            self._move_sel(-1)

        @kb.add("down", filter=mode("results"))
        @kb.add("j", filter=mode("results"))
        def _(event):
            self._move_sel(1)

        @kb.add("enter", filter=mode("results"))
        def _(event):
            self._spawn(self._play_selected())

        @kb.add("escape", filter=mode("results"), eager=True)
        def _(event):
            st.mode = "panel"
            st.notice = None
            self._invalidate()

        @kb.add("/", filter=mode("results"))
        def _(event):
            self._enter_input("search")

        for idx, key in enumerate(["1", "2", "3", "4", "5", "6", "7", "8", "9", "0"]):

            def make(i: int):
                def handler(event):
                    self._spawn(self._play_selected(i))

                return handler

            kb.add(key, filter=mode("results"))(make(idx))

    # ---------- geometry helpers ----------

    @staticmethod
    def _terminal_size() -> tuple[int, int]:
        try:
            size = get_app().output.get_size()
            return max(40, size.columns), max(12, size.rows)
        except Exception:  # noqa: BLE001 — app not running yet
            return 72, 24

    @classmethod
    def _cols(cls) -> int:
        return cls._terminal_size()[0]

    @staticmethod
    def _fit(segments: list[tuple[str, str]], width: int) -> list[tuple[str, str]]:
        """Truncate to `width` display columns, then pad with spaces."""
        out: list[tuple[str, str]] = []
        used = 0
        for style, text in segments:
            for ch in text:
                w = get_cwidth(ch)
                if used + w > width:
                    return out + ([("", " " * (width - used))] if used < width else [])
                out.append((style, ch))
                used += w
        if used < width:
            out.append(("", " " * (width - used)))
        return out

    @staticmethod
    def _frame(inner_rows: list[list[tuple[str, str]]], cols: int) -> list[tuple[str, str]]:
        inner_w = max(20, cols - 2)
        out: list[tuple[str, str]] = [
            ("class:frame", "╭" + "─" * inner_w + "╮"),
            ("", "\n"),
        ]
        for row in inner_rows:
            out.append(("class:frame", "│"))
            out += Panel._fit(row, inner_w)
            out.append(("class:frame", "│"))
            out.append(("", "\n"))
        out.append(("class:frame", "╰" + "─" * inner_w + "╯"))
        return out

    # ---------- rows ----------

    def _status_line(self, inner: int) -> list[tuple[str, str]]:
        """Line 1: state icon + track info, timestamp right-aligned."""
        st = self.state
        s = st.status
        state = (s or {}).get("state")

        if st.connecting and s is None and st.error is None:
            return [("class:dim", " ⏳  Starting daemon & browser…")]
        if st.error:
            return [("class:err", f" ⚠  {st.error}")]
        if s is None:
            return [("class:dim", " ⏳  Loading…")]
        if state == "idle" or (not s.get("title") and not s.get("position")):
            # idle, or an empty player (nothing actually loaded)
            row = [("class:dim", " ○  Ready to play — press / to search")]
            if s.get("loggedIn") is False:
                row.append(("class:dim", " · signed out — ym login"))
            if s.get("auto"):
                row.append(("class:notice", " · auto"))
            return row

        icon = "▶" if state == "playing" else "⏸"
        icon_cls = "state" if state == "playing" else "statepaused"
        left: list[tuple[str, str]] = [(f"class:{icon_cls}", f" {icon} ")]
        if state == "playing":
            left.append(("class:noten", "♪  "))
        head = s.get("title") or "…"
        if s.get("artist"):
            head += f" — {s['artist']}"
        if s.get("album"):
            head += f" · {s['album']}"
        left.append(("class:track", head))
        if s.get("err") or 0 <= int(s.get("ready", 4)) < 1:
            left.append(("class:err", " ⚠ media"))
        if s.get("loggedIn") is False:
            left.append(("class:dim", " · signed out — ym login"))
        if s.get("auto"):
            left.append(("class:notice", " · auto"))
        time_str = f" {fmt_time(s.get('position'))} / {fmt_time(s.get('duration'))} "
        # Truncate/pad the left side so the timestamp stays right-aligned.
        left_width = max(0, inner - len(time_str))
        return self._fit(left, left_width) + [("class:time", time_str)]

    def _hint_row(self, view: str = "panel", inner: int = 78) -> list[tuple[str, str]]:
        """Line 2: key hints — `a` flips views, `x` cycles the art piece,
        `-`/`+` step the volume and `m` mutes.

        The `t` (text) hint only appears for art that renders a customizable
        word; the scene pieces ignore it, so we don't advertise it.  On
        narrow terminals the least useful parts are shed until the row fits:
        size, the long play label, mute — then per view (the ticker keeps
        search + volume, the art view keeps the piece + text hints), with
        play/next/prev/quit never shed.
        """
        second = "back" if view == "art" else "art"
        hints: list[tuple[str, str]] = [
            ("Space", "play/pause"), ("n", "next"), ("p", "prev"),
            ("/", "search"), ("q", "quit"), ("a", second), ("x", "piece"),
            ("-/+", "vol"), ("m", "mute"), ("g", "auto"),
        ]
        if arts.supports_text(str(self.settings.get("art") or "")):
            hints.append(("t", "text"))
        hints.append(("s", "size"))

        def flatten() -> list[tuple[str, str]]:
            out: list[tuple[str, str]] = []
            for i, (k, h) in enumerate(hints):
                out.append(("class:key", (" " if i == 0 else "") + k))
                out.append(("class:hint", " " + h + (" · " if i < len(hints) - 1 else "")))
            return out

        def total(row: list[tuple[str, str]]) -> int:
            return sum(len(t) for _s, t in row)

        def drop(label: str) -> bool:
            for i, (_k, h) in enumerate(hints):
                if h == label:
                    hints.pop(i)
                    return True
            return False

        row = flatten()
        # Shed least-useful-first until the row fits.  Each view keeps its
        # own extras: the ticker keeps `search` + `vol`, the art view keeps
        # `piece` + `text` (they only make sense while the art is on screen).
        if view == "art":
            shed = ("size", "shorten", "mute", "auto", "vol", "search")
        else:
            shed = ("size", "shorten", "mute", "auto", "text", "piece")
        step = 0
        while total(row) > inner and step < len(shed):
            if shed[step] == "shorten":
                hints[0] = ("Space", "play")
            else:
                drop(shed[step])
            step += 1
            row = flatten()
        while total(row) > inner:
            # Never shed the core keys (play/next/prev/quit) — on a tiny
            # terminal an overlong row beats a panel you can't escape.
            core = {"play", "play/pause", "next", "prev", "quit"}
            for i in range(len(hints) - 1, -1, -1):
                if hints[i][1] not in core:
                    hints.pop(i)
                    break
            else:
                break
            row = flatten()
        return row

    def _update_row(self) -> list[tuple[str, str]] | None:
        """Persistent 'update available' row, from the daemon's git check.

        Separate from `state.notice` (transient keypress feedback) so it
        stays visible until the update is applied — the daemon re-checks
        after `update.sh` restarts it and the row disappears on its own.
        """
        s = self.state.status or {}
        behind = s.get("update")
        if not isinstance(behind, int) or behind <= 0:
            return None
        n = f"{behind} commit" + ("" if behind == 1 else "s")
        return [("class:notice", f" · update available ({n}) — run ./update.sh")]

    def _panel_rows(self, inner: int) -> list[list[tuple[str, str]]]:
        """Compact ticker: status line + key hints."""
        rows: list[list[tuple[str, str]]] = [
            self._status_line(inner),
            self._hint_row("panel", inner),
        ]
        update = self._update_row()
        if update:
            rows.append(update)
        if self.state.notice:
            rows.append([("class:notice", f" · {self.state.notice}")])
        return rows

    def _art_view_rows(self, cols: int, term_rows: int) -> list[list[tuple[str, str]]]:
        """The selected ASCII animation + the ticker strip underneath."""
        inner = cols - 2
        # Budget: frame(2) + status + hints + one blank line, plus whatever
        # extra rows (update label, notice) may appear under the strip.
        update = self._update_row()
        extra = (1 if update else 0) + (1 if self.state.notice else 0)
        art_rows = max(6, term_rows - 5 - extra)
        word = str(self.settings.get("text") or ascii_art.DEFAULT_WORD)
        zoom = ascii_art.ZOOMS.get(str(self.settings.get("art_size")), 0.55)
        slug = str(self.settings.get("art") or arts.DEFAULT_ART)
        frame = arts.render_art(
            slug, time.monotonic(), inner, art_rows, word=word, zoom=zoom
        )
        rows: list[list[tuple[str, str]]] = [list(r) for r in frame]
        rows.append([("", "")])
        rows.append(self._status_line(inner))
        rows.append(self._hint_row("art", inner))
        if update:
            rows.append(update)
        if self.state.notice:
            rows.append([("class:notice", f" · {self.state.notice}")])
        return rows

    @staticmethod
    def _search_rows() -> list[list[tuple[str, str]]]:
        return [
            [("class:prompt", " 🔍 SEARCH YOUTUBE MUSIC")],
            [("", "")],
            [("class:hint", " Type a query in the line below")],
            [
                ("class:hint", " "),
                ("class:key", "Enter"),
                ("class:hint", " search · "),
                ("class:key", "Esc"),
                ("class:hint", " cancel"),
            ],
        ]

    def _text_input_rows(self) -> list[list[tuple[str, str]]]:
        current = str(self.settings.get("text") or ascii_art.DEFAULT_WORD)
        return [
            [("class:prompt", " ✍  SET ART TEXT"), ("class:hint", f"  (current: {current})")],
            [("", "")],
            [("class:hint", " Type a word (A-Z, 0-9, up to 12 chars) in the line below")],
            [
                ("class:hint", " "),
                ("class:key", "Enter"),
                ("class:hint", " save · "),
                ("class:key", "Esc"),
                ("class:hint", " cancel"),
            ],
        ]

    # ---------- rendering ----------

    def _render(self) -> list[tuple[str, str]]:
        st = self.state
        cols = self._cols()
        inner = cols - 2

        if st.mode in ("search", "text"):
            rows = self._text_input_rows() if st.mode == "text" else self._search_rows()
            return self._frame(rows, cols)

        if st.mode == "results":
            art_lines = None
            reserve = False
            if st.results and 0 <= st.sel < len(st.results):
                sel_url = st.results[st.sel].get("art_url")
                if sel_url:
                    reserve = True
                    art.prefetch(sel_url, ART_W, ART_H_SMALL)
                    art_lines = art.get(sel_url, ART_W, ART_H_SMALL)
            rows = render_results(
                st, art_lines=art_lines, reserve_rail=reserve, width=inner
            )
            return self._frame(rows, cols)

        if st.art_view:
            return self._frame(
                self._art_view_rows(cols, self._terminal_size()[1]), cols
            )

        return self._frame(self._panel_rows(inner), cols)

    def _invalidate(self) -> None:
        try:
            self.app.invalidate()
        except Exception:  # noqa: BLE001 — app not running yet
            pass

    def _spawn(self, coro) -> None:
        try:
            self.app.create_background_task(coro)
        except Exception:  # noqa: BLE001
            asyncio.ensure_future(coro)

    # ---------- actions ----------

    def _absorb_status(self, data: dict) -> None:
        st = self.state
        st.status = data
        st.error = None

    def _enter_input(self, kind: str) -> None:
        """Open the shared input line as a search prompt or the art-text editor."""
        st = self.state
        self._input_kind = kind
        # Remember where we came from so Esc/cancel restores it (results or panel).
        self._search_return_to = st.mode if st.mode in ("panel", "results") else "panel"
        st.mode = kind  # "search" | "text"
        st.notice = None
        # Start empty — the header shows the current value; no accidental append.
        self.search_buffer.text = ""
        self.app.layout.focus(self.search_control)
        self._invalidate()

    def _on_search_accept(self, buffer) -> bool:
        st = self.state

        if self._input_kind == "text":
            # Art-text editor: apply + persist (empty input = cancel).
            typed = buffer.text.strip()
            st.mode = self._search_return_to
            self.app.layout.focus(self.main_control)
            if typed:
                self.settings = settings.update(
                    text=ascii_art.clean_word(typed)
                )
                st.notice = f"art text: {self.settings['text']}"
            self._invalidate()
            return True

        query = buffer.text.strip()
        if not query:
            st.mode = self._search_return_to
            self.app.layout.focus(self.main_control)
            self._invalidate()
            return True
        st.query = query
        st.mode = "results"
        st.loading = True
        st.results = []
        st.sel = 0
        st.error = None
        self.app.layout.focus(self.main_control)
        self._invalidate()
        self._search_gen += 1
        self._spawn(self._do_search(query, self._search_gen))
        return True

    def _move_sel(self, delta: int) -> None:
        st = self.state
        if not st.results:
            return
        st.sel = max(0, min(len(st.results) - 1, st.sel + delta))
        self._invalidate()

    async def _do_search(self, query: str, gen: int) -> None:
        st = self.state
        try:
            data = await asyncio.to_thread(request, "search", query=query, timeout=20)
            results = (data.get("results") or [])[:MAX_RESULTS]
        except (DaemonError, OSError) as e:
            if gen == self._search_gen:
                st.results = []
                st.error = _friendly(e)
        else:
            if gen == self._search_gen:
                st.results = results
                st.error = None
        finally:
            if gen == self._search_gen:
                st.loading = False
                self._invalidate()

    async def _action(self, cmd: str) -> None:
        st = self.state
        try:
            data = await asyncio.to_thread(request, cmd, timeout=15)
            self._absorb_status(data)
            st.notice = None
        except (DaemonError, OSError) as e:
            st.notice = _friendly(e)
        self._invalidate()

    async def _volume(self, delta: int = 0, mute: bool = False) -> None:
        """Step the level by `delta`, or toggle mute; shows the result."""
        st = self.state
        try:
            if mute:
                data = await asyncio.to_thread(
                    request, "volume", mute=True, timeout=10
                )
            else:
                data = await asyncio.to_thread(
                    request, "volume", delta=delta, timeout=10
                )
        except (DaemonError, OSError) as e:
            st.notice = _friendly(e)
        else:
            note = f"volume {data.get('volume', '?')}%"
            if data.get("muted"):
                note += " (muted)"
            st.notice = note
        self._invalidate()

    async def _auto_toggle(self) -> None:
        """Panel `g`: turn auto mode on/off; shows the result as a notice."""
        st = self.state
        try:
            data = await asyncio.to_thread(
                request, "auto", action="toggle", timeout=15
            )
        except (DaemonError, OSError) as e:
            st.notice = _friendly(e)
        else:
            pools = len(data.get("pools") or [])
            if data.get("enabled"):
                st.notice = f"auto on · {pools} pool{'s' if pools != 1 else ''}"
            else:
                st.notice = "auto off"
            # Pull a fresh status so the `· auto` badge shows (or clears)
            # immediately instead of on the next half-second poll.
            self._spawn(self._fetch_status())
        self._invalidate()

    async def _play_selected(self, index: int | None = None) -> None:
        st = self.state
        i = st.sel if index is None else index
        if i < 0 or i >= len(st.results):
            return
        picked = st.results[i]
        st.mode = "panel"
        st.notice = None
        self._invalidate()
        try:
            data = await asyncio.to_thread(
                request, "play_video", video_id=picked.get("video_id"), timeout=30
            )
            if data.get("state"):
                self._absorb_status(data)
        except (DaemonError, OSError) as e:
            st.notice = _friendly(e)
        self._invalidate()

    async def _fetch_status(self) -> None:
        st = self.state
        try:
            data = await asyncio.to_thread(request, "status", timeout=20)
            self._absorb_status(data)
        except DaemonError as e:
            st.status = None
            st.error = str(e)
        except (OSError, TimeoutError) as e:
            st.status = None
            st.error = _friendly(e)
        finally:
            st.connecting = False
            self._invalidate()

    async def _bg_fetch(self) -> None:
        try:
            await self._fetch_status()
        finally:
            self._fetching = False

    async def _refresh_loop(self) -> None:
        """Two-speed loop: status every 0.5s, screen redraws at 10fps (art spin)."""
        last_fetch = 0.0
        while True:
            try:
                st = self.state
                now = time.monotonic()
                if (
                    st.mode == "panel"
                    and not self._fetching
                    and now - last_fetch >= 0.5
                ):
                    last_fetch = now
                    self._fetching = True
                    self._spawn(self._bg_fetch())
                self._invalidate()
            except Exception:  # noqa: BLE001 — never let the loop die
                pass
            await asyncio.sleep(0.1)

    # ---------- entry point ----------

    async def _run(self) -> None:
        refresh = asyncio.create_task(self._refresh_loop())
        try:
            await self.app.run_async()
        finally:
            refresh.cancel()
            try:
                await refresh
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        print("panel closed · daemon still running (use `ym quit` to stop it)")


def run() -> None:
    asyncio.run(Panel()._run())
