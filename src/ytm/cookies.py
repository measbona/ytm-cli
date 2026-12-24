"""Import the signed-in YouTube/Google session from the local Brave/Chromium profile.

Google refuses sign-in from automation-driven browsers ("This browser or app
may not be secure"), so instead of signing in inside Playwright's Chromium we
copy the session cookies from the browser the user already uses.

Cookie values are AES-128-CBC (v10/v11) with a key derived via PBKDF2-SHA1.
The password is auto-detected per database: the classic "peanuts" default
first, then the platform key store (Keychain on macOS, Secret Service on
Linux).
"""

from __future__ import annotations

import logging
import os
import platform
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time
from datetime import datetime, timedelta, timezone

log = logging.getLogger("ymd.cookies")

CHROME_EPOCH = datetime(1601, 1, 1, tzinfo=timezone.utc)

IS_MACOS = platform.system() == "Darwin"

# Browser cookie stores.  Probed by DIRECT PATH only — never by directory
# listing: macOS TCC blocks readdir for non-privileged processes (that was
# the "no database found" bug), while stat/open on a known path works once
# Full Disk Access is granted.  (family, display name, roots)
_BROWSERS = [
    ("brave", "Brave", [
        "~/Library/Application Support/BraveSoftware/Brave-Browser",
        "~/.config/BraveSoftware/Brave-Browser",
        "~/snap/brave/current/.config/BraveSoftware/Brave-Browser",
    ]),
    ("chrome", "Chrome", [
        "~/Library/Application Support/Google/Chrome",
        "~/.config/google-chrome",
        "~/snap/google-chrome/current/.config/google-chrome",
    ]),
    ("chromium", "Chromium", [
        "~/Library/Application Support/Chromium",
        "~/.config/chromium",
        "~/snap/chromium/current/.config/chromium",
    ]),
    ("edge", "Edge", [
        "~/Library/Application Support/Microsoft Edge",
        "~/.config/microsoft-edge",
    ]),
]
_PROFILES = ("Default", "Profile 1", "Profile 2", "Profile 3")

# Supported families (Chromium-family cookie encryption only).
_SUPPORTED = {fam for fam, _n, _r in _BROWSERS}

# macOS bundle ids → (family | None, display name).  None family =
# unsupported browser (its cookies can't be read).
_BUNDLE_IDS = {
    "com.brave.browser": ("brave", "Brave"),
    "com.google.chrome": ("chrome", "Chrome"),
    "com.google.chrome.canary": ("chrome", "Chrome Canary"),
    "org.chromium.chromium": ("chromium", "Chromium"),
    "com.microsoft.edgemac": ("edge", "Edge"),
    "com.microsoft.msedge": ("edge", "Edge"),
    "com.apple.safari": (None, "Safari"),
    "org.mozilla.firefox": (None, "Firefox"),
    "company.thebrowser.Browser": ("brave", "Arc"),  # Arc: Chromium cookies
}
# Linux .desktop stem → (family | None, display name)
_DESKTOP_IDS = {
    "brave-browser": ("brave", "Brave"),
    "brave-browser-beta": ("brave", "Brave"),
    "google-chrome": ("chrome", "Chrome"),
    "google-chrome-stable": ("chrome", "Chrome"),
    "chromium": ("chromium", "Chromium"),
    "chromium-browser": ("chromium", "Chromium"),
    "microsoft-edge": ("edge", "Edge"),
    "firefox": (None, "Firefox"),
    "firefox-esr": (None, "Firefox"),
    "safari": (None, "Safari"),
}

_default_cache: tuple[str | None, str] | None = None

# macOS Keychain items holding each browser's "safe storage" passphrase.
_KEYCHAIN_ITEMS = {
    "Brave": ("Brave Safe Storage", "Brave"),
    "Chrome": ("Chrome Safe Storage", "Chrome"),
    "Chromium": ("Chromium Safe Storage", "Chromium"),
}

# Only cookies relevant to the YouTube Music session are imported.
_SCOPE = "(host_key GLOB '*youtube.com' OR host_key GLOB '*google.com')"


