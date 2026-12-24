"""ym — command-line interface. No subcommand opens the interactive panel."""

from __future__ import annotations

import argparse
import sys
import time

from . import __version__, arts, settings
from .ascii_art import ZOOMS, clean_word
from .client import DaemonError, request
from .protocol import fmt_time


def format_status(st: dict) -> str:
    state = st.get("state") or "idle"
    title = st.get("title") or "Unknown title"
    artist = st.get("artist") or ""
    head = f"{title} — {artist}" if artist else title
    if state == "idle":
        return "Nothing playing."
    icon = "▶" if state == "playing" else "⏸"
    line = f"{icon} {head}  {fmt_time(st.get('position'))}/{fmt_time(st.get('duration'))}"
    if st.get("err") or 0 <= int(st.get("ready", 4)) < 1:
        line += "  ⚠ media not loading — ym play reloads it"
    return line


def _cmd_status(_args) -> int:
    data = request("status")
    print(format_status(data))
    behind = data.get("update")
    if isinstance(behind, int) and behind > 0:
        n = f"{behind} commit" + ("" if behind == 1 else "s")
        print(f"update available ({n}) — run ./update.sh")
    return 0


def _cmd_toggle(_args) -> int:
    print(format_status(request("toggle")))
    return 0


def _cmd_pause(_args) -> int:
    print(format_status(request("pause")))
    return 0


def _cmd_play(args) -> int:
    query = " ".join(args.query).strip()
    if not query:  # `ym play` alone = resume
        print(format_status(request("play")))
        return 0
    data = request("search", query=query, timeout=20)
    results = data.get("results") or []
    if not results:
        print(f"no results for {query!r}", file=sys.stderr)
        return 1
    top = results[0]
    st = request("play_video", video_id=top["video_id"], timeout=30)
    print(format_status(st) if st.get("state") else f"▶ Playing: {top['title']}")
    return 0


def _cmd_next(_args) -> int:
    print(format_status(request("next")))
    return 0


def _cmd_prev(_args) -> int:
    print(format_status(request("prev")))
    return 0


def _cmd_search(args) -> int:
    query = " ".join(args.query).strip()
    data = request("search", query=query, timeout=20)
    results = data.get("results") or []
    if not results:
        print(f"no results for {query!r}")
        return 0
    for i, r in enumerate(results, start=1):
        line = f"{i:>2}. {r.get('title') or '?'}"
        if r.get("artist"):
            line += f" — {r['artist']}"
        if r.get("duration"):
            line += f"  [{r['duration']}]"
        print(line)
    return 0


def _cmd_open(_args) -> int:
    request("open")
    print("browser window shown — close it to return to background mode")
    return 0


def _cmd_login(_args) -> int:
    """Import the session from the default browser — no sign-in window.

    If the profile already holds a session this returns immediately; if the
    browser does, its cookies are copied over silently; otherwise the
    default browser opens at YouTube Music and we poll until the sign-in
    lands there.
    """
    data = request("login", timeout=60)
    if data.get("loggedIn"):
        if data.get("via") == "profile":
            print("already signed in ✓")
        else:
            print("signed in ✓ (session imported from your browser)")
        return 0
    print(
        f"opened {data.get('browser') or 'your default browser'} — "
        "sign in to YouTube Music there (waiting up to 3 minutes)…"
    )
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        time.sleep(1.5)
        try:
            st = request("login_status", timeout=15)
        except (DaemonError, TimeoutError, OSError):
            continue  # transient (page navigating, …) — keep polling
        if st.get("loggedIn"):
            print("signed in ✓")
            return 0
    print(
        "didn't detect a sign-in — finish signing in in the browser, then "
        "run ym login again (if it keeps timing out: allow the Keychain "
        "“Safe Storage” prompt and check Full Disk Access — README → Login)"
    )
    return 1


def _cmd_volume(args) -> int:
    """Show, set, step or mute the playback level (0..100, persisted)."""
    val = (args.value or "").strip().lower()
    if not val:
        data = request("volume", timeout=10)
    elif val in ("up", "+"):
        data = request("volume", delta=10, timeout=10)
    elif val in ("down", "-"):
        data = request("volume", delta=-10, timeout=10)
    elif val in ("mute", "unmute"):
        data = request("volume", **{val: True}, timeout=10)
    else:
        try:
            n = int(val)
        except ValueError:
            n = -1
        if not 0 <= n <= 100:
            print("usage: ym volume [0-100 | up | down | mute]", file=sys.stderr)
            return 2
        data = request("volume", value=n, timeout=10)
    out = f"volume: {data.get('volume', '?')}%"
    if data.get("muted"):
        out += " (muted)"
    if data.get("loaded") is False:
        out += " — will apply when something plays"
    print(out)
    return 0


def _cmd_quit(_args) -> int:
    try:
        request("shutdown", autostart=False, timeout=5)
    except DaemonError:
        print("ymd is not running")
        return 0
    print("stopped")
    return 0


