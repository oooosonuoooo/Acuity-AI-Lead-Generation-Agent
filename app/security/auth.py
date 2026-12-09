"""Authentication, password hashing, CSRF protection, rate limiting, and LAN IP checks."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import secrets
import threading
import time
from collections import defaultdict, deque


def hash_password(password: str, salt: bytes | None = None) -> str:
    """Hash a password using PBKDF2-HMAC-SHA256 with a 16-byte random salt."""
    if not password:
        raise ValueError("Password cannot be empty")
    raw_salt = salt if salt is not None else secrets.token_bytes(16)
    iterations = 310_000
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), raw_salt, iterations)
    return f"pbkdf2_sha256${iterations}${raw_salt.hex()}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a password against a stored PBKDF2-HMAC-SHA256 hash."""
    if not password or not stored_hash:
        return False
    parts = stored_hash.split("$")
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
        return False
    try:
        iterations = int(parts[1])
        salt = bytes.fromhex(parts[2])
        expected = bytes.fromhex(parts[3])
    except ValueError:
        return False
    actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(actual, expected)


def generate_csrf_token() -> str:
    return secrets.token_urlsafe(32)


def verify_csrf_token(session_token: str | None, submitted_token: str | None) -> bool:
    if not session_token or not submitted_token:
        return False
    return hmac.compare_digest(str(session_token), str(submitted_token))


def is_lan_or_loopback(remote_addr: str | None) -> bool:
    """Allow only loopback and private RFC1918/RFC4193 local network addresses."""
    if not remote_addr:
        return False
    addr_str = remote_addr.strip()
    if addr_str.startswith("::ffff:"):
        addr_str = addr_str[7:]
    try:
        ip_obj = ipaddress.ip_address(addr_str)
    except ValueError:
        return False
    return bool(ip_obj.is_loopback or ip_obj.is_private or ip_obj.is_link_local)


class RateLimiter:
    """Thread-safe sliding window rate limiter."""

    def __init__(self, max_requests: int = 10, window_seconds: int = 300) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            q = self._hits[key]
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= self.max_requests:
                return False
            q.append(now)
            return True

    def reset(self, key: str) -> None:
        with self._lock:
            self._hits.pop(key, None)
