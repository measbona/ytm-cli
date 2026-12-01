"""Import the signed-in YouTube/Google session from the local Brave/Chromium profile.

Google refuses sign-in from automation-driven browsers ("This browser or app
may not be secure"), so instead of signing in inside Playwright's Chromium we
copy the session cookies from the browser the user already uses.

Cookie values are AES-128-CBC (v10/v11) with a key derived via PBKDF2-SHA1.
The password is auto-detected per database: the classic "peanuts" default
first, then any keyring "safe storage" secret.
"""

from __future__ import annotations

import glob
import logging
import os
import pathlib
import sqlite3
import time
from datetime import datetime, timedelta, timezone

log = logging.getLogger("ymd.cookies")

CHROME_EPOCH = datetime(1601, 1, 1, tzinfo=timezone.utc)

# First existing database wins — one source of truth (Brave is the daily driver).
_DB_PATTERNS = [
    "~/snap/brave/current/.config/BraveSoftware/Brave-Browser/*/Cookies",
    "~/.config/BraveSoftware/Brave-Browser/*/Cookies",
    "~/snap/chromium/current/.config/chromium/*/Cookies",
    "~/.config/chromium/*/Cookies",
    "~/.config/google-chrome/*/Cookies",
]

# Only cookies relevant to the YouTube Music session are imported.
_SCOPE = "(host_key GLOB '*youtube.com' OR host_key GLOB '*google.com')"


def find_cookie_db() -> str | None:
    for pattern in _DB_PATTERNS:
        hits = sorted(glob.glob(os.path.expanduser(pattern)))
        if hits:
            # "Default" profile sorts first among normal profile names.
            return hits[0]
    return None


def _candidate_passwords() -> list[bytes]:
    passwords: list[bytes] = [b"peanuts"]
    try:
        import secretstorage

        bus = secretstorage.dbus_init()
        collection = secretstorage.get_default_collection(bus)
        if collection.is_locked():
            collection.unlock()
        for item in collection.get_all_items():
            label = item.get_label().lower()
            if "safe storage" in label or "brave" in label:
                passwords.append(item.get_secret())
    except Exception as e:  # noqa: BLE001 — keyring is optional
        log.debug("keyring unavailable: %r", e)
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

    kdf = PBKDF2HMAC(algorithm=hashes.SHA1(), length=16, salt=b"saltysalt", iterations=1)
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


def import_session_cookies() -> list[dict]:
    """Return Playwright-ready cookies for youtube.com/google.com, best effort."""
    db_path = find_cookie_db()
    if not db_path:
        log.info("no Brave/Chrome cookie database found")
        return []
    try:
        db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    except sqlite3.Error as e:
        log.warning("cannot open %s: %r", db_path, e)
        return []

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
        for name, host, path, value, enc, secure, httponly, samesite, expires in rows:
            raw: bytes | None = None
            if enc:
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

    log.info("imported %d cookies from %s (%d skipped)", len(out), db_path, skipped)
    return out