def default_browser() -> tuple[str | None, str]:
    """The OS default browser as (family, display name).

    family is a _BROWSERS family, or None when unsupported/undetectable
    (display still names it, for the error message).
    """
    global _default_cache
    if _default_cache is not None:
        return _default_cache

    def done(result: tuple[str | None, str]) -> tuple[str | None, str]:
        global _default_cache
        _default_cache = result
        return result

    bundle = None
    if IS_MACOS:
        try:
            res = subprocess.run(
                [
                    "defaults", "read",
                    "com.apple.LaunchServices/com.apple.launchservices.secure",
                    "LSHandlers",
                ],
                capture_output=True, text=True, timeout=5,
            )
            if res.returncode == 0:
                for block in res.stdout.split("},"):
                    if not re.search(r"LSHandlerURLScheme\s*=\s*\"?https\"?", block):
                        continue
                    bm = re.search(r"LSHandlerBundleID\s*=\s*\"?([^\";\n]+?)\"?\s*;", block)
                    if bm:
                        bundle = bm.group(1)
                        break
                    # The entry's own RoleAll is the LAST one: a nested
                    # LSHandlerPreferredVersions block carries its own
                    # (version-number) RoleAll first.
                    roles = re.findall(
                        r"LSHandlerRoleAll\s*=\s*\"?([^\";\n]+?)\"?\s*;", block
                    )
                    if roles:
                        bundle = roles[-1]
                        break
        except Exception as e:  # noqa: BLE001 — detection is best effort
            log.debug("default browser detection failed: %r", e)
        if bundle:
            if bundle in _BUNDLE_IDS:
                return done(_BUNDLE_IDS[bundle])
            # Unknown bundle: guess from the id, mark unsupported.
            return done((None, bundle.rsplit(".", 1)[-1].capitalize()))
    else:
        try:
            res = subprocess.run(
                ["xdg-settings", "get", "default-web-browser"],
                capture_output=True, text=True, timeout=5,
            )
            if res.returncode == 0:
                stem = res.stdout.strip().removesuffix(".desktop")
                if stem in _DESKTOP_IDS:
                    return done(_DESKTOP_IDS[stem])
                if stem:
                    return done((None, stem))
        except Exception as e:  # noqa: BLE001
            log.debug("default browser detection failed: %r", e)
    return done((None, "your browser"))


def find_cookie_dbs() -> list[str]:
    """Cookie databases to import from, default browser first.

    Direct-path probing only (see _BROWSERS): a blocked directory listing
    must not hide files we could still open.
    """
    fam, _ = default_browser()
    out: list[str] = []
    order = sorted(
        range(len(_BROWSERS)),
        key=lambda i: (0 if _BROWSERS[i][0] == fam else 1, i),
    )
    for i in order:
        _fam, _name, roots = _BROWSERS[i]
        for root in roots:
            for prof in _PROFILES:
                path = os.path.join(os.path.expanduser(root), prof, "Cookies")
                try:
                    if os.path.exists(path):
                        out.append(path)
                except OSError:
                    pass
    return out


def open_in_default_browser(url: str) -> bool:
    """Open a URL in the user's default browser (best effort)."""
    cmd = ["open", url] if IS_MACOS else ["xdg-open", url]
    try:
        subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True
    except OSError as e:
        log.debug("cannot open browser: %r", e)
        return False


def _browser_name(path: str) -> str:
    for _fam, name, roots in _BROWSERS:
        if any(token in path for token in (roots[0].split("/")[-1],)):
            return name
    for token, name in (
        ("BraveSoftware", "Brave"), ("Google/Chrome", "Chrome"),
        ("Microsoft Edge", "Edge"), ("Chromium", "Chromium"),
    ):
        if token in path:
            return name
    return "your browser"


def _keychain_passwords() -> list[bytes]:
    """macOS: read each browser's passphrase from the Keychain."""
    out: list[bytes] = []
    for service, account in _KEYCHAIN_ITEMS.values():
        try:
            res = subprocess.run(
                ["security", "find-generic-password", "-w", "-s", service, "-a", account],
                capture_output=True,
                timeout=5,
            )
        except Exception as e:  # noqa: BLE001 — keychain is optional
            log.debug("keychain lookup %s failed: %r", service, e)
            continue
        if res.returncode == 0 and res.stdout:
            out.append(res.stdout.strip())
    return out


