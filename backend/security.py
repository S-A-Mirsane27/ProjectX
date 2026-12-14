"""Session cookie, origin guard and trusted-proxy helpers (A3.2 phase 1).

Design notes:
- Raw session tokens stay out of storage: SQLite keeps only their SHA-256 hash,
  and the token travels only in an HttpOnly cookie.
- Cookie Max-Age is derived from the session row's expires_at, so setting a
  cookie never extends a session.
- Origin/Referer validation covers every state-changing /api request, including
  login/register/google and unauthenticated calls, because those endpoints issue
  or clear the session cookie.
- X-Forwarded-For / X-Forwarded-Proto are honored only when the direct peer is
  listed in PROJECTX_TRUSTED_PROXIES (IP or CIDR). No third-party dependency.
"""
import ipaddress
import logging
import os
from datetime import datetime, timezone
from urllib.parse import urlsplit

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

ORIGIN_GUARD_DETAIL = "مبدأ درخواست معتبر نیست."
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

DEFAULT_ALLOWED_ORIGINS = "http://localhost:5173,http://127.0.0.1:5173"
DEFAULT_COOKIE_NAME = "px_session"
DEFAULT_COOKIE_PATH = "/api"


def _env_bool(name, default):
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off")


def _normalize_origin(value):
    if not value:
        return ""
    try:
        parts = urlsplit(str(value).strip())
    except ValueError:
        return ""
    if not parts.scheme or not parts.netloc:
        return ""
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}"


def _load_allowed_origins():
    raw = os.getenv("PROJECTX_ALLOWED_ORIGINS", DEFAULT_ALLOWED_ORIGINS)
    return frozenset(
        origin for origin in (_normalize_origin(item) for item in raw.split(",")) if origin
    )


def _load_trusted_proxies():
    networks = []
    for entry in os.getenv("PROJECTX_TRUSTED_PROXIES", "").split(","):
        entry = entry.strip()
        if not entry:
            continue
        try:
            networks.append(ipaddress.ip_network(entry, strict=False))
        except ValueError:
            # Malformed entries are ignored instead of being trusted. The entry
            # text itself is not logged to avoid echoing configuration.
            continue
    return tuple(networks)


def _ip(value):
    try:
        return ipaddress.ip_address(str(value or "").strip())
    except ValueError:
        return None


def _samesite():
    raw = os.getenv("PROJECTX_SESSION_COOKIE_SAMESITE", "").strip().lower()
    return raw if raw in ("lax", "strict", "none") else "lax"


ALLOWED_ORIGINS = _load_allowed_origins()
TRUSTED_PROXIES = _load_trusted_proxies()

COOKIE_NAME = os.getenv("PROJECTX_SESSION_COOKIE", "").strip() or DEFAULT_COOKIE_NAME
COOKIE_PATH = os.getenv("PROJECTX_SESSION_COOKIE_PATH", "").strip() or DEFAULT_COOKIE_PATH
COOKIE_SAMESITE = _samesite()
COOKIE_SECURE_MODE = os.getenv("PROJECTX_COOKIE_SECURE", "auto").strip().lower()
ORIGIN_GUARD_ENABLED = _env_bool("PROJECTX_ORIGIN_GUARD", True)
LOG_AUTH_SOURCE = _env_bool("PROJECTX_LOG_AUTH_SOURCE", False)

_auth_logger = logging.getLogger("uvicorn.error")


def is_trusted_proxy(host):
    ip = _ip(host)
    if ip is None or not TRUSTED_PROXIES:
        return False
    return any(ip in network for network in TRUSTED_PROXIES)


def client_ip(request):
    """Resolve the caller IP, honoring forwarding headers only from trusted peers."""
    peer = request.client.host if request.client else ""
    if not peer:
        return "unknown"
    if not is_trusted_proxy(peer):
        return peer
    forwarded = request.headers.get("x-forwarded-for", "")
    hops = [hop.strip() for hop in forwarded.split(",") if hop.strip()]
    if not hops:
        return peer
    if any(_ip(hop) is None for hop in hops):
        return peer
    for hop in reversed(hops):
        if not is_trusted_proxy(hop):
            return hop
    return hops[0]


def is_secure_request(request):
    """Whether the session cookie should carry Secure (HTTPS or trusted proxy TLS)."""
    mode = COOKIE_SECURE_MODE
    if mode in ("1", "true", "yes", "on"):
        return True
    if mode in ("0", "false", "no", "off"):
        return False
    if (request.url.scheme or "").lower() == "https":
        return True
    peer = request.client.host if request.client else ""
    if is_trusted_proxy(peer):
        proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
        return proto == "https"
    return False


def cookie_attributes(request):
    return {
        "httponly": True,
        "samesite": COOKIE_SAMESITE,
        "secure": is_secure_request(request),
        "path": COOKIE_PATH,
    }


def _remaining_seconds(expires_at):
    if not expires_at:
        return 0
    try:
        expiry = datetime.fromisoformat(str(expires_at))
    except ValueError:
        return 0
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    return int((expiry - datetime.now(timezone.utc)).total_seconds())


def set_session_cookie(response, request, token, expires_at):
    """Attach the session cookie with Max-Age equal to the remaining DB lifetime."""
    max_age = _remaining_seconds(expires_at)
    if max_age <= 0:
        clear_session_cookie(response, request)
        return
    response.set_cookie(COOKIE_NAME, token, max_age=max_age, **cookie_attributes(request))


def clear_session_cookie(response, request):
    response.delete_cookie(COOKIE_NAME, **cookie_attributes(request))


def request_token(request):
    """Return the session token carried by the HttpOnly cookie."""
    return request.cookies.get(COOKIE_NAME, "")


def log_auth_source():
    if LOG_AUTH_SOURCE:
        _auth_logger.info("projectx auth-source=cookie")


def request_origin(request):
    """Origin, or a Referer-derived origin when Origin is absent.

    If an Origin header is present it is authoritative: an unparseable value
    (for example "null") is rejected instead of falling back to Referer.
    """
    raw_origin = request.headers.get("origin")
    if raw_origin is not None and raw_origin.strip():
        return _normalize_origin(raw_origin)
    referer = request.headers.get("referer")
    if referer:
        return _normalize_origin(referer)
    return ""


def origin_allowed(request):
    origin = request_origin(request)
    return bool(origin) and origin in ALLOWED_ORIGINS


class OriginGuardMiddleware(BaseHTTPMiddleware):
    """Reject state-changing /api requests that do not prove a trusted origin."""

    async def dispatch(self, request, call_next):
        path = request.url.path
        if (
            ORIGIN_GUARD_ENABLED
            and request.method.upper() in UNSAFE_METHODS
            and (path == "/api" or path.startswith("/api/"))
            and not origin_allowed(request)
        ):
            return JSONResponse({"detail": ORIGIN_GUARD_DETAIL}, status_code=403)
        return await call_next(request)
