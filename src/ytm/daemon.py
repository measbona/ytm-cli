"""ymd — daemon that owns the YouTube Music browser session.

The browser runs headless by default (no window, no dock icon): playback
happens invisibly and `search` never opens it at all. `ym login` and `ym open`
are the only commands that show a window — closing it returns to headless on
the next command. A single-instance flock prevents duplicate daemons/browsers.
"""

from __future__ import annotations

import asyncio
import fcntl
import json
import logging
import os
import re
import signal
import sys

from . import settings, update
from .player import (
    CONTROL_JS,
    DAEMON_INIT_JS,
    NEXT_JS,
    PREV_JS,
    STATE_JS,
    VOLUME_JS,
)
from .protocol import cache_dir, encode, log_path, profile_dir, socket_path
from .search import search_songs

VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
HOME_URL = "https://music.youtube.com"


def _default_ua() -> str:
    """A plain Chrome UA — headless Chromium's default one contains
    'HeadlessChrome' and trips YouTube's 'not optimized for your browser' wall."""
    os_part = (
        "Macintosh; Intel Mac OS X 10_15_7"
        if sys.platform == "darwin"
        else "X11; Linux x86_64"
    )
    return (
        f"Mozilla/5.0 ({os_part}) AppleWebKit/537.36 "
        f"(KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36"
    )


log = logging.getLogger("ymd")


def _ok(data=None) -> dict:
    return {"ok": True, "data": data or {}}


def _err(code: str, message: str) -> dict:
    return {"ok": False, "error": code, "message": message}


