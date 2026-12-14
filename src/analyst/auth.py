"""Optional password protection for a hosted deployment.

Set ANALYST_PASSWORD to turn it on (unset = open, the right default on your own machine).
A correct password sets a signed, HttpOnly session cookie; every /api route except health and
the login endpoints then requires it. Sessions last ANALYST_SESSION_DAYS (14) and end when the
password (or ANALYST_SECRET, if set) changes, because the signing key is derived from it.
Repeated wrong passwords from one address are slowed down and then refused for a while.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import threading
import time

COOKIE = "analyst_session"
OPEN_PATHS = {"/api/health", "/api/auth", "/api/login", "/api/logout"}

MAX_FAILURES = 5          # wrong passwords per address ...
FAILURE_WINDOW_S = 600    # ... within this window, before the address is locked out
LOCKOUT_S = 600


def _password() -> str:
    return os.getenv("ANALYST_PASSWORD", "")


def enabled() -> bool:
    return bool(_password())


def max_age() -> int:
    try:
        days = float(os.getenv("ANALYST_SESSION_DAYS", "14"))
    except ValueError:
        days = 14
    return int(days * 86400)


def _key() -> bytes:
    secret = os.getenv("ANALYST_SECRET") or _password()
    return hashlib.sha256(b"analyst-session-v1:" + secret.encode()).digest()


def _sign(payload: str) -> str:
    return hmac.new(_key(), payload.encode(), hashlib.sha256).hexdigest()


def make_token() -> str:
    payload = f"{int(time.time()) + max_age()}.{secrets.token_hex(8)}"
    return f"{payload}.{_sign(payload)}"


def valid(token: str | None) -> bool:
    if not enabled():
        return True
    if not token or token.count(".") != 2:
        return False
    payload, sig = token.rsplit(".", 1)
    if not hmac.compare_digest(sig, _sign(payload)):
        return False
    try:
        return int(payload.split(".", 1)[0]) > time.time()
    except ValueError:
        return False


def check_password(given: str) -> bool:
    want = _password()
    return bool(want) and hmac.compare_digest(given.encode(), want.encode())


class Throttle:
    """Wrong-password counter per client address (in memory; resets on restart)."""

    def __init__(self) -> None:
        self._fails: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def locked_for(self, who: str) -> int:
        """Seconds this address must still wait (0 = may try)."""
        now = time.time()
        with self._lock:
            recent = [t for t in self._fails.get(who, []) if now - t < FAILURE_WINDOW_S]
            self._fails[who] = recent
            if len(recent) >= MAX_FAILURES:
                return max(1, int(recent[-1] + LOCKOUT_S - now))
        return 0

    def fail(self, who: str) -> None:
        with self._lock:
            self._fails.setdefault(who, []).append(time.time())

    def clear(self, who: str) -> None:
        with self._lock:
            self._fails.pop(who, None)


THROTTLE = Throttle()