def _secret_service_passwords() -> list[bytes]:
    """Linux: read 'safe storage' secrets from the Secret Service (DBus)."""
    out: list[bytes] = []
    try:
        import secretstorage

        bus = secretstorage.dbus_init()
        collection = secretstorage.get_default_collection(bus)
        if collection.is_locked():
            collection.unlock()
        for item in collection.get_all_items():
            label = item.get_label().lower()
            if "safe storage" in label or "brave" in label:
                out.append(item.get_secret())
    except Exception as e:  # noqa: BLE001 — keyring is optional
        log.debug("keyring unavailable: %r", e)
    return out


def _candidate_passwords() -> list[bytes]:
    passwords: list[bytes] = [b"peanuts"]
    if IS_MACOS:
        passwords.extend(_keychain_passwords())
    else:
        passwords.extend(_secret_service_passwords())
    # de-dup, keep order
    seen: set[bytes] = set()
    out = []
    for p in passwords:
        if p not in seen:
            seen.add(p)
            out.append(p)
    return out


def _derive(password: bytes) -> bytes:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

    # Chrome/Brave on macOS use 1003 PBKDF2 rounds; Linux uses 1.
    iterations = 1003 if IS_MACOS else 1
    kdf = PBKDF2HMAC(algorithm=hashes.SHA1(), length=16, salt=b"saltysalt", iterations=iterations)
    return kdf.derive(password)


def _cbc_decrypt(key: bytes, ct: bytes, iv: bytes) -> bytes | None:
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    try:
        dec = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
        return dec.update(ct) + dec.finalize()
    except Exception:  # noqa: BLE001
        return None


def _unpad(plain: bytes) -> bytes | None:
    pad = plain[-1]
    if 1 <= pad <= 16 and plain[-pad:] == bytes([pad]) * pad:
        return plain[:-pad]
    return None


def _printable_ratio(data: bytes) -> float:
    if not data:
        return 0.0
    good = sum(1 for b in data if 32 <= b < 127)
    return good / len(data)


def _decrypt(key: bytes, blob: bytes) -> bytes | None:
    if blob[:3] in (b"v10", b"v11"):
        body = blob[3:]
        if len(body) < 32 or len(body) % 16 != 0:
            return None
        variants: list[bytes] = []

        def try_variant(ct: bytes, iv: bytes) -> None:
            plain = _cbc_decrypt(key, ct, iv)
            if plain:
                unpadded = _unpad(plain)
                if unpadded is not None:
                    variants.append(unpadded)

        # Brave / newer Chrome: [16-byte header][IV][ciphertext].
        if len(body) >= 48:
            try_variant(body[32:], body[16:32])
        # Classic: fixed IV of spaces over the whole body.
        try_variant(body, b" " * 16)
        # Other Chrome builds: random IV prepended to the ciphertext.
        if len(body) >= 32:
            try_variant(body[16:], body[:16])

        if not variants:
            return None
        best = max(variants, key=_printable_ratio)
        # Cookie values are near-pure ASCII; reject crypto garbage.
        return best if _printable_ratio(best) >= 0.9 else None
    if blob[:3] == b"v20":
        return None  # app-bound encryption, not supported on Linux normally
    return blob  # legacy plaintext


def _detect_key(db: sqlite3.Connection, sample_blob: bytes) -> bytes | None:
    for password in _candidate_passwords():
        key = _derive(password)
        if _decrypt(key, sample_blob) is not None:
            return key
    return None


def _expires_ts(expires_utc) -> int | None:
    try:
        ts = (CHROME_EPOCH + timedelta(microseconds=int(expires_utc))).timestamp()
    except (OverflowError, ValueError, OSError):
        return None
    if ts <= time.time():
        return None  # already expired — not worth importing
    if ts > (CHROME_EPOCH + timedelta(days=365 * 100)).timestamp():
        return None  # absurd far-future value: treat as session cookie
    return int(ts)


def _copy_db(db_path: str) -> tuple[str, str | None]:
    """Copy the cookie DB (plus WAL/SHM) so a running browser can't lock us out.

    Returns (path_to_read, tmpdir_to_clean_or_None).
    """
    tmpdir = tempfile.mkdtemp(prefix="ytm-cookies-")
    dst = os.path.join(tmpdir, "Cookies")
    try:
        shutil.copy2(db_path, dst)
        for suffix in ("-wal", "-shm", "-journal"):
            side = db_path + suffix
            if os.path.exists(side):
                shutil.copy2(side, dst + suffix)
    except OSError as e:  # noqa: BLE001 — fall back to reading in place
        log.debug("cannot copy %s: %r", db_path, e)
        shutil.rmtree(tmpdir, ignore_errors=True)
        return db_path, None
    return dst, tmpdir


