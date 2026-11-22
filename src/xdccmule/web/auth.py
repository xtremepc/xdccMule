"""Web access: scrypt password hashes, HMAC-signed session cookies, login limits, Origin.

No server state is needed for a session: the cookie carries its expiry and a short
fingerprint of the password hash, signed with a random secret kept in ``data_dir``.
Changing the password changes the fingerprint, so every other browser is logged out.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
from collections import deque
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**14, 8, 1
SALT_BYTES = 16
HASH_BYTES = 32
SECRET_BYTES = 32
SESSION_DAYS = 30
SESSION_SECONDS = SESSION_DAYS * 86400
COOKIE = "xm_session"
PASSWORD_MIN = 6
MAX_FAILURES = 5            # wrong passwords per IP…
FAILURE_WINDOW = 60.0       # …in this many seconds, then 429


# ---------------------------------------------------------------------- passwords
def _scrypt(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=SCRYPT_N, r=SCRYPT_R,
                          p=SCRYPT_P, dklen=HASH_BYTES)


def hash_password(password: str) -> str:
    """``scrypt$<salt hex>$<hash hex>`` with a fresh random salt."""
    salt = secrets.token_bytes(SALT_BYTES)
    return f"scrypt${salt.hex()}${_scrypt(password, salt).hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        kind, salt_hex, digest_hex = stored.split("$")
        salt, digest = bytes.fromhex(salt_hex), bytes.fromhex(digest_hex)
    except (ValueError, AttributeError):
        return False
    if kind != "scrypt" or len(salt) != SALT_BYTES or len(digest) != HASH_BYTES:
        return False
    return hmac.compare_digest(_scrypt(password, salt), digest)


def password_problem(password: object) -> str:
    """"" for an acceptable new password, otherwise the Italian reason."""
    if not isinstance(password, str) or len(password) < PASSWORD_MIN:
        return f"La password deve avere almeno {PASSWORD_MIN} caratteri."
    return ""


# ---------------------------------------------------------------------- sessions
def _write_secret(path: Path) -> bytes:
    secret = secrets.token_bytes(SECRET_BYTES)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, secret.hex().encode("ascii"))
    finally:
        os.close(fd)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    return secret


def _read_secret(path: Path) -> bytes:
    try:
        secret = bytes.fromhex(path.read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        return _write_secret(path)
    if len(secret) < SECRET_BYTES:
        return _write_secret(path)
    if os.stat(path).st_mode & 0o077:
        os.chmod(path, 0o600)               # someone loosened it: tighten again
    return secret


class Sessions:
    """Signed session tokens ``<expiry>.<password fingerprint>.<hmac>``."""

    def __init__(self, secret_path: Path, *, clock: Callable[[], float] = time.time) -> None:
        self._path = Path(secret_path)
        self._clock = clock
        self._secret = _read_secret(self._path)

    def rotate(self) -> None:
        """New secret: every token issued so far stops working."""
        self._secret = _write_secret(self._path)

    @staticmethod
    def _fingerprint(password_hash: str) -> str:
        return hashlib.sha256(password_hash.encode("utf-8")).hexdigest()[:16]

    def _sign(self, payload: str) -> str:
        return hmac.new(self._secret, payload.encode("ascii"), hashlib.sha256).hexdigest()

    def issue(self, password_hash: str) -> str:
        payload = f"{int(self._clock()) + SESSION_SECONDS}.{self._fingerprint(password_hash)}"
        return f"{payload}.{self._sign(payload)}"

    def valid(self, token: str | None, password_hash: str) -> bool:
        if not token or not password_hash:
            return False
        try:
            expiry, fingerprint, signature = token.split(".")
            payload = f"{expiry}.{fingerprint}"
            payload.encode("ascii")
            expires = int(expiry)
        except (ValueError, UnicodeEncodeError):
            return False
        if not hmac.compare_digest(self._sign(payload), signature):
            return False
        if not hmac.compare_digest(fingerprint, self._fingerprint(password_hash)):
            return False
        return self._clock() < expires


# ---------------------------------------------------------------------- login limits
class LoginLimiter:
    """At most MAX_FAILURES wrong passwords per address in FAILURE_WINDOW seconds."""

    def __init__(self, *, max_failures: int = MAX_FAILURES, window: float = FAILURE_WINDOW,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._max = max_failures
        self._window = window
        self._clock = clock
        self._failures: dict[str, deque[float]] = {}

    def _recent(self, ip: str) -> deque[float]:
        now = self._clock()
        times = self._failures.get(ip)
        if times is None:
            return deque()
        while times and now - times[0] >= self._window:
            times.popleft()
        if not times:
            del self._failures[ip]
        return times

    def blocked(self, ip: str) -> bool:
        return len(self._recent(ip)) >= self._max

    def failed(self, ip: str) -> None:
        self._recent(ip)
        self._failures.setdefault(ip, deque()).append(self._clock())
        if len(self._failures) > 10_000:          # a flood of addresses: forget the oldest
            self._failures.pop(next(iter(self._failures)))


# ---------------------------------------------------------------------- CSRF
def same_origin(origin: str | None, sec_fetch_site: str | None, host: str) -> bool:
    """False when a browser says the request comes from another site.

    Browsers send ``Origin`` with every POST/PUT/DELETE and WebSocket handshake;
    clients without it (curl, scripts) are not a CSRF vector and are let through.
    """
    if origin is not None:
        parts = urlsplit(origin.strip())
        if parts.scheme not in ("http", "https") or not parts.netloc:
            return False                       # "null" (sandboxed frames, file://) included
        return parts.netloc.lower() == host.lower()
    if sec_fetch_site is not None:
        return sec_fetch_site.strip().lower() in ("same-origin", "none")
    return True
