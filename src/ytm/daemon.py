"""ymd — daemon that owns the YouTube Music browser session.

The browser starts lazily: search works without it, playback commands
open the window (and keep you logged in via a persistent profile).
A single-instance flock prevents duplicate daemons/browsers.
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

from .player import CONTROL_JS, NEXT_JS, PREV_JS, STATE_JS
from .protocol import cache_dir, encode, log_path, profile_dir, socket_path
from .search import search_songs

VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
HOME_URL = "https://music.youtube.com"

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

    async def ensure_browser(self) -> None:
        if self.context is not None and not self._ctx_alive:
            # The window was closed — relaunch it on demand (profile keeps you signed in).
            await self._teardown_browser()
        if self.context is None:
            from playwright.async_api import async_playwright

            self.pw = await async_playwright().start()
            self.context = await self.pw.chromium.launch_persistent_context(
                str(profile_dir()),
                headless=False,
                args=[
                    "--autoplay-policy=no-user-gesture-required",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--disable-blink-features=AutomationControlled",
                ],
            )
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
            await self._import_session_cookies()
        if self.page is None or self.page.is_closed():
            pages = list(self.context.pages)
            page = next((p for p in pages if "music.youtube.com" in p.url), None)
            if page is None:
                page = pages[0] if pages else await self.context.new_page()
                if "music.youtube.com" not in page.url:
                    await page.goto(HOME_URL, wait_until="domcontentloaded", timeout=30000)
            self.page = page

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

        # Everything else talks to the browser.
        try:
            await self.ensure_browser()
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
            try:
                await self.page.wait_for_function(
                    "() => !!document.querySelector('video')", timeout=8000
                )
                await self.page.evaluate(
                    "() => { const v = document.querySelector('video');"
                    " if (v && v.paused) { const p = v.play();"
                    " if (p && p.catch) p.catch(() => {}); } }"
                )
            except Exception:  # noqa: BLE001 — player may still be loading
                pass
            await asyncio.sleep(0.3)
            return _ok(await self.page.evaluate(STATE_JS))

        if cmd == "open":
            await self.page.bring_to_front()
            return _ok()

        if "music.youtube.com" not in (self.page.url or ""):
            return _err("not_on_music", "the browser is not on YouTube Music")

        state = await self.page.evaluate(STATE_JS)
        if not state.get("loggedIn"):
            return _err("not_logged_in", "not signed in — finish sign-in in the YouTube Music window")

        if cmd == "status":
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

    # ---------- lifecycle ----------

    async def _shutdown_soon(self) -> None:
        await asyncio.sleep(0.3)  # let the reply flush first
        await self.shutdown()

    async def shutdown(self) -> None:
        log.info("shutting down")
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
