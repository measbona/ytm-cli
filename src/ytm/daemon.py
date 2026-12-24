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
import time

from . import auto, settings, update
from .player import (
    CONTROL_JS,
    DAEMON_INIT_JS,
    FADE_JS,
    NEXT_JS,
    PREV_JS,
    STATE_JS,
    VOLUME_JS,
)
from .protocol import cache_dir, encode, log_path, profile_dir, socket_path
from .search import search_songs

VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
HOME_URL = "https://music.youtube.com"

# Auto mode: fade the last seconds of a track out and the next one in.
FADE_SECS = 2
FADE_MS = FADE_SECS * 1000
AUTO_TICK = 0.5  # seconds between auto-mode state checks
AUTO_CACHE = 2.0  # seconds between state-file re-reads
AUTO_BACKOFF = 5.0  # seconds to wait after a failed auto-advance
AUTO_MAX_FAILS = 3  # consecutive failures before auto mode gives up
MEDIA_GRACE = 4.0  # seconds a fresh load gets before it counts as stuck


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


def _permission_hint(browser: str) -> str:
    """Remediation for a cookie store macOS won't let us read."""
    if sys.platform == "darwin":
        return (
            f"can't read {browser}'s cookie store — macOS blocks it without "
            "Full Disk Access. System Settings → Privacy & Security → Full "
            "Disk Access → add your terminal, then from that terminal run: "
            "ym quit && ym login"
        )
    return (
        f"can't read {browser}'s cookie store — check permissions on the "
        "browser's Cookies file, then run ym login again"
    )