def _cmd_set(args) -> int:
    cfg = settings.load()
    if args.key is None:
        print(f"text: {cfg['text']}")
        print(f"art_size: {cfg['art_size']}")
        print(f"art: {cfg['art']}")
        print(f"transition: {cfg['transition']}")
        return 0
    if args.key == "text":
        if not args.value:
            print("usage: ym set text <word>", file=sys.stderr)
            return 2
        cfg["text"] = clean_word(args.value)
    elif args.key == "art":
        if args.value not in arts.SLUGS:
            print(f"usage: ym set art <{'|'.join(arts.SLUGS)}>", file=sys.stderr)
            return 2
        cfg["art"] = args.value
    elif args.key == "transition":
        if args.value not in settings.TRANSITIONS:
            print(
                f"usage: ym set transition <{'|'.join(settings.TRANSITIONS)}>",
                file=sys.stderr,
            )
            return 2
        cfg["transition"] = args.value
    else:  # size
        if args.value not in ZOOMS:
            print(f"usage: ym set size <{'|'.join(ZOOMS)}>", file=sys.stderr)
            return 2
        cfg["art_size"] = args.value
    cfg = settings.save(cfg)
    print(
        f"text: {cfg['text']} · art_size: {cfg['art_size']} · art: {cfg['art']}"
        f" · transition: {cfg['transition']}"
    )
    return 0


def _format_auto(data: dict) -> str:
    on = "on" if data.get("enabled") else "off"
    pools = data.get("pools") or []
    if not pools:
        return f"auto: {on} · no pools — ym auto add <query>"
    names = ", ".join(f"{p['query']} ({p['count']})" for p in pools)
    out = (
        f"auto: {on} · pools: {names}"
        f" · rotation: {data.get('rotation', 0)}"
        f" · played: {data.get('history', 0)}"
    )
    nxt = data.get("next")
    if nxt and nxt.get("title"):
        line = f"next: {nxt['title']}"
        if nxt.get("artist"):
            line += f" — {nxt['artist']}"
        out += f"\n{line}"
    elif data.get("enabled"):
        out += "\nnext: (nothing to play — add a pool)"
    return out


def _cmd_auto(args) -> int:
    action = args.action or "status"
    if action == "add":
        query = " ".join(args.query or []).strip()
        if not query:
            print("usage: ym auto add <query>", file=sys.stderr)
            return 2
        data = request("auto", action="add", query=query, timeout=30)
    else:
        data = request("auto", action=action)
    print(_format_auto(data))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="ym",
        description="Control YouTube Music from your terminal. "
        "Run with no arguments for the interactive panel.",
    )
    p.add_argument("--version", action="version", version=f"ym {__version__}")
    sub = p.add_subparsers(dest="command")

    sub.add_parser("status", help="show what's playing")
    sub.add_parser("toggle", help="play/pause toggle")
    pl = sub.add_parser("play", help="resume, or search & play a query")
    pl.add_argument("query", nargs="*", help="search terms (omit to resume)")
    sub.add_parser("pause", help="pause")
    sub.add_parser("next", help="next track")
    sub.add_parser("prev", help="previous track")
    vol = sub.add_parser(
        "volume",
        help="show or change volume: 0-100, up, down, mute (saved)",
    )
    vol.add_argument("value", nargs="?", help="0-100 | up | down | mute")
    se = sub.add_parser("search", help="search songs (top 10)")
    se.add_argument("query", nargs="+", help="search terms")
    sub.add_parser("open", help="show the browser window (close it to go back to background)")
    sub.add_parser(
        "login",
        help="open the browser to sign in (optional — playback works without it)",
    )
    st = sub.add_parser(
        "set", help="show or change panel settings (persisted across sessions)"
    )
    st.add_argument(
        "key",
        nargs="?",
        choices=("text", "size", "art", "transition"),
        help="setting name",
    )
    st.add_argument("value", nargs="?", help="new value")
    au = sub.add_parser(
        "auto",
        help="automatic song selection — seed pools, shuffled, no AI",
    )
    au.add_argument(
        "action",
        nargs="?",
        choices=("on", "off", "add", "clear"),
        help="enable, disable, add a seed pool, or reset",
    )
    au.add_argument("query", nargs="*", help="seed query for `add`")
    sub.add_parser("quit", help="stop the daemon and close the browser")
    return p


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command is None:
        if not sys.stdout.isatty() or not sys.stdin.isatty():
            parser.print_help()
            print(
                "\nthe interactive panel needs a terminal — "
                "use one-shot commands (ym status, ym pause, …) here",
                file=sys.stderr,
            )
            raise SystemExit(2)
        from .panel import run

        run()
        return

    handlers = {
        "status": _cmd_status,
        "toggle": _cmd_toggle,
        "play": _cmd_play,
        "pause": _cmd_pause,
        "next": _cmd_next,
        "prev": _cmd_prev,
        "volume": _cmd_volume,
        "search": _cmd_search,
        "open": _cmd_open,
        "login": _cmd_login,
        "set": _cmd_set,
        "auto": _cmd_auto,
        "quit": _cmd_quit,
    }
    try:
        code = handlers[args.command](args)
    except DaemonError as e:
        print(f"error: {e}", file=sys.stderr)
        raise SystemExit(1) from None
    except TimeoutError:
        print("error: timed out talking to the daemon", file=sys.stderr)
        raise SystemExit(1) from None
    except OSError as e:
        print(f"error: {e}", file=sys.stderr)
        raise SystemExit(1) from None
    raise SystemExit(code)