def import_session_cookies() -> tuple[list[dict], str, str]:
    """Playwright-ready cookies for youtube.com/google.com, best effort.

    Returns (cookies, status, detail):
      ok         — cookies imported (may still be empty: browser has none)
      no_browser — no Chromium-family profile found on disk
      permission — profiles found but unreadable (macOS Full Disk Access)
      decrypt    — store readable but nothing decryptable (Keychain denied)
    `detail` names the blocked browser for permission errors.
    """
    dbs = find_cookie_dbs()
    if not dbs:
        log.info("no Chrome/Brave/Edge/Chromium cookie database found")
        return [], "no_browser", ""

    out: list[dict] = []
    seen: set[tuple[str, str, str]] = set()
    blocked: str | None = None
    read_any = False
    decrypt_failed = False

    for path in dbs:
        try:
            with open(path, "rb"):
                pass
        except PermissionError:
            blocked = blocked or _browser_name(path)
            log.debug("cannot read %s (Full Disk Access?)", path)
            continue
        except OSError as e:
            log.debug("cannot open %s: %r", path, e)
            continue
        read_any = True

        db_path, tmpdir = _copy_db(path)
        try:
            try:
                db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            except sqlite3.Error as e:
                log.warning("cannot open %s: %r", path, e)
                continue
            cookies, skipped, had_encrypted = _read_cookies(db, path)
        finally:
            if tmpdir:
                shutil.rmtree(tmpdir, ignore_errors=True)
        if had_encrypted and not cookies:
            decrypt_failed = True
        # Default browser's rows come first and win on collisions.
        for cookie in cookies:
            key = (cookie["domain"], cookie["name"], cookie["path"])
            if key not in seen:
                seen.add(key)
                out.append(cookie)

    if not read_any:
        return [], "permission", blocked or "your browser"
    if decrypt_failed and not out:
        return [], "decrypt", blocked or ""
    log.info("imported %d cookies total from %d database(s)", len(out), len(dbs))
    return out, "ok", ""


def _read_cookies(
    db: sqlite3.Connection, source: str
) -> tuple[list[dict], int, bool]:
    """(cookies, skipped, had_encrypted_rows) for one database."""
    with db:
        rows = db.execute(
            f"SELECT name, host_key, path, value, encrypted_value, is_secure,"
            f" is_httponly, samesite, expires_utc FROM cookies WHERE {_SCOPE}"
        ).fetchall()

        # Auto-detect the encryption key using the first decryptable sample.
        key = None
        for row in rows:
            enc = row[4]
            if enc and bytes(enc)[:3] in (b"v10", b"v11"):
                key = _detect_key(db, bytes(enc))
                if key:
                    break
        if key is None:
            # Nothing to decrypt (all plaintext or v20) — proceed with plaintext only.
            key = b""

        out: list[dict] = []
        skipped = 0
        had_encrypted = False
        for name, host, path, value, enc, secure, httponly, samesite, expires in rows:
            raw: bytes | None = None
            if enc:
                if bytes(enc)[:3] in (b"v10", b"v11"):
                    had_encrypted = True
                raw = _decrypt(key, bytes(enc)) if key else None
            if raw is None and value:
                raw = str(value).encode("utf-8")
            if raw is None:
                skipped += 1
                continue
            cookie = {
                "name": name,
                "value": raw.decode("utf-8", "replace"),
                "domain": host,
                "path": path or "/",
                "secure": bool(secure),
                "httpOnly": bool(httponly),
            }
            if samesite == 1:
                cookie["sameSite"] = "Lax"
            elif samesite == 2:
                cookie["sameSite"] = "Strict"
            ts = _expires_ts(expires)
            if ts is not None:
                cookie["expires"] = ts
            out.append(cookie)

    log.info("read %d cookies from %s (%d skipped)", len(out), source, skipped)
    return out, skipped, had_encrypted