class Daemon:
    def __init__(self) -> None:
        self.server = None
        self.lock = asyncio.Lock()
        self.pw = None
        self.context = None
        self.page = None
        self._ctx_alive = False
        self._visible = False  # current context was launched with a window
        self._awaiting_default: str | None = None  # default-browser sign-in in flight
        self._vol_hooked = False  # current document has the volume listener
        self.update_behind: int | None = None  # commits behind origin/main
        self._update_task: asyncio.Task | None = None
        # Auto mode (rule-based next-track selection)
        self._auto_task: asyncio.Task | None = None
        self._auto_state: dict = {"enabled": False}
        self._auto_cache_at: float = 0.0
        self._auto_transition: str = "volume"
        self._auto_current: str | None = None  # video_id we're watching
        self._auto_fading = False  # a fade-out is in flight
        self._auto_near_end = False  # our track is in its final seconds
        self._auto_fails = 0  # consecutive failed advances
        self._auto_backoff_until: float = 0.0
        # Media health watchdog: when the current load began, which video
        # already got its one reload attempt, and which one is dead.
        self._media_started_at: float = time.monotonic()
        self._media_reload_vid: str | None = None
        self._media_dead_vid: str | None = None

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

    async def _import_cookies(self) -> tuple[list[dict], str, str]:
        """(cookies, status, detail) from the default browser's cookie store."""
        from .cookies import import_session_cookies

        return await asyncio.to_thread(import_session_cookies)

    async def _inject_cookies(self, cookies: list[dict]) -> None:
        """Add cookies one by one: CDP rejects the whole batch if a single
        cookie is invalid."""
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

    async def _page_signed_in(self) -> bool:
        """Land on YouTube Music and report its signed-in flag."""
        try:
            if "music.youtube.com" not in (self.page.url or ""):
                await self.page.goto(
                    HOME_URL, wait_until="domcontentloaded", timeout=30000
                )
            else:
                await self.page.reload(wait_until="domcontentloaded", timeout=30000)
            state = await self.page.evaluate(STATE_JS)
            return bool(state.get("loggedIn"))
        except Exception:  # noqa: BLE001 — page mid-navigation; next poll retries
            return False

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
            return await self._play_video(vid)

        if cmd == "open":
            await self.page.bring_to_front()
            return _ok()

        # Auto mode: state file + optional start-kick; needs no page state
        # (but the browser is up by now, so `ym auto on` starts playing).
        if cmd == "auto":
            return await self._cmd_auto(req)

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
            state["auto"] = bool(self._auto_state.get("enabled"))
            return _ok(state)

        if state.get("state") == "idle":
            return _err("nothing_playing", "nothing is playing — press / to search")

        if cmd in ("play", "toggle"):
            # A dead element (error / metadata never arrived) ignores
            # play() silently — reload the track instead of no-op'ing.
            # toggle only recovers when it would start playback; pausing a
            # broken track works fine as-is.
            broken = int(state.get("err") or 0) > 0 or 0 <= int(
                state.get("ready", 4)
            ) < 1
            wants_play = cmd == "play" or state.get("state") == "paused"
            vid = state.get("videoId")
            if (
                broken
                and wants_play
                and time.monotonic() - self._media_started_at > MEDIA_GRACE
            ):
                if vid:
                    log.warning(
                        "media stuck (err=%s ready=%s) — reloading %s on %s",
                        state.get("err"), state.get("ready"), vid, cmd,
                    )
                    # play_video now verifies media came up: ok means it
                    # plays, an error is the honest "won't load" answer.
                    return await self._play_video(vid)
                # No track id to reload (the page lost it) — clean slate.
                log.warning("media stuck with no video id — back to home")
                await self.page.goto(
                    HOME_URL, wait_until="domcontentloaded", timeout=30000
                )
                self._media_started_at = time.monotonic()
                return _ok(await self.page.evaluate(STATE_JS))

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

    # ---------- playback ----------

    async def _play_video(self, vid: str, *, fade: bool = False) -> dict:
        """Navigate to a watch page and start it (shared by play/auto).

        `fade=True` (auto mode's volume transition) starts from silence and
        ramps up to the remembered level instead of hard-applying it.
        """
        self._media_started_at = time.monotonic()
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
            # Auto mode's fade-in starts from silence instead.
            try:
                if fade:
                    await self.page.evaluate(
                        FADE_JS, {"action": "in", "ms": FADE_MS}
                    )
                else:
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
        # Media must actually come up: poll briefly for metadata.  A
        # sourceless element reports "playing" while play() silently
        # no-ops — calling that ok would be fake success (the exact
        # "paused and I can't play it back" trap).
        try:
            await asyncio.sleep(0.3)
            deadline = time.monotonic() + 2.5
            while True:
                state = await self.page.evaluate(STATE_JS)
                if int(state.get("ready") or 0) >= 1 or int(state.get("err") or 0):
                    break
                if time.monotonic() >= deadline:
                    break
                await asyncio.sleep(0.4)
        except Exception as e:  # noqa: BLE001 — nav race, context died (ym login)
            return _err("control_failed", str(e) or type(e).__name__)

        if not started or state.get("state") == "idle":
            # No player on a watch page: age-restricted videos are walled
            # for signed-out sessions; anything else just failed to start.
            if not state.get("loggedIn"):
                return _err(
                    "sign_in_required",
                    "this video needs sign-in — run `ym login` and try again",
                )
            return _err("playback_failed", "the video did not start playing")
        video_err = int(state.get("err") or 0)
        if video_err or int(state.get("ready", -1)) < 1:
            if not state.get("loggedIn"):
                return _err(
                    "sign_in_required",
                    "this video needs sign-in — run `ym login` and try again",
                )
            if video_err:
                return _err("playback_failed", f"video error {video_err}")
            return _err("playback_failed", "the video did not start playing")
        # Grace for the media watchdog runs from here: play_video itself
        # took seconds, and metadata may still be a moment behind.
        self._media_started_at = time.monotonic()
        return _ok(state)

    # ---------- auto mode ----------

    def _refresh_auto_cache(self) -> None:
        """Re-read auto.json + the transition setting into the tick cache."""
        self._auto_state = auto.load()
        self._auto_transition = settings.load().get("transition", "volume")
        self._auto_cache_at = time.monotonic()

    async def _cmd_auto(self, req: dict) -> dict:
        """`ym auto …` / panel `g`: show, enable, add a pool, or clear.

        Runs under the command lock (held by dispatch), so state changes
        serialize with manual playback commands.
        """
        action = str(req.get("action") or "status")
        if action not in ("status", "on", "off", "toggle", "add", "clear"):
            return _err("bad_request", f"unknown auto action {action!r}")

        if action == "add":
            query = str(req.get("query") or "").strip()
            if not query:
                return _err("bad_request", "empty query — ym auto add <query>")
            items = await asyncio.to_thread(search_songs, query, auto.POOL_LIMIT)
            if not items:
                return _err("no_results", f"no songs found for {query!r}")

        state = auto.load()  # fresh read — commands are serialized anyway
        if action == "add":
            total = auto.add_pool(state, query, items)
            log.info("auto: pool %r added (%d items total)", query, total)
        elif action == "clear":
            auto.clear(state)
            log.info("auto: pools and history cleared")
        elif action in ("on", "off", "toggle"):
            state["enabled"] = (
                action == "on" if action in ("on", "off")
                else not state.get("enabled")
            )
            if not state["enabled"]:
                if self._auto_fading:
                    await self._fade("restore")
                    self._auto_fading = False
                # Drop the boundary signal too — a stale "near end" must
                # not make the next enable override a manual play.
                self._auto_near_end = False
            log.info("auto: %s", "enabled" if state["enabled"] else "disabled")
        auto.save(state)
        self._refresh_auto_cache()
        return _ok(auto.summary(state))

    async def _fade(self, action: str) -> None:
        """Run a page-side volume ramp ('out' | 'in' | 'restore'), best effort."""
        page = self.page
        if page is None or page.is_closed():
            return
        try:
            await page.evaluate(FADE_JS, {"action": action, "ms": FADE_MS})
        except Exception:  # noqa: BLE001 — mid-navigation; the next step fixes it
            pass

    async def _auto_loop(self) -> None:
        """Watch playback and advance by the saved rules — no AI involved."""
        while True:
            await asyncio.sleep(AUTO_TICK)
            try:
                await self._auto_tick()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 — the loop must never die
                log.exception("auto tick failed")

    async def _auto_tick(self) -> None:
        now = time.monotonic()
        if now - self._auto_cache_at >= AUTO_CACHE:
            self._refresh_auto_cache()
        state = self._auto_state
        if not state.get("enabled"):
            return
        page = self.page
        if page is None or page.is_closed():
            return
        try:
            st = await page.evaluate(STATE_JS)
        except Exception:  # noqa: BLE001 — page mid-navigation
            return
        if not isinstance(st, dict):
            return

        vid = st.get("videoId")
        pos = int(st.get("position") or 0)
        dur = int(st.get("duration") or 0)
        playing = st.get("state") == "playing"
        idle = st.get("state") == "idle"

        # Ads: freeze everything. A fade-out mid-flight must not leave the
        # break silent — snap the level back and wait it out.
        if st.get("ad"):
            if self._auto_fading:
                await self._fade("restore")
                self._auto_fading = False
                log.info("auto: ad detected — fade cancelled, waiting it out")
            return

        # A track we already gave up on: wait out the backoff, then move
        # on.  Checked BEFORE adoption so the dead page is never adopted
        # (and never gets a second reload it doesn't deserve).  If the
        # media healed meanwhile (network came back, user replayed it),
        # forget the verdict and carry on normally.
        if vid and self._media_dead_vid == vid:
            still_broken = int(st.get("err") or 0) > 0 or 0 <= int(
                st.get("ready", 4)
            ) < 1
            if not still_broken:
                self._media_dead_vid = None
            elif now >= self._auto_backoff_until:
                self._media_dead_vid = None
                self._auto_current = vid  # ours, so the advance won't yield
                await self._auto_advance(state)
                return
            else:
                return

        # Something else changed the track.  If OUR track was in its final
        # seconds, this is the player's own related-autoplay winning the
        # end-of-track race — not a human — so take over with our pick
        # instead of adopting.  Mid-track changes (manual next/prev, or
        # related-play after a manual start) are adopted: count the old
        # one as played, keep watching, our picks take over at its end.
        if vid and self._auto_current and vid != self._auto_current:
            if self._auto_fading or self._auto_near_end:
                log.info(
                    "auto: player auto-advanced at the boundary — taking over"
                )
                await self._auto_advance(state)
                return
            auto.mark_played(state, self._auto_current)
            auto.save(state)
            self._auto_current = vid
            self._auto_fading = False
            self._auto_near_end = False
            self._media_started_at = now  # fresh media — grace starts now
            log.info("auto: adopted external track %s", vid)
            return
        if vid and not self._auto_current:
            self._auto_current = vid  # daemon started mid-track
            self._media_started_at = now
            return
        if vid == self._auto_current:
            # Remember where our track is in its life — the flag above is
            # what tells a boundary autoplay apart from a human action.
            self._auto_near_end = dur > 0 and pos >= dur - FADE_SECS

        # Nothing loaded: start (or retry after a backoff).
        if idle or not vid:
            await self._auto_advance(state)
            return

        # Broken media (error, or metadata never arrived): the rest of this
        # tick's logic all needs a duration, so without this watchdog a dead
        # element hangs the rotation forever — and play() does nothing.
        if await self._auto_media_guard(state, st, vid, now):
            return

        # A user pause during the fade window: snap back, keep waiting.
        if self._auto_fading and not playing:
            await self._fade("restore")
            self._auto_fading = False
            return

        # Fade-out window: last FADE_SECS seconds, only while actually
        # playing, only if there IS a next track to fade into.
        if (
            playing
            and not self._auto_fading
            and self._auto_transition == "volume"
            and dur > 0
            and pos >= dur - FADE_SECS
            and pos < dur - 1
            and auto.peek(state) is not None
        ):
            await self._fade("out")
            self._auto_fading = True
            log.info("auto: fade-out at %ds/%ds", pos, dur)
            return

        # End of track. While a fade is running give it its final second;
        # otherwise advance as soon as the last second is reached (covers
        # players that pause-at-end as well as those that keep playing).
        if dur > 0 and pos >= dur - 1:
            if self._auto_fading and pos < dur and playing:
                return
            await self._auto_advance(state)

    async def _auto_media_guard(
        self, state: dict, st: dict, vid: str, now: float
    ) -> bool:
        """Recover from (or skip) a track whose media never comes up.

        Returns True when the tick should stop — the situation is being
        handled or needs a wait.  Sequence: give the load MEDIA_GRACE
        seconds, reload the watch page once, and if it's still dead count
        it like a failed play (history + strike + backoff) so the rotation
        moves on.  One broken track can never hang auto mode, and three
        strikes still disable the whole thing (probably a wall, not a blip).
        """
        broken = int(st.get("err") or 0) > 0 or 0 <= int(st.get("ready", 4)) < 1
        if not broken:
            # Healthy (again) — forget reload/dead state.  This also
            # self-heals: a track that was given up on but then loads
            # (network came back) simply plays on.
            self._media_reload_vid = None
            self._media_dead_vid = None
            return False

        if now - self._media_started_at <= MEDIA_GRACE:
            return True  # fresh load — give it a moment

        if self._media_reload_vid != vid:
            # One reload attempt: transient network blips recover here.
            self._media_reload_vid = vid
            self._media_started_at = now
            log.warning(
                "auto: media stuck (err=%s ready=%s) — reloading %s",
                st.get("err"), st.get("ready"), vid,
            )
            async with self.lock:
                await self._play_video(vid)
            self._auto_current = vid
            return True

        # Reload didn't help — dead track.  Count it as played + a strike,
        # then let the backoff run; the early check above advances next.
        log.warning("auto: media won't load — skipping %s", vid)
        auto.mark_played(state, vid)
        auto.save(state)
        self._media_dead_vid = vid
        self._auto_current = None
        self._auto_fails += 1
        # Fresh clock: `now` may predate a long reload attempt.
        self._auto_backoff_until = time.monotonic() + AUTO_BACKOFF
        await self._fade("restore")
        self._auto_fading = False
        self._auto_near_end = False
        if self._auto_fails >= AUTO_MAX_FAILS:
            state["enabled"] = False
            auto.save(state)
            self._refresh_auto_cache()
            log.warning(
                "auto: disabled after %s failed attempts", AUTO_MAX_FAILS
            )
        return True

    async def _auto_advance(self, state: dict) -> None:
        """Pick the next track by the rules and start it (under the lock)."""
        now = time.monotonic()
        if now < self._auto_backoff_until:
            return
        if self._auto_current:
            auto.mark_played(state, self._auto_current)
        item = auto.next_item(state)
        if item is None:
            auto.save(state)  # history may have been updated anyway
            return  # enabled but no pools — stay quiet
        auto.save(state)

        async with self.lock:
            # Re-check under the lock: a manual `ym play` may have started
            # something while we were deciding (we may have seen idle
            # mid-navigation).  If it did, yield — our pick goes back to
            # the front of the rotation instead of being lost.  Unless our
            # track was finishing: then anything new on screen is the
            # boundary race (related-autoplay), which we override.
            other = None
            try:
                if self.page is not None and not self.page.is_closed():
                    cur = await self.page.evaluate(STATE_JS)
                    if isinstance(cur, dict):
                        other = cur.get("videoId")
            except Exception:  # noqa: BLE001
                other = None
            boundary = self._auto_fading or self._auto_near_end
            if (
                other
                and other not in (self._auto_current, item["video_id"])
                and not boundary
            ):
                state["order"].insert(0, item["video_id"])
                auto.save(state)
                self._auto_current = other
                self._auto_fading = False
                self._auto_near_end = False
                log.info("auto: yielding to manual play (%s)", other)
                return
            res = await self._play_video(
                item["video_id"], fade=(self._auto_transition == "volume")
            )

        if res.get("ok"):
            self._auto_current = item["video_id"]
            self._auto_fails = 0
            self._auto_fading = False
            self._auto_near_end = False
            log.info("auto: next → %s — %s", item.get("title"), item.get("artist"))
            return

        # Failed (walled video, broken stream…): skip it, back off, and
        # give up entirely after a run of failures — probably a wall,
        # not a transient error.  Mark the page dead so the tick's early
        # check advances past it instead of re-adopting it.
        auto.mark_played(state, item["video_id"])
        auto.save(state)
        self._media_dead_vid = item["video_id"]
        self._auto_current = None
        self._auto_fails += 1
        # Fresh clock — `now` predates play_video, which can take seconds.
        self._auto_backoff_until = time.monotonic() + AUTO_BACKOFF
        await self._fade("restore")  # a fade-out may have left us at 0
        self._auto_fading = False
        self._auto_near_end = False
        log.warning(
            "auto: play failed (%s) — %s/%s consecutive",
            res.get("error"), self._auto_fails, AUTO_MAX_FAILS,
        )
        if self._auto_fails >= AUTO_MAX_FAILS:
            state["enabled"] = False
            auto.save(state)
            self._refresh_auto_cache()
            log.warning("auto: disabled after %s failed attempts", AUTO_MAX_FAILS)

    # ---------- login ----------

    async def _cmd_login(self) -> dict:
        """Log in by copying the session from the user's default browser.

        No sign-in window: the cookie import IS the login.  Profile already
        signed in → instant; the browser holds a session → imported silently;
        otherwise the default browser opens at music.youtube.com and
        `login_status` polls the cookie store until the sign-in lands there.
        """
        try:
            await self.ensure_browser()
        except Exception as e:  # noqa: BLE001
            return _err("browser_failed", str(e) or type(e).__name__)

        # Fast path: this profile is already signed in.
        try:
            if "music.youtube.com" in (self.page.url or ""):
                state = await self.page.evaluate(STATE_JS)
                if state.get("loggedIn"):
                    return _ok({"loggedIn": True, "via": "profile"})
        except Exception:  # noqa: BLE001 — page mid-navigation
            pass

        # Silent import: the session from whatever browser holds one.
        cookies, status, detail = await self._import_cookies()
        if status == "permission":
            return _err("cookie_permission", _permission_hint(detail))
        if status == "no_browser":
            return _err(
                "no_browser",
                "no Chrome/Brave/Edge/Chromium profile found — install one, "
                "sign into YouTube Music there, then run ym login again",
            )
        if status == "decrypt":
            return _err(
                "cookie_decrypt",
                "read the cookie store but couldn't decrypt it — allow the "
                "Keychain \u201cSafe Storage\u201d prompt and check Full Disk Access "
                "(README → Login), then run ym login again",
            )
        if cookies:
            await self._inject_cookies(cookies)
            if await self._page_signed_in():
                return _ok({"loggedIn": True, "via": "cookies"})

        # Not signed in yet — open the default browser and wait for it.
        from .cookies import default_browser, open_in_default_browser

        family, display = await asyncio.to_thread(default_browser)
        if family is None:
            return _err(
                "unsupported_browser",
                f"{display} can't be read from — sign into YouTube Music in "
                "Chrome/Brave/Edge/Chromium (make it the default browser), "
                "then run ym login again",
            )
        if self._awaiting_default:
            # Already opened once — don't spawn a second window.
            return _ok(
                {"loggedIn": False, "opened_default": True,
                 "browser": self._awaiting_default}
            )
        opened = await asyncio.to_thread(open_in_default_browser, HOME_URL)
        if not opened:
            return _err(
                "open_failed",
                f"couldn't open {display} — open {HOME_URL} in it, sign in, "
                "then run ym login again",
            )
        self._awaiting_default = display
        log.info("login: opened %s at %s, waiting for sign-in", display, HOME_URL)
        return _ok({"loggedIn": False, "opened_default": True, "browser": display})

    async def _cmd_login_status(self) -> dict:
        """Poll target for the CLI while the user signs in in their browser."""
        if not self._awaiting_default:
            # Nothing in flight — just report the profile's state.
            try:
                await self.ensure_browser()
                if "music.youtube.com" in (self.page.url or ""):
                    state = await self.page.evaluate(STATE_JS)
                    if state.get("loggedIn"):
                        return _ok({"loggedIn": True})
            except Exception:  # noqa: BLE001 — page mid-navigation
                pass
            return _ok({"loggedIn": False})

        # Default-browser mode: re-copy the cookie store each poll — the
        # sign-in happens out there, and this is how it travels over.
        try:
            await self.ensure_browser()
        except Exception as e:  # noqa: BLE001
            return _err("browser_failed", str(e) or type(e).__name__)
        cookies, status, _detail = await self._import_cookies()
        if status == "ok" and cookies:
            await self._inject_cookies(cookies)
            if await self._page_signed_in():
                log.info("login: signed in via %s", self._awaiting_default)
                self._awaiting_default = None
                return _ok({"loggedIn": True})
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
        for task in (self._update_task, self._auto_task):
            if task is not None:
                task.cancel()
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
    daemon._refresh_auto_cache()
    daemon._update_task = asyncio.create_task(daemon._update_loop())
    daemon._auto_task = asyncio.create_task(daemon._auto_loop())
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
