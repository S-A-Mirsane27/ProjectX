"""Email OTP service for ProjectX (verification + password reset).

Security properties:
- Codes are 6-digit numeric, generated with ``secrets``.
- Only a keyed HMAC-SHA256 digest is stored; the plaintext code exists only in
  the request/email delivery path and is never logged.
- Every code is single-use, expires after a configurable TTL, allows a bounded
  number of verification attempts and is invalidated when replaced.
- Consumption is atomic (``BEGIN IMMEDIATE`` + conditional UPDATE), so two
  concurrent requests cannot both consume the same code.
- Resend cooldown and hourly send cap are enforced from persisted rows, so they
  survive process restarts.
"""
import hashlib
import hmac
import math
import os
import re
import secrets
from datetime import datetime, timedelta, timezone

PURPOSE_EMAIL_VERIFY = "email_verify"
PURPOSE_PASSWORD_RESET = "password_reset"
PURPOSES = (PURPOSE_EMAIL_VERIFY, PURPOSE_PASSWORD_RESET)

DEFAULT_TTL_SECONDS = 600
DEFAULT_MAX_ATTEMPTS = 5
DEFAULT_RESEND_COOLDOWN_SECONDS = 60
DEFAULT_MAX_SENDS = 5
DEFAULT_SEND_WINDOW_SECONDS = 3600
MIN_SECRET_LENGTH = 16

_CODE_RE = re.compile(r"^\d{6}$")


class OTPConfigurationError(RuntimeError):
    """Raised when PROJECTX_OTP_SECRET is missing or too short."""


def _env_int(name, default, minimum=1, maximum=None):
    try:
        value = int(str(os.getenv(name, default)).strip())
    except (TypeError, ValueError):
        value = default
    value = max(minimum, value)
    if maximum is not None:
        value = min(maximum, value)
    return value


def ttl_seconds():
    return _env_int("PROJECTX_OTP_TTL_SECONDS", DEFAULT_TTL_SECONDS, 1, 3600)


def max_attempts():
    return _env_int("PROJECTX_OTP_MAX_ATTEMPTS", DEFAULT_MAX_ATTEMPTS, 1, 20)


def resend_cooldown_seconds():
    return _env_int("PROJECTX_OTP_RESEND_COOLDOWN_SECONDS", DEFAULT_RESEND_COOLDOWN_SECONDS, 0, 86400)


def max_sends():
    return _env_int("PROJECTX_OTP_MAX_SENDS", DEFAULT_MAX_SENDS, 1, 100)


def send_window_seconds():
    return _env_int("PROJECTX_OTP_SEND_WINDOW_SECONDS", DEFAULT_SEND_WINDOW_SECONDS, 1, 86400 * 7)


def get_secret():
    secret = os.getenv("PROJECTX_OTP_SECRET", "").strip()
    if len(secret) < MIN_SECRET_LENGTH:
        raise OTPConfigurationError("PROJECTX_OTP_SECRET is missing or too short")
    return secret


def secret_configured():
    try:
        get_secret()
        return True
    except OTPConfigurationError:
        return False


def now_utc():
    return datetime.now(timezone.utc)


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat()


def utc_now_iso():
    return iso(now_utc())


def _parse_iso(value):
    try:
        parsed = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def generate_code():
    return f"{secrets.randbelow(1_000_000):06d}"


def hash_code(code, purpose, user_id):
    if purpose not in PURPOSES:
        raise ValueError("invalid OTP purpose")
    secret = get_secret().encode("utf-8")
    message = f"{purpose}:{int(user_id)}:{str(code).strip()}".encode("utf-8")
    return hmac.new(secret, message, hashlib.sha256).hexdigest()


def _begin_immediate(conn):
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")