class Daemon:
    def __init__(self) -> None:
        self.server = None
        self.lock = asyncio.Lock()
        self.pw = None
        self.context = None
        self.page = None
        self._ctx_alive = False
        self._visible = False  # current context was launched with a window
        self._awaiting_login = False  # a visible login window is open, waiting for the user
        self._vol_hooked = False  # current document has the volume listener
        self.update_behind: int | None = None  # commits behind origin/main
        self._update_task: asyncio.Task | None = None

    # ---------- browser lifecycle ----------

    def _on_context_close(self, _context=None) -> None:
        # BrowserContext has no is_connected(); the close event is authoritative.
        self._ctx_alive = False
        log.info("browser window closed")

    async def _teardown_browser(self) -> None:
        try:
            if self.pw is not None:
                await self.pw.stop()
        except Exception:  # noqa: BLE001
            pass
        self.pw = None
        self.context = None
        self.page = None
        self._ctx_alive = False
        self._visible = False
        self._vol_hooked = False

    async def _import_session_cookies(self) -> None:
        """Copy the signed-in session from the user's real browser (Brave/Chrome).

        Google blocks sign-in from automation-driven browsers, so the session
        comes from the browser the user already uses instead. Cookies are added
        one by one: CDP rejects the whole batch if a single cookie is invalid.
        """
        try:
            from .cookies import import_session_cookies

            cookies = await asyncio.to_thread(import_session_cookies)
            added = 0
            failures: list[str] = []
            for c in cookies:
                try:
                    await self.context.add_cookies([c])
                    added += 1
                except Exception as e:  # noqa: BLE001 — skip rejected cookies
                    failures.append(
                        f"{c.get('name')}@{c.get('domain')} path={c.get('path')!r} "
                        f"expires={c.get('expires')} sameSite={c.get('sameSite')!r}: {e}"
                    )
            log.info("session: added %d/%d cookies", added, len(cookies))
            for f in failures[:5]:
                log.warning("cookie rejected: %s", f)
        except Exception:  # noqa: BLE001 — session import is best effort
            log.exception("session cookie import failed")

    async def ensure_browser(self, visible: bool = False) -> None:
        if self.context is not None and not self._ctx_alive:
            # The window was closed — relaunch it on demand (profile keeps you signed in).
            await self._teardown_browser()
        if self.context is not None and visible and not self._visible:
            # A real window was requested but we're headless — relaunch headed.
            await self._teardown_browser()
        if self.context is None:
            from playwright.async_api import async_playwright

            self.pw = await async_playwright().start()
            self.context = await self.pw.chromium.launch_persistent_context(
                str(profile_dir()),
                headless=not visible,
                user_agent=_default_ua(),
                # Playwright's headless defaults include --mute-audio — that
                # would silence playback, so strip just that one flag.
                ignore_default_args=["--mute-audio"],
                args=[
                    "--autoplay-policy=no-user-gesture-required",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--disable-blink-features=AutomationControlled",
                ],
            )
            self._visible = visible
            self._ctx_alive = True
            self.context.on("close", self._on_context_close)
            # Best-effort: mask the webdriver marker Google's sign-in checks for.
            try:
                await self.context.add_init_script(
                    "Object.defineProperty(navigator, 'webdriver',"
                    " {get: () => undefined});"
                )
            except Exception:  # noqa: BLE001
                pass
            # Keep the saved volume across track changes/ads (the player
            # resets its own level whenever media loads).
            try:
                await self.context.add_init_script(DAEMON_INIT_JS)
            except Exception:  # noqa: BLE001
                pass
            # NOTE: session cookies are only imported on `ym login` — never on a
            # routine launch (it can pop a Keychain prompt for no reason).
        if self.page is None or self.page.is_closed():
            pages = list(self.context.pages)
            page = next((p for p in pages if "music.youtube.com" in p.url), None)
            if page is None:
                page = pages[0] if pages else await self.context.new_page()
                if "music.youtube.com" not in page.url:
                    await page.goto(HOME_URL, wait_until="domcontentloaded", timeout=30000)
            self.page = page
            # Init scripts cover every document created after context launch;
            # the document already open at this point needs the hook directly.
            if not self._vol_hooked:
                try:
                    await self.page.evaluate(DAEMON_INIT_JS)
                    self._vol_hooked = True
                except Exception:  # noqa: BLE001 — page mid-navigation; retry later
                    pass
            # Reconcile the saved level with the page-side copy.  The
            # profile's localStorage survives restarts and is what playback
            # actually uses, so it wins; if it was never written (fresh
            # profile, hand-edited config) seed it from the config instead.
            try:
                saved = await self.page.evaluate(
                    "() => { try {"
                    " return localStorage.getItem('ymVolume');"
                    " } catch (e) { return null; } }"
                )
                n = None
                try:
                    if saved is not None:
                        n = max(0, min(100, int(float(saved))))
                except (TypeError, ValueError):
                    n = None
                if n is not None:
                    if n != int(settings.load().get("volume", 100)):
                        settings.update(volume=n)
                else:
                    vol = int(settings.load().get("volume", 100))
                    await self.page.evaluate(
                        "(n) => { try { localStorage.setItem('ymVolume',"
                        " String(n)); } catch (e) {} }",
                        vol,
                    )
            except Exception:  # noqa: BLE001 — best effort, page may be busy
                pass

    # ---------- command handling ----------

    async def handle(self, reader, writer) -> None:
        try:
            line = await asyncio.wait_for(reader.readline(), timeout=15)
            req = json.loads(line.decode("utf-8"))
            if not isinstance(req, dict):
                raise ValueError("request must be a JSON object")
        except Exception:
            req = {"cmd": "__bad__"}
        try:
            resp = await self.dispatch(req)
        except Exception as e:  # noqa: BLE001 — never kill the daemon on a bad command
            resp = _err("internal", str(e) or type(e).__name__)
        try:
            writer.write(encode(resp))
            await writer.drain()
        finally:
            try:
                writer.close()
            except Exception:
                pass

    async def dispatch(self, req: dict) -> dict:
        cmd = req.get("cmd")
        if not isinstance(cmd, str):
            return _err("bad_request", "missing command")
        if cmd == "ping":
            return _ok({"pid": os.getpid()})
        if cmd == "shutdown":
            asyncio.get_running_loop().create_task(self._shutdown_soon())
            return _ok()
        async with self.lock:
            try:
                return await self._run(cmd, req)
            except Exception as e:  # noqa: BLE001
                log.exception("command %s failed", cmd)
                return _err("internal", str(e) or type(e).__name__)

    async def _run(self, cmd: str, req: dict) -> dict:
        # Search never needs the browser.
        if cmd == "search":
            query = (req.get("query") or "").strip()
            if not query:
                return _err("bad_request", "empty search query")
            limit = max(1, min(int(req.get("limit") or 10), 10))
            results = await asyncio.to_thread(search_songs, query, limit)
            return _ok({"query": query, "results": results})

        # Login manages its own window (and must not disturb a sign-in page).
        if cmd == "login":
            return await self._cmd_login()
        if cmd == "login_status":
            return await self._cmd_login_status()

        # Everything else talks to the browser; only `open` needs a window.
        try:
            await self.ensure_browser(visible=cmd == "open")
        except Exception as e:  # noqa: BLE001 — chromium launch errors, closed window, …
            msg = str(e) or type(e).__name__
            code = "browser_closed" if "closed" in msg else "browser_failed"
            return _err(code, msg)

        if cmd == "play_video":
            vid = str(req.get("video_id") or "")
            if not VIDEO_ID_RE.match(vid):
                return _err("bad_request", f"invalid video id {vid!r}")
            await self.page.goto(
                f"{HOME_URL}/watch?v={vid}", wait_until="domcontentloaded", timeout=30000
            )
            started = True
            try:
                await self.page.wait_for_function(
                    "() => !!document.querySelector('video')", timeout=8000
                )
                await self.page.evaluate(
                    "() => { const v = document.querySelector('video');"
                    " if (v && v.paused) { const p = v.play();"
                    " if (p && p.catch) p.catch(() => {}); } }"
                )
                # A fresh context starts at 100% — re-apply the saved level
                # (mute state is left alone: a muted session stays muted).
                try:
                    vol = int(settings.load().get("volume", 100))
                    await self.page.evaluate(
                        VOLUME_JS, {"action": "apply", "value": vol}
                    )
                except Exception:  # noqa: BLE001 — volume is best effort
                    pass
            except Exception:  # noqa: BLE001 — no player appeared (sign-in wall?)
                started = False
            # Give the player bar a moment to show the title (ads/consent
            # pages can leave it empty) — but never fail over this.
            try:
                await self.page.wait_for_function(
                    "() => { const t = document.querySelector("
                    "'ytmusic-player-bar #title, ytmusic-player-bar .title');"
                    " return !!(t && t.textContent.trim()); }",
                    timeout=5000,
                )
            except Exception:  # noqa: BLE001
                pass
            await asyncio.sleep(0.3)
            state = await self.page.evaluate(STATE_JS)
            if not started or state.get("state") == "idle":
                # No player on a watch page: age-restricted videos are walled
                # for signed-out sessions; anything else just failed to start.
                if not state.get("loggedIn"):
                    return _err(
                        "sign_in_required",
                        "this video needs sign-in — run `ym login` and try again",
                    )
                return _err("playback_failed", "the video did not start playing")
            video_err = await self.page.evaluate(
                "() => { const v = document.querySelector('video');"
                " return v && v.error ? v.error.code : 0; }"
            )
            if video_err:
                if not state.get("loggedIn"):
                    return _err(
                        "sign_in_required",
                        "this video needs sign-in — run `ym login` and try again",
                    )
                return _err("playback_failed", f"video error {video_err}")
            return _ok(state)

        if cmd == "open":
            await self.page.bring_to_front()
            return _ok()

        if "music.youtube.com" not in (self.page.url or ""):
            return _err("not_on_music", "the browser is not on YouTube Music")

        # Volume works even with nothing loaded (the level is remembered and
        # applied when the next track starts), so it precedes the idle gate.
        if cmd == "volume":
            return await self._cmd_volume(req)

        # Signed-out playback is fully supported — login is optional.
        state = await self.page.evaluate(STATE_JS)

        if cmd == "status":
            state["update"] = self.update_behind
            return _ok(state)

        if state.get("state") == "idle":
            return _err("nothing_playing", "nothing is playing — press / to search")

        if cmd in ("toggle", "play", "pause"):
            res = await self.page.evaluate(CONTROL_JS, cmd)
            if not res.get("ok"):
                return _err(
                    res.get("error") or "control_failed",
                    res.get("message") or "player control failed",
                )
            return _ok(await self.page.evaluate(STATE_JS))

        if cmd in ("next", "prev"):
            js = NEXT_JS if cmd == "next" else PREV_JS
            res = await self.page.evaluate(js)
            if not res.get("ok"):
                return _err(
                    res.get("error") or "control_failed",
                    res.get("message") or "player control failed",
                )
            await asyncio.sleep(0.5)
            return _ok(await self.page.evaluate(STATE_JS))

        return _err("bad_request", f"unknown command: {cmd}")

    # ---------- volume ----------

    async def _cmd_volume(self, req: dict) -> dict:
        """Get/set the playback level (0..100), step it, or toggle mute.

        Reads and writes `video.volume` when a player is loaded; with nothing
        loaded the saved level is used instead and applied on the next track,
        so `ym volume 40` before pressing play still works.
        """
        cfg = settings.load()
        stored = int(cfg.get("volume", 100))

        raw = req.get("value")
        if raw is not None:
            try:
                value = int(raw)
            except (TypeError, ValueError):
                return _err("bad_request", f"volume must be 0-100, got {raw!r}")
            action = "set"
        elif req.get("delta"):
            try:
                value = int(req["delta"])
            except (TypeError, ValueError):
                return _err("bad_request", "delta must be an integer")
            action = "delta"
        elif req.get("mute") or req.get("unmute"):
            value = None
            action = "mute" if req.get("mute") else "unmute"
        else:
            value = None
            action = "get"

        try:
            res = await self.page.evaluate(
                VOLUME_JS, {"action": action, "value": value, "stored": stored}
            )
        except Exception as e:  # noqa: BLE001 — page mid-navigation
            return _err("control_failed", str(e) or type(e).__name__)

        has = bool(res.get("has_player"))
        if not res.get("ok"):
            return _err("control_failed", res.get("error") or "volume control failed")

        # An idle <video> exists before any track is loaded and reports the
        # default 100%; until media loads, the remembered page-side level is
        # the truth (config.json is only its mirror).  `set`/`delta`/`mute`/
        # `unmute` are already applied + remembered page-side by VOLUME_JS —
        # take its result as final (never apply a step twice).
        loaded = has and bool(res.get("loaded"))
        raw = res.get("volume")
        muted = bool(res.get("muted"))
        ls = res.get("saved")
        try:
            ls = max(0, min(100, int(ls))) if ls is not None else None
        except (TypeError, ValueError):
            ls = None
        idle = ls if ls is not None else stored  # level to report when unloaded

        if action in ("set", "delta"):
            if raw is not None:
                vol = max(0, min(100, int(raw)))
            elif action == "delta":  # nothing applied it page-side (unreachable)
                vol = max(0, min(100, stored + int(value)))
            else:
                vol = max(0, min(100, int(value)))
        else:  # get / mute / unmute — report the level, don't change it
            vol = int(raw) if (loaded and raw is not None) else idle

        if action in ("set", "delta"):
            if vol != stored:
                settings.update(volume=vol)  # fresh read — don't clobber other keys
        elif ls is not None and ls != stored:
            # Self-heal: something page-side (a slider drag, an older build
            # rewriting the config) moved the remembered level — mirror it.
            settings.update(volume=ls)
        return _ok({"volume": vol, "muted": muted, "has_player": has,
                    "loaded": loaded})

    # ---------- login ----------

    async def _cmd_login(self) -> dict:
        """The one command that shows a window: sign in, optionally via cookie import.

        Fast path: if the profile is already signed in, reply immediately
        without opening anything. Otherwise relaunch headed, try the silent
        cookie import, and — if that isn't enough — leave the window up so the
        user can sign in by hand (the CLI then polls `login_status`).
        """
        try:
            await self.ensure_browser()
            if "music.youtube.com" in (self.page.url or ""):
                state = await self.page.evaluate(STATE_JS)
                if state.get("loggedIn"):
                    return _ok({"loggedIn": True})
        except Exception:  # noqa: BLE001 — fall through to the visible flow
            pass

        try:
            await self.ensure_browser(visible=True)
        except Exception as e:  # noqa: BLE001
            return _err("browser_failed", str(e) or type(e).__name__)

        # Never touch the page mid-sign-in (user may be on accounts.google.com).
        if "music.youtube.com" in (self.page.url or ""):
            await self._import_session_cookies()
            try:
                await self.page.reload(wait_until="domcontentloaded", timeout=30000)
            except Exception:  # noqa: BLE001
                pass
            try:
                state = await self.page.evaluate(STATE_JS)
                if state.get("loggedIn"):
                    return _ok({"loggedIn": True})
            except Exception:  # noqa: BLE001
                pass
            try:
                await self.page.bring_to_front()
            except Exception:  # noqa: BLE001
                pass
        self._awaiting_login = True
        return _ok({"loggedIn": False, "awaiting_user": True})

    async def _cmd_login_status(self) -> dict:
        """Poll target for the CLI while the user signs in the visible window."""
        try:
            await self.ensure_browser()  # relaunch headless if the window was closed
        except Exception as e:  # noqa: BLE001
            return _err("browser_failed", str(e) or type(e).__name__)
        try:
            if "music.youtube.com" in (self.page.url or ""):
                state = await self.page.evaluate(STATE_JS)
                if state.get("loggedIn"):
                    self._awaiting_login = False
                    return _ok({"loggedIn": True})
        except Exception:  # noqa: BLE001 — page mid-navigation
            pass
        if self._awaiting_login and not self._visible:
            # The login window was closed before the sign-in finished.
            return _ok({"loggedIn": False, "window_closed": True})
        return _ok({"loggedIn": False})

    # ---------- lifecycle ----------

    async def _update_loop(self) -> None:
        """Re-check how far behind origin/main we are, then every 6 hours.

        Feeds the `update` field of `status`: the panel renders a label and
        `ym status` a line when it's > 0.  Runs in a thread — a slow or
        blocked fetch never stalls the command loop — and every failure
        just means "unknown" (no label).
        """
        while True:
            try:
                behind = await asyncio.to_thread(update.check_behind)
            except Exception:  # noqa: BLE001 — the checker must never die
                behind = None
            if behind != self.update_behind:
                log.info(
                    "update check: %s",
                    "unknown" if behind is None else f"{behind} behind origin/main",
                )
            self.update_behind = behind
            await asyncio.sleep(update.CHECK_INTERVAL)

    async def _shutdown_soon(self) -> None:
        await asyncio.sleep(0.3)  # let the reply flush first
        await self.shutdown()

    async def shutdown(self) -> None:
        log.info("shutting down")
        if self._update_task is not None:
            self._update_task.cancel()
        try:
            if self._ctx_alive and self.context is not None:
                await self.context.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            if self.pw is not None:
                await self.pw.stop()
        except Exception:  # noqa: BLE001
            pass
        if self.server is not None:
            self.server.close()
        try:
            os.unlink(socket_path())
        except OSError:
            pass
        os._exit(0)




async def amain() -> None:
    logging.basicConfig(
        filename=str(log_path()),
        filemode="a",
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    # Single instance: an exclusive flock lives for the process lifetime.
    lock_fd = os.open(str(cache_dir() / "ymd.lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(lock_fd)
        sys.exit(0)  # another daemon is already running

    sock = socket_path()
    try:
        os.unlink(sock)  # stale socket from a crashed daemon (we hold the lock)
    except FileNotFoundError:
        pass

    daemon = Daemon()
    daemon._update_task = asyncio.create_task(daemon._update_loop())
    server = await asyncio.start_unix_server(daemon.handle, path=sock, backlog=8)
    daemon.server = server
    try:
        os.chmod(sock, 0o600)
    except OSError:
        pass

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, lambda: loop.create_task(daemon.shutdown()))

    log.info("daemon ready (pid %s)", os.getpid())
    async with server:
        await server.serve_forever()


def main() -> None:
    try:
        asyncio.run(amain())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
