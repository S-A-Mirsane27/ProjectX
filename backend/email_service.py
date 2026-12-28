"""SMTP delivery for ProjectX authentication emails (stdlib only).

- STARTTLS or implicit SSL only, with default certificate verification.
- Bounded socket timeout from environment.
- Credentials, codes and message bodies are never logged; failures are logged
  with a sanitized fixed message and exception type only.
"""
import logging
import os
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr

DEFAULT_TIMEOUT_SECONDS = 10
MAX_TIMEOUT_SECONDS = 30
STARTTLS_MODES = ("required",)

_logger = logging.getLogger("projectx.email")


class EmailServiceError(Exception):
    """Base error for SMTP configuration or delivery failures."""


class EmailConfigurationError(EmailServiceError):
    """SMTP is not configured correctly."""


class EmailSendError(EmailServiceError):
    """SMTP delivery failed."""


def _env_bool(name, default=False):
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _env_timeout():
    raw = os.getenv("PROJECTX_SMTP_TIMEOUT", str(DEFAULT_TIMEOUT_SECONDS)).strip()
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = DEFAULT_TIMEOUT_SECONDS
    return max(1, min(MAX_TIMEOUT_SECONDS, value))


def _load_config():
    host = os.getenv("PROJECTX_SMTP_HOST", "").strip()
    from_addr = os.getenv("PROJECTX_SMTP_FROM", "").strip()
    use_ssl = _env_bool("PROJECTX_SMTP_SSL", False)
    starttls = (os.getenv("PROJECTX_SMTP_STARTTLS", "required").strip().lower() or "required")
    if not use_ssl and starttls not in STARTTLS_MODES:
        # Plaintext SMTP is intentionally unsupported: STARTTLS is mandatory
        # unless implicit SSL (port 465) is selected.
        raise EmailConfigurationError("STARTTLS must be required")
    default_port = "465" if use_ssl else "587"
    raw_port = os.getenv("PROJECTX_SMTP_PORT", "").strip() or default_port
    try:
        port = int(raw_port)
        if not (1 <= port <= 65535):
            raise ValueError
    except ValueError:
        raise EmailConfigurationError("invalid SMTP port") from None
    username = os.getenv("PROJECTX_SMTP_USERNAME", "").strip()
    password = os.getenv("PROJECTX_SMTP_PASSWORD", "")
    if username and not password:
        raise EmailConfigurationError("SMTP password is missing")
    if not host or not from_addr:
        raise EmailConfigurationError("SMTP host/from is missing")
    if "@" not in from_addr and "<" not in from_addr:
        raise EmailConfigurationError("invalid SMTP from address")
    if any(ch in from_addr for ch in "\r\n"):
        raise EmailConfigurationError("invalid SMTP from address")
    return {
        "host": host,
        "port": port,
        "use_ssl": use_ssl,
        "username": username,
        "password": password,
        "from_addr": from_addr,
        "from_name": os.getenv("PROJECTX_SMTP_FROM_NAME", "ProjectX").strip() or "ProjectX",
        "timeout": _env_timeout(),
    }


def is_configured():
    try:
        _load_config()
        return True
    except EmailConfigurationError:
        return False


def send_email(to_email, subject, body_text):
    """Deliver a plain-text email via STARTTLS or SSL. Never logs secrets."""
    try:
        cfg = _load_config()
    except EmailConfigurationError:
        raise
    recipient = str(to_email or "").strip()
    if not recipient or "@" not in recipient or any(ch in recipient for ch in "\r\n"):
        raise EmailConfigurationError("invalid recipient")
    message = EmailMessage()
    message["Subject"] = str(subject)
    message["From"] = formataddr((cfg["from_name"], cfg["from_addr"]))
    message["To"] = recipient
    message.set_content(str(body_text))

    context = ssl.create_default_context()
    try:
        if cfg["use_ssl"]:
            with smtplib.SMTP_SSL(
                cfg["host"], cfg["port"], timeout=cfg["timeout"], context=context
            ) as server:
                server.ehlo()
                if cfg["username"]:
                    server.login(cfg["username"], cfg["password"])
                server.send_message(message)
        else:
            with smtplib.SMTP(cfg["host"], cfg["port"], timeout=cfg["timeout"]) as server:
                server.ehlo()
                server.starttls(context=context)
                server.ehlo()
                if cfg["username"]:
                    server.login(cfg["username"], cfg["password"])
                server.send_message(message)
    except Exception as exc:
        # Only the exception class is logged: no addresses, credentials, code
        # or SMTP server response can leak into logs.
        _logger.error("ProjectX SMTP delivery failed (%s)", type(exc).__name__)
        raise EmailSendError("ارسال ایمیل ناموفق بود.") from None


def send_verification_code(to_email, code, ttl_minutes):
    subject = "کد تأیید ایمیل ProjectX"
    body = (
        "سلام،\n\n"
        f"کد تأیید ایمیل حساب ProjectX شما: {code}\n\n"
        f"این کد {ttl_minutes} دقیقه اعتبار دارد و فقط یک بار قابل استفاده است.\n"
        "اگر شما درخواست ثبت‌نام نکرده‌اید، این ایمیل را نادیده بگیرید؛ "
        "تا زمانی که این کد وارد نشود حسابی فعال یا وارد برنامه نمی‌شود.\n\n"
        "ProjectX — رادار فرصت‌های فریلنسری\n"
    )
    send_email(to_email, subject, body)


def send_password_reset_code(to_email, code, ttl_minutes):
    subject = "کد بازیابی رمز عبور ProjectX"
    body = (
        "سلام،\n\n"
        f"کد بازیابی رمز عبور حساب ProjectX شما: {code}\n\n"
        f"این کد {ttl_minutes} دقیقه اعتبار دارد و فقط یک بار قابل استفاده است.\n"
        "ورود با این کد انجام نمی‌شود؛ پس از تأیید کد باید رمز جدید تعیین کنی "
        "و همه‌ی نشست‌های قبلی بسته می‌شوند.\n"
        "اگر شما درخواست بازیابی رمز نکرده‌اید، این ایمیل را نادیده بگیرید و "
        "رمز فعلی خود را در اختیار کسی قرار ندهید.\n\n"
        "ProjectX — رادار فرصت‌های فریلنسری\n"
    )
    send_email(to_email, subject, body)