def create_otp(conn, user_id, email, purpose, *, now=None):
    """Create and persist a new OTP, invalidating older active codes.

    Returns ``(code, otp_id, retry_after_seconds)``. When resend cooldown or
    the send cap blocks the request, returns ``(None, None, retry_after)``.
    Raises OTPConfigurationError before touching the database if the HMAC
    secret is not configured.
    """
    if purpose not in PURPOSES:
        raise ValueError("invalid OTP purpose")
    get_secret()  # validate configuration before any write
    now = (now or now_utc()).astimezone(timezone.utc)
    now_s = iso(now)
    cooldown = resend_cooldown_seconds()
    window = send_window_seconds()
    limit = max_sends()
    _begin_immediate(conn)
    try:
        # Drop very old rows so the table stays bounded; recent rows are kept
        # for cooldown / hourly-cap calculations.
        cleanup_days = max(1, (window + 86399) // 86400)
        cleanup_cutoff = iso(now - timedelta(days=cleanup_days))
        conn.execute("DELETE FROM auth_otps WHERE created_at < ?", (cleanup_cutoff,))

        latest = conn.execute(
            "SELECT created_at FROM auth_otps WHERE user_id=? AND purpose=? ORDER BY id DESC LIMIT 1",
            (user_id, purpose),
        ).fetchone()
        if latest and cooldown > 0:
            latest_dt = _parse_iso(latest["created_at"])
            if latest_dt is not None:
                elapsed = (now - latest_dt).total_seconds()
                if elapsed < cooldown:
                    conn.commit()
                    return None, None, max(1, math.ceil(cooldown - elapsed))

        window_start = iso(now - timedelta(seconds=window))
        count = conn.execute(
            "SELECT COUNT(*) FROM auth_otps WHERE user_id=? AND purpose=? AND created_at >= ?",
            (user_id, purpose, window_start),
        ).fetchone()[0]
        if count >= limit:
            oldest = conn.execute(
                "SELECT created_at FROM auth_otps WHERE user_id=? AND purpose=? AND created_at >= ? "
                "ORDER BY created_at ASC LIMIT 1",
                (user_id, purpose, window_start),
            ).fetchone()
            oldest_dt = _parse_iso(oldest["created_at"]) if oldest else None
            retry = 1
            if oldest_dt is not None:
                retry = max(1, math.ceil(window - (now - oldest_dt).total_seconds()))
            conn.commit()
            return None, None, retry

        # A new code replaces every earlier still-active code for this purpose.
        conn.execute(
            "UPDATE auth_otps SET invalidated_at=? "
            "WHERE user_id=? AND purpose=? AND consumed_at IS NULL AND invalidated_at IS NULL",
            (now_s, user_id, purpose),
        )
        code = generate_code()
        digest = hash_code(code, purpose, user_id)
        expires_at = iso(now + timedelta(seconds=ttl_seconds()))
        limit_attempts = max_attempts()
        cur = conn.execute(
            "INSERT INTO auth_otps(user_id,email,purpose,code_hash,expires_at,attempts,max_attempts,created_at) "
            "VALUES(?,?,?,?,?,0,?,?)",
            (user_id, str(email).strip().lower(), purpose, digest, expires_at, limit_attempts, now_s),
        )
        conn.commit()
        return code, cur.lastrowid, 0
    except Exception:
        conn.rollback()
        raise


def verify_code(conn, user_id, purpose, code, *, now=None):
    """Validate a code without consuming it.

    On mismatch/expiry the attempt counter is updated (and the code invalidated
    when attempts are exhausted). Returns the OTP row id on success, else None.
    Callers must consume the returned id after any additional checks.
    """
    if purpose not in PURPOSES:
        raise ValueError("invalid OTP purpose")
    text = str(code or "").strip()
    if not _CODE_RE.match(text):
        return None
    get_secret()
    now = (now or now_utc()).astimezone(timezone.utc)
    now_s = iso(now)
    _begin_immediate(conn)
    try:
        row = conn.execute(
            "SELECT * FROM auth_otps WHERE user_id=? AND purpose=? "
            "AND consumed_at IS NULL AND invalidated_at IS NULL ORDER BY id DESC LIMIT 1",
            (user_id, purpose),
        ).fetchone()
        if row is None:
            conn.commit()
            return None
        expires_dt = _parse_iso(row["expires_at"])
        if expires_dt is None or expires_dt <= now:
            conn.execute("UPDATE auth_otps SET invalidated_at=? WHERE id=?", (now_s, row["id"]))
            conn.commit()
            return None
        if int(row["attempts"]) >= int(row["max_attempts"]):
            conn.execute("UPDATE auth_otps SET invalidated_at=? WHERE id=?", (now_s, row["id"]))
            conn.commit()
            return None
        expected = hash_code(text, purpose, user_id)
        if not hmac.compare_digest(row["code_hash"], expected):
            attempts = int(row["attempts"]) + 1
            invalidated = now_s if attempts >= int(row["max_attempts"]) else None
            conn.execute(
                "UPDATE auth_otps SET attempts=?, invalidated_at=COALESCE(invalidated_at, ?) WHERE id=?",
                (attempts, invalidated, row["id"]),
            )
            conn.commit()
            return None
        conn.commit()
        return row["id"]
    except Exception:
        conn.rollback()
        raise


def consume_code(conn, otp_id, user_id, purpose, *, now=None):
    """Atomically mark a verified code as consumed.

    Uses an immediate transaction and a conditional UPDATE so exactly one
    concurrent request can succeed.
    """
    if purpose not in PURPOSES:
        raise ValueError("invalid OTP purpose")
    now_s = iso((now or now_utc()).astimezone(timezone.utc))
    _begin_immediate(conn)
    try:
        cur = conn.execute(
            "UPDATE auth_otps SET consumed_at=? "
            "WHERE id=? AND user_id=? AND purpose=? AND consumed_at IS NULL "
            "AND invalidated_at IS NULL AND expires_at > ? AND attempts < max_attempts",
            (now_s, int(otp_id), int(user_id), purpose, now_s),
        )
        ok = cur.rowcount == 1
        conn.commit()
        return ok
    except Exception:
        conn.rollback()
        raise


def invalidate_code(conn, otp_id, *, now=None):
    """Invalidate a code (e.g. when SMTP delivery failed)."""
    now_s = iso((now or now_utc()).astimezone(timezone.utc))
    _begin_immediate(conn)
    try:
        conn.execute(
            "UPDATE auth_otps SET invalidated_at=COALESCE(invalidated_at, ?) "
            "WHERE id=? AND consumed_at IS NULL",
            (now_s, int(otp_id)),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def invalidate_all_codes(conn, user_id, purpose=None, *, now=None):
    now_s = iso((now or now_utc()).astimezone(timezone.utc))
    _begin_immediate(conn)
    try:
        if purpose:
            conn.execute(
                "UPDATE auth_otps SET invalidated_at=COALESCE(invalidated_at, ?) "
                "WHERE user_id=? AND purpose=? AND consumed_at IS NULL AND invalidated_at IS NULL",
                (now_s, int(user_id), purpose),
            )
        else:
            conn.execute(
                "UPDATE auth_otps SET invalidated_at=COALESCE(invalidated_at, ?) "
                "WHERE user_id=? AND consumed_at IS NULL AND invalidated_at IS NULL",
                (now_s, int(user_id)),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
