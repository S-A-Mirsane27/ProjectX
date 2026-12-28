"""In-memory sliding-window rate limiting for authentication endpoints.

State is process-local and resets when the backend restarts. No external service
or extra dependency is required. Limits are configurable through environment
variables; changing them requires a restart.

Login is limited by client IP and by account identifier, but account counters
only advance on failed passwords: a correct password is always allowed and
clears the account counter, so an attacker cannot lock the real owner out.
"""
import math
import os
import threading
import time
from collections import deque

import security

GENERIC_MESSAGE = "تلاش‌های بیش از حد. لطفاً بعداً دوباره تلاش کن."


def _env_int(name, default, minimum=1):
    try:
        value = int(str(os.getenv(name, default)).strip())
    except (TypeError, ValueError):
        return default
    return max(minimum, value)


def _env_bool(name, default=True):
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() not in ("", "0", "false", "no", "off")


ENABLED = _env_bool("PROJECTX_RATE_LIMIT_ENABLED", True)
LOGIN_ATTEMPTS = _env_int("PROJECTX_RL_LOGIN_ATTEMPTS", 5)
LOGIN_WINDOW = _env_int("PROJECTX_RL_LOGIN_WINDOW_SECONDS", 15 * 60)
REGISTER_ATTEMPTS = _env_int("PROJECTX_RL_REGISTER_ATTEMPTS", 10)
REGISTER_WINDOW = _env_int("PROJECTX_RL_REGISTER_WINDOW_SECONDS", 60 * 60)
GOOGLE_ATTEMPTS = _env_int("PROJECTX_RL_GOOGLE_ATTEMPTS", 10)
GOOGLE_WINDOW = _env_int("PROJECTX_RL_GOOGLE_WINDOW_SECONDS", 15 * 60)
PASSWORD_ATTEMPTS = _env_int("PROJECTX_RL_PASSWORD_ATTEMPTS", 5)
PASSWORD_WINDOW = _env_int("PROJECTX_RL_PASSWORD_WINDOW_SECONDS", 15 * 60)
PASSWORD_SRC_ATTEMPTS = _env_int("PROJECTX_RL_PASSWORD_SRC_ATTEMPTS", 15)
PASSWORD_SRC_WINDOW = _env_int("PROJECTX_RL_PASSWORD_SRC_WINDOW_SECONDS", 15 * 60)
OTP_VERIFY_ATTEMPTS = _env_int("PROJECTX_RL_OTP_VERIFY_ATTEMPTS", 20)
OTP_VERIFY_WINDOW = _env_int("PROJECTX_RL_OTP_VERIFY_WINDOW_SECONDS", 15 * 60)
OTP_SEND_ATTEMPTS = _env_int("PROJECTX_RL_OTP_SEND_ATTEMPTS", 10)
OTP_SEND_WINDOW = _env_int("PROJECTX_RL_OTP_SEND_WINDOW_SECONDS", 60 * 60)


class SlidingWindowLimiter:
    """Thread-safe sliding-window counter keyed by opaque strings."""

    def __init__(self, name, limit, window_seconds):
        self.name = name
        self.limit = int(limit)
        self.window = float(window_seconds)
        self._hits = {}
        self._lock = threading.Lock()

    @staticmethod
    def _now():
        return time.monotonic()

    def _prune(self, key, now):
        hits = self._hits.get(key)
        if not hits:
            return None
        cutoff = now - self.window
        while hits and hits[0] <= cutoff:
            hits.popleft()
        if not hits:
            self._hits.pop(key, None)
            return None
        return hits

    def _sweep(self, now):
        if len(self._hits) < 1024:
            return
        cutoff = now - self.window
        for key in list(self._hits):
            hits = self._hits[key]
            while hits and hits[0] <= cutoff:
                hits.popleft()
            if not hits:
                self._hits.pop(key, None)

    def hit(self, key):
        with self._lock:
            now = self._now()
            self._sweep(now)
            hits = self._hits.get(key)
            if hits is None:
                hits = deque()
                self._hits[key] = hits
            hits.append(now)
            self._prune(key, now)
            return len(hits)

    def retry_after(self, key):
        """Seconds until the window allows another attempt, or 0 if not limited."""
        with self._lock:
            now = self._now()
            hits = self._prune(key, now)
            if not hits or len(hits) < self.limit:
                return 0
            return max(1, math.ceil(self.window - (now - hits[0])))

    def reset(self, key):
        with self._lock:
            self._hits.pop(key, None)

    def clear(self):
        with self._lock:
            self._hits.clear()


login_limiter = SlidingWindowLimiter("login", LOGIN_ATTEMPTS, LOGIN_WINDOW)
register_limiter = SlidingWindowLimiter("register", REGISTER_ATTEMPTS, REGISTER_WINDOW)
google_limiter = SlidingWindowLimiter("google", GOOGLE_ATTEMPTS, GOOGLE_WINDOW)
password_limiter = SlidingWindowLimiter("password", PASSWORD_ATTEMPTS, PASSWORD_WINDOW)
password_src_limiter = SlidingWindowLimiter("password_src", PASSWORD_SRC_ATTEMPTS, PASSWORD_SRC_WINDOW)
avatar_upload_limiter = SlidingWindowLimiter("avatar_upload", 10, 60 * 60)  # ۱۰ بار در ساعت
avatar_delete_limiter = SlidingWindowLimiter("avatar_delete", 20, 60 * 60)  # ۲۰ بار در ساعت
# OTP verification (email verify / password-reset confirm) per client IP and
# OTP/resend requests (register resend / password-reset request) per client IP.
# Per-account cooldown and hourly send caps live in the database (otp.py), so
# they survive restarts and are identical for existing/non-existing emails.
otp_verify_limiter = SlidingWindowLimiter("otp_verify", OTP_VERIFY_ATTEMPTS, OTP_VERIFY_WINDOW)
otp_send_limiter = SlidingWindowLimiter("otp_send", OTP_SEND_ATTEMPTS, OTP_SEND_WINDOW)


def client_ip(request):
    # Forwarding headers are honored only from PROJECTX_TRUSTED_PROXIES peers.
    return security.client_ip(request)


def ip_key(scope, ip):
    return f"{scope}:ip:{ip}"


def account_key(email):
    return f"login:account:{str(email or '').strip().lower()}"


def user_key(scope, user_id):
    return f"{scope}:user:{user_id}"


def source_user_key(scope, ip, user_id):
    # Composite source key on purpose: client_ip is 127.0.0.1 for every local
    # client (and the proxy address behind a reverse proxy), so a pure-IP limit
    # would let one caller block password changes for all other accounts.
    return f"{scope}:ip:{ip}:user:{user_id}"


def limit_error(wait_seconds):
    from fastapi import HTTPException

    return HTTPException(
        status_code=429,
        detail=GENERIC_MESSAGE,
        headers={"Retry-After": str(max(1, int(wait_seconds)))},
    )
