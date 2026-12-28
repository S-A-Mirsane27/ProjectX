"""Shared, source-independent helpers for ProjectX connectors.

Nothing here guesses data: every helper returns ``None`` (or an empty value)
when the input does not contain the information, so connectors can keep
"unknown" distinct from zero.
"""
import asyncio
import re
import time
import weakref
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from functools import lru_cache
from typing import Any
from urllib.parse import urlsplit

CRAWLER_TOKEN = "ProjectXConnector"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 ProjectXConnector/1.0"
    ),
    "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8",
}

# Shared fetch reliability defaults. Connectors may lower pacing for tests via
# FetchPolicy; production runs use these bounded values.
DEFAULT_TIMEOUT = 20.0
CONNECT_TIMEOUT = 5.0
DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_BACKOFF_BASE = 0.5
DEFAULT_BACKOFF_MAX = 8.0
DEFAULT_MAX_RETRY_AFTER = 60.0
DEFAULT_MIN_INTERVAL = 0.2
DEFAULT_ROBOTS_TTL = 3600.0
DEFAULT_ROBOTS_FAILURE_TTL = 300.0
DEFAULT_MAX_CRAWL_DELAY = 30.0

DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_PERSIAN_DIGITS = "۰۱۲۳۴۵۶۷۸۹"


def to_en_digits(text):
    return str(text or "").translate(DIGITS)


def to_int(value):
    """Extract an integer from text with Persian/Arabic digits; None if absent."""
    if value is None:
        return None
    digits = re.sub(r"[^0-9]", "", to_en_digits(value))
    return int(digits) if digits else None


def normalize_space(value):
    return re.sub(r"\s+", " ", str(value or "").replace("\u200c", " ")).strip()


def clean_text(value):
    """Collapse whitespace while keeping the original characters (ZWNJ included)."""
    return re.sub(r"\s+", " ", str(value or "")).strip()


# ---------------------------------------------------------------------------
# Persian number words ("بیست و دو" -> 22) used by relative times on some sites
# ---------------------------------------------------------------------------

_UNITS = {
    "صفر": 0, "یک": 1, "دو": 2, "سه": 3, "چهار": 4, "پنج": 5, "شش": 6, "شیش": 6,
    "هفت": 7, "هشت": 8, "نه": 9, "ده": 10, "یازده": 11, "دوازده": 12, "سیزده": 13,
    "چهارده": 14, "پانزده": 15, "شانزده": 16, "هفده": 17, "هجده": 18, "هیجده": 18,
    "نوزده": 19,
}
_TENS = {
    "بیست": 20, "سی": 30, "چهل": 40, "پنجاه": 50, "شصت": 60, "هفتاد": 70,
    "هشتاد": 80, "نود": 90,
}
_HUNDREDS = {
    "صد": 100, "یکصد": 100, "دویست": 200, "سیصد": 300, "چهارصد": 400, "پانصد": 500,
    "ششصد": 600, "هفتصد": 700, "هشتصد": 800, "نهصد": 900,
}


def words_to_number(text):
    """Parse a Persian number written in words; None if any token is unknown."""
    tokens = [t for t in re.split(r"\s+", str(text or "").strip()) if t and t != "و"]
    if not tokens:
        return None
    total = 0
    for token in tokens:
        if token in _UNITS:
            total += _UNITS[token]
        elif token in _TENS:
            total += _TENS[token]
        elif token in _HUNDREDS:
            total += _HUNDREDS[token]
        else:
            return None
    return total


_WORD_ALT = "|".join(sorted({*_UNITS, *_TENS, *_HUNDREDS}, key=len, reverse=True))
_QUANTITY = rf"((?:\d+)|(?:(?:{_WORD_ALT})(?:\s+و\s+(?:{_WORD_ALT}))*))"
_UNIT_DAYS = {
    "ثانیه": 0, "دقیقه": 0, "ساعت": 0, "روز": 1, "هفته": 7, "ماه": 30, "سال": 365,
}
_REL_RE = re.compile(rf"(?:{_QUANTITY}\s+)?(ثانیه|دقیقه|ساعت|روز|هفته|ماه|سال)\s+پیش")


def parse_relative_age(text):
    """Age in whole days from phrases such as «۱۶ ساعت پیش» or «یک ماه پیش».

    Returns ``None`` when the text has no recognisable relative time.
    """
    t = normalize_space(to_en_digits(text))
    if not t:
        return None
    if re.search(r"لحظاتی\s+پیش|لحظه\s*ای\s+پیش|همین\s+الان", t):
        return 0
    if "نیم ساعت" in t and "پیش" in t:
        return 0
    m = _REL_RE.search(t)
    if m:
        raw_qty, unit = m.group(1), m.group(2)
        qty = 1 if raw_qty is None else (int(raw_qty) if raw_qty.isdigit() else words_to_number(raw_qty))
        if qty is None:
            return None
        return qty * _UNIT_DAYS[unit]
    if re.search(r"(?<![\w])دیروز(?![\w])", t):
        return 1
    if re.search(r"(?<![\w])امروز(?![\w])", t):
        return 0
    return None


# ---------------------------------------------------------------------------
# Time stamps
# ---------------------------------------------------------------------------


def iso_from_epoch_ms(value):
    """UTC ISO-8601 string from epoch milliseconds; None for missing/zero values."""
    try:
        ms = int(value)
    except (TypeError, ValueError):
        return None
    if ms <= 0:
        return None
    try:
        return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (OverflowError, OSError, ValueError):
        return None


def age_days_from_iso(iso_value, now=None):
    if not iso_value:
        return None
    try:
        moment = datetime.strptime(str(iso_value)[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    now = now or datetime.now(timezone.utc)
    return max(0, (now - moment).days)


# ---------------------------------------------------------------------------
# Budget
# ---------------------------------------------------------------------------


def persian_digits(text):
    return str(text).translate(str.maketrans("0123456789", _PERSIAN_DIGITS))


def format_toman(value):
    """«۲,۵۰۰,۰۰۰ تومان» — same shape the sites show and the API parses."""
    return f"{persian_digits(f'{int(value):,}')} تومان"


def _positive(value):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def budget_fields(minimum=None, maximum=None):
    """Standard budget block.

    ``budget`` keeps the legacy text (the upper bound, or the only known bound)
    so older code that parses the text still works.
    ``budget_type``: range | fixed | max_only | min_only | unknown.
    """
    low, high = _positive(minimum), _positive(maximum)
    if low and high and low > high:
        low, high = high, low
    if low and high:
        kind = "fixed" if low == high else "range"
    elif high:
        kind = "max_only"
    elif low:
        kind = "min_only"
    else:
        kind = "unknown"
    reference = high or low
    return {
        "budget": format_toman(reference) if reference else "نامشخص",
        "budget_min": low,
        "budget_max": high,
        "budget_type": kind,
    }


# ---------------------------------------------------------------------------
# Skill tags
# ---------------------------------------------------------------------------


class ItemList(list):
    """List of connector items plus non-error run statistics (``stats``)."""

    def __init__(self, items=(), stats=None):
        super().__init__(items)
        self.stats = dict(stats or {})


# ---------------------------------------------------------------------------
# Fetch reliability: robots.txt, retries, backoff and per-host pacing
# ---------------------------------------------------------------------------


class FetchError(RuntimeError):
    """A request failed after the bounded retry policy was exhausted."""

    def __init__(self, message: str, *, url: str = "", reason: str = ""):
        super().__init__(message)
        self.url = url
        self.reason = reason


class FetchBlocked(FetchError):
    """A request was deliberately not attempted for policy/access reasons."""


class RobotsBlocked(FetchBlocked):
    """robots.txt (or an unavailable robots.txt) disallows the URL."""


@dataclass(frozen=True)
class FetchPolicy:
    """Bounded HTTP behaviour shared by all connectors.

    ``max_attempts`` includes the first request. Backoff is exponential with
    ``max_backoff`` as a hard ceiling. ``Retry-After`` is honored up to
    ``max_retry_after``; a longer server demand stops the retry instead of
    sleeping indefinitely. ``min_interval`` spaces requests to the same origin.
    """

    max_attempts: int = DEFAULT_MAX_ATTEMPTS
    base_backoff: float = DEFAULT_BACKOFF_BASE
    max_backoff: float = DEFAULT_BACKOFF_MAX
    min_interval: float = DEFAULT_MIN_INTERVAL
    max_retry_after: float = DEFAULT_MAX_RETRY_AFTER
    robots_ttl: float = DEFAULT_ROBOTS_TTL
    robots_failure_ttl: float = DEFAULT_ROBOTS_FAILURE_TTL
    max_crawl_delay: float = DEFAULT_MAX_CRAWL_DELAY

    def __post_init__(self):
        object.__setattr__(self, "max_attempts", max(1, int(self.max_attempts)))
        object.__setattr__(self, "base_backoff", max(0.0, float(self.base_backoff)))
        object.__setattr__(self, "max_backoff", max(0.0, float(self.max_backoff)))
        object.__setattr__(self, "min_interval", max(0.0, float(self.min_interval)))
        object.__setattr__(self, "max_retry_after", max(0.0, float(self.max_retry_after)))
        object.__setattr__(self, "robots_ttl", max(0.0, float(self.robots_ttl)))
        object.__setattr__(self, "robots_failure_ttl", max(0.0, float(self.robots_failure_ttl)))
        object.__setattr__(self, "max_crawl_delay", max(0.0, float(self.max_crawl_delay)))


def fetch_policy_for_delay(delay: float | None = None) -> FetchPolicy:
    """Policy for a connector call; explicit ``delay=0`` keeps tests fast."""
    if delay is not None and float(delay) > 0:
        return FetchPolicy(min_interval=min(DEFAULT_MIN_INTERVAL, float(delay)))
    return FetchPolicy(min_interval=0.0, base_backoff=0.0, max_backoff=0.0)


@dataclass(frozen=True)
class RobotsRule:
    allow: bool
    pattern: str


@dataclass(frozen=True)
class RobotsPolicy:
    origin: str
    allow_all: bool = False
    disallow_all: bool = False
    rules: tuple[RobotsRule, ...] = ()
    crawl_delay: float | None = None
    source: str = "parsed"
    status_code: int | None = None
    reason: str = ""

    def allows(self, url: str) -> bool:
        if self.disallow_all:
            return False
        if self.allow_all:
            return True
        target = _robots_target(url)
        matches: list[tuple[int, bool]] = []
        for rule in self.rules:
            if _robots_pattern_regex(rule.pattern).match(target):
                matches.append((len(rule.pattern), rule.allow))
        if not matches:
            return True
        longest = max(length for length, _ in matches)
        return any(allow for length, allow in matches if length == longest)


@lru_cache(maxsize=256)
def _robots_pattern_regex(pattern: str) -> re.Pattern[str]:
    end_anchor = pattern.endswith("$")
    core = pattern[:-1] if end_anchor else pattern
    if not core:
        core = "/"
    if not core.startswith(("/", "*")):
        core = "/" + core
    pieces = []
    for char in core:
        if char == "*":
            pieces.append(".*")
        else:
            pieces.append(re.escape(char))
    return re.compile("^" + "".join(pieces) + ("$" if end_anchor else ""))


def _origin_of(url: str) -> str | None:
    try:
        parts = urlsplit(str(url or "").strip())
        if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
            return None
        host = parts.hostname.lower()
        if ":" in host:
            host = f"[{host}]"
        if parts.port:
            host = f"{host}:{parts.port}"
        return f"{parts.scheme.lower()}://{host}"
    except ValueError:
        return None


def _robots_target(url: str) -> str:
    parts = urlsplit(str(url or ""))
    target = parts.path or "/"
    if parts.query:
        target += "?" + parts.query
    return target


def parse_robots(text: str, *, origin: str, user_agent: str = CRAWLER_TOKEN) -> RobotsPolicy:
    """Parse robots.txt into a policy for this crawler.

    Supports user-agent groups, Allow/Disallow (longest match wins, Allow wins
    a tie), ``*``/``$`` wildcards and Crawl-delay. Unknown directives are
    ignored. Empty Disallow is treated as "allow all" per the common standard.
    """
    groups: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    saw_directive = False

    for raw_line in str(text or "").splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        field, value = line.split(":", 1)
        field, value = field.strip().lower(), value.strip()
        if field == "user-agent":
            if current is None or saw_directive:
                current = {"agents": [], "rules": [], "crawl_delay": None}
                groups.append(current)
                saw_directive = False
            if value:
                current["agents"].append(value.lower())
            continue
        if current is None:
            continue
        if field in ("allow", "disallow"):
            saw_directive = True
            if value:
                current["rules"].append(RobotsRule(allow=(field == "allow"), pattern=value))
        elif field == "crawl-delay":
            saw_directive = True
            try:
                crawl_delay = float(value)
            except (TypeError, ValueError):
                crawl_delay = None
            if crawl_delay is not None and crawl_delay >= 0:
                current["crawl_delay"] = crawl_delay

    token = str(user_agent or "").strip().lower()

    def match_length(group: dict[str, Any]) -> int | None:
        lengths = []
        for agent in group["agents"]:
            if agent == "*":
                continue
            if agent and (agent in token or token in agent):
                lengths.append(len(agent))
        return max(lengths) if lengths else None

    scored = [(match_length(group), group) for group in groups]
    specific = [(length, group) for length, group in scored if length is not None]
    if specific:
        best = max(length for length, _ in specific)
        selected = [group for length, group in specific if length == best]
    else:
        selected = [group for length, group in scored if "*" in group["agents"]]

    rules: list[RobotsRule] = []
    delays: list[float] = []
    for group in selected:
        rules.extend(group["rules"])
        if group["crawl_delay"] is not None:
            delays.append(float(group["crawl_delay"]))
    delay = min(max(delays), DEFAULT_MAX_CRAWL_DELAY) if delays else None
    return RobotsPolicy(
        origin=origin,
        rules=tuple(dict.fromkeys(rules)),
        crawl_delay=delay,
        source="parsed",
    )


# Robots policies are cached per HTTP client (so listing + detail pages of a
# run share one lookup) and expire after the policy TTL. Keying by the client
# also keeps independent clients/callers from inheriting each other's policy.
_ROBOTS_CACHE: "weakref.WeakKeyDictionary[Any, dict[str, tuple[RobotsPolicy, float]]]" = (
    weakref.WeakKeyDictionary()
)
_ROBOTS_FETCH_LOCKS: dict[tuple[int, str], asyncio.Lock] = {}


def clear_robots_cache(origin: str | None = None) -> None:
    """Clear cached robots policies (tests/ops); optional origin filter."""
    if origin is None:
        _ROBOTS_CACHE.clear()
        _ROBOTS_FETCH_LOCKS.clear()
        return
    key = _origin_of(origin) or str(origin)
    for cache in list(_ROBOTS_CACHE.values()):
        cache.pop(key, None)


def _robots_cache_for(client) -> dict[str, tuple[RobotsPolicy, float]]:
    try:
        cache = _ROBOTS_CACHE.get(client)
        if cache is None:
            cache = {}
            _ROBOTS_CACHE[client] = cache
        return cache
    except TypeError:
        # Unhashable / non-weakref-able clients fall back to session-local cache.
        return {}


def _cached_robots(cache, origin: str) -> RobotsPolicy | None:
    entry = cache.get(origin)
    if not entry:
        return None
    policy, expires_at = entry
    if time.monotonic() >= expires_at:
        cache.pop(origin, None)
        return None
    return policy


def _looks_like_html(text: str) -> bool:
    head = str(text or "").lstrip()[:256].lower()
    return head.startswith("<!doctype html") or head.startswith("<html") or "<html" in head


def make_client(**kwargs):
    """Create the shared polite HTTP client with bounded timeouts."""
    import httpx

    kwargs.setdefault("headers", HEADERS)
    kwargs.setdefault("timeout", httpx.Timeout(DEFAULT_TIMEOUT, connect=CONNECT_TIMEOUT))
    kwargs.setdefault("follow_redirects", True)
    return httpx.AsyncClient(**kwargs)


class FetchSession:
    """Polite wrapper around an HTTP client.

    Every ``get`` checks the cached robots policy for the origin, spaces
    requests per host, retries transient failures a bounded number of times and
    records why it stopped in ``stats``. It never solves CAPTCHAs, signs in or
    bypasses access controls: a robots denial or an auth wall is reported.
    """

    def __init__(self, client, policy: FetchPolicy | None = None, *,
                 clock=None, sleep=None):
        self.client = client
        self.policy = policy or FetchPolicy()
        self._clock = clock or time.monotonic
        self._sleep = sleep
        self._last_request_at: dict[str, float] = {}
        self._host_locks: dict[tuple[int, str], asyncio.Lock] = {}
        self._robots_cache = _robots_cache_for(client)
        self.stats: dict[str, Any] = {
            "http_requests": 0,
            "robots_fetched": 0,
            "robots_cache_hits": 0,
            "robots_blocked": 0,
            "retries": 0,
            "retry_429": 0,
            "retry_5xx": 0,
            "retry_network": 0,
            "rate_limit_waits": 0,
            "rate_limit_wait_seconds": 0.0,
            "fetch_errors": 0,
            "last_error": "",
            "stop_reason": "",
        }

    async def _sleep_for(self, seconds: float) -> None:
        seconds = max(0.0, float(seconds))
        if seconds <= 0:
            return
        if self._sleep is not None:
            await self._sleep(seconds)
        else:
            await asyncio.sleep(seconds)

    async def _wait_for_host_slot(self, origin: str, interval: float) -> None:
        import asyncio as _asyncio

        loop = _asyncio.get_running_loop()
        key = (id(loop), origin)
        lock = self._host_locks.setdefault(key, _asyncio.Lock())
        async with lock:
            now = self._clock()
            last = self._last_request_at.get(origin)
            start = now if last is None else max(now, last + max(0.0, float(interval)))
            self._last_request_at[origin] = start
        wait = start - self._clock()
        if wait > 0:
            self.stats["rate_limit_waits"] += 1
            self.stats["rate_limit_wait_seconds"] = round(
                float(self.stats["rate_limit_wait_seconds"]) + wait, 3
            )
            await self._sleep_for(wait)

    @staticmethod
    def _header_value(response, name: str):
        headers = getattr(response, "headers", None)
        if not headers:
            return None
        try:
            value = headers.get(name)
            if value is not None:
                return value
        except Exception:  # noqa: BLE001 - minimal stub responses
            pass
        try:
            for key, value in headers.items():
                if str(key).lower() == name.lower():
                    return value
        except Exception:  # noqa: BLE001
            pass
        return None

    @classmethod
    def _parse_retry_after(cls, response) -> float | None:
        raw = cls._header_value(response, "Retry-After")
        if raw is None:
            return None
        text = str(raw).strip()
        if not text:
            return None
        try:
            return max(0.0, float(text))
        except ValueError:
            pass
        try:
            moment = parsedate_to_datetime(text)
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=timezone.utc)
            return max(0.0, (moment - datetime.now(timezone.utc)).total_seconds())
        except (TypeError, ValueError, OverflowError):
            return None

    def _backoff(self, attempt: int, retry_after: float | None = None) -> float:
        if retry_after is not None:
            return max(0.0, float(retry_after))
        if self.policy.base_backoff <= 0 or self.policy.max_backoff <= 0:
            return 0.0
        delay = self.policy.base_backoff * (2 ** max(0, int(attempt) - 1))
        return min(self.policy.max_backoff, max(0.0, delay))

    async def _request_with_retries(self, url: str, origin: str, *, interval: float,
                                    context: str, request_kwargs: dict[str, Any] | None = None):
        attempts = self.policy.max_attempts
        kwargs = request_kwargs or {}
        for attempt in range(1, attempts + 1):
            await self._wait_for_host_slot(origin, interval)
            self.stats["http_requests"] += 1
            try:
                if kwargs:
                    response = await self.client.get(url, **kwargs)
                else:
                    response = await self.client.get(url)
            except Exception as exc:  # noqa: BLE001 - transport errors are retried
                error = f"{context}: network error on {url} ({type(exc).__name__}: {exc})"
                self.stats["last_error"] = error[:500]
                if attempt < attempts:
                    self.stats["retries"] += 1
                    self.stats["retry_network"] += 1
                    await self._sleep_for(self._backoff(attempt))
                    continue
                self.stats["fetch_errors"] += 1
                raise FetchError(error, url=url, reason="network_error") from exc

            status = int(getattr(response, "status_code", 0) or 0)
            if status == 429:
                if attempt < attempts:
                    retry_after = self._parse_retry_after(response)
                    if retry_after is not None and retry_after > self.policy.max_retry_after:
                        self.stats["fetch_errors"] += 1
                        self.stats["last_error"] = (
                            f"{context}: HTTP 429 on {url}; Retry-After={retry_after:.0f}s "
                            f"exceeds cap {self.policy.max_retry_after:.0f}s"
                        )[:500]
                        return response
                    delay = self._backoff(attempt, retry_after)
                    self.stats["retries"] += 1
                    self.stats["retry_429"] += 1
                    self.stats["last_error"] = (
                        f"{context}: HTTP 429 on {url}; retry {attempt}/{attempts} after {delay:.2f}s"
                    )[:500]
                    await self._sleep_for(delay)
                    continue
                self.stats["fetch_errors"] += 1
                self.stats["last_error"] = f"{context}: HTTP 429 on {url} after {attempts} attempts"
                return response

            if 500 <= status <= 599:
                if attempt < attempts:
                    delay = self._backoff(attempt)
                    self.stats["retries"] += 1
                    self.stats["retry_5xx"] += 1
                    self.stats["last_error"] = (
                        f"{context}: HTTP {status} on {url}; retry {attempt}/{attempts} after {delay:.2f}s"
                    )[:500]
                    await self._sleep_for(delay)
                    continue
                self.stats["fetch_errors"] += 1
                self.stats["last_error"] = f"{context}: HTTP {status} on {url} after {attempts} attempts"
                return response

            if status in (401, 403):
                self.stats["fetch_errors"] += 1
                self.stats["last_error"] = f"{context}: HTTP {status} on {url} (access denied; not retried)"
            return response
        raise FetchError(f"{context}: retries exhausted for {url}", url=url, reason="retry_exhausted")

    async def _load_robots(self, origin: str) -> RobotsPolicy:
        url = f"{origin}/robots.txt"
        self.stats["robots_fetched"] += 1
        try:
            response = await self._request_with_retries(
                url, origin, interval=self.policy.min_interval, context="robots"
            )
        except FetchError as exc:
            return RobotsPolicy(
                origin=origin, disallow_all=True, source="unavailable", reason=str(exc)
            )
        status = int(getattr(response, "status_code", 0) or 0)
        if status == 200:
            text = getattr(response, "text", "") or ""
            if _looks_like_html(text):
                return RobotsPolicy(
                    origin=origin, disallow_all=True, source="invalid", status_code=200,
                    reason="robots.txt returned HTML instead of robots directives",
                )
            parsed = parse_robots(text, origin=origin, user_agent=CRAWLER_TOKEN)
            return RobotsPolicy(
                origin=origin, allow_all=parsed.allow_all, disallow_all=parsed.disallow_all,
                rules=parsed.rules, crawl_delay=parsed.crawl_delay, source="parsed",
                status_code=200,
            )
        if status in (404, 410):
            return RobotsPolicy(
                origin=origin, allow_all=True, source="absent", status_code=status,
                reason=f"robots.txt absent (HTTP {status})",
            )
        reason = (f"robots.txt unavailable (HTTP {status})" if status
                  else "robots.txt unavailable (no HTTP status)")
        return RobotsPolicy(
            origin=origin, disallow_all=True, source="unavailable",
            status_code=status or None, reason=reason,
        )

    async def _robots_for(self, origin: str) -> RobotsPolicy:
        cache = self._robots_cache
        cached = _cached_robots(cache, origin)
        if cached is not None:
            self.stats["robots_cache_hits"] += 1
            return cached
        import asyncio as _asyncio

        loop = _asyncio.get_running_loop()
        lock_key = (id(loop), origin)
        lock = _ROBOTS_FETCH_LOCKS.setdefault(lock_key, _asyncio.Lock())
        async with lock:
            cached = _cached_robots(cache, origin)
            if cached is not None:
                self.stats["robots_cache_hits"] += 1
                return cached
            policy = await self._load_robots(origin)
            ttl = (self.policy.robots_ttl if policy.source in ("parsed", "absent")
                   else self.policy.robots_failure_ttl)
            cache[origin] = (policy, time.monotonic() + max(0.0, ttl))
            return policy

    async def get(self, url: str, **kwargs):
        origin = _origin_of(url)
        if origin is None:
            raise FetchError(f"invalid URL: {url!r}", url=str(url), reason="invalid_url")
        policy = await self._robots_for(origin)
        if not policy.allows(url):
            self.stats["robots_blocked"] += 1
            reason = policy.reason or "disallowed by robots.txt"
            message = f"robots.txt مانع دسترسی به {url} است ({reason})"
            self.stats["last_error"] = message[:500]
            raise RobotsBlocked(message, url=str(url), reason=reason)
        crawl_delay = min(float(policy.crawl_delay or 0.0), self.policy.max_crawl_delay)
        interval = max(self.policy.min_interval, crawl_delay)
        return await self._request_with_retries(
            str(url), origin, interval=interval, context="fetch", request_kwargs=kwargs
        )


@asynccontextmanager
async def fetch_session(client=None, *, delay: float | None = None,
                        policy: FetchPolicy | None = None):
    """Yield one shared :class:`FetchSession` for a connector run.

    A connector may pass its own raw client or an already-created session; an
    internally created client is closed on exit, a caller-owned one is not.
    """
    if isinstance(client, FetchSession):
        yield client
        return
    owns_client = client is None
    raw_client = client if client is not None else make_client()
    session = FetchSession(
        raw_client,
        policy=policy if policy is not None else fetch_policy_for_delay(delay),
    )
    try:
        yield session
    finally:
        if owns_client:
            await raw_client.aclose()


async def crawl(*, page_url, parse_page, limit=250, max_days=21, max_pages=15, delay=1.3,
                client=None, empty_message="هیچ فرصت قابل استخراجی پیدا نشد.", policy=None):
    """Polite, fault-tolerant listing crawler shared by all connectors.

    ``parse_page(html, url)`` returns ``{"items": [...], "total_pages": int|None,
    "notes": [...]}``. A broken page is reported and the next page is attempted
    (bounded consecutive failures); transport/5xx retries and robots checks are
    enforced by :class:`FetchSession`. The returned list keeps the shared
    session stats, including ``stop_reason`` and ``last_error``.
    """
    items = ItemList()
    owns_client = False
    raw_client = None
    if isinstance(client, FetchSession):
        session = client
    else:
        raw_client = client
        if raw_client is None:
            raw_client = make_client()
            owns_client = True
        session = FetchSession(
            raw_client,
            policy=policy if policy is not None else fetch_policy_for_delay(delay),
        )
    stats = session.stats
    stats.setdefault("pages_fetched", 0)
    items.stats = stats  # share live stats with the session and later detail calls
    notes: list[str] = []
    seen: set[str] = set()
    parse_failures = 0
    page_failures = 0
    max_page_failures = 2
    stop_reason = ""
    try:
        for page in range(1, max(0, int(max_pages)) + 1):
            if limit and len(items) >= limit:
                stop_reason = "limit_reached"
                break
            url = page_url(page)
            try:
                resp = await session.get(url)
            except RobotsBlocked as exc:
                notes.append(f"صفحه {page}: {exc}")
                stop_reason = "robots_disallowed"
                break
            except Exception as exc:  # noqa: BLE001 - one page must not abort the run
                page_failures += 1
                notes.append(f"صفحه {page}: خطای شبکه ({type(exc).__name__}: {exc})")
                if page_failures >= max_page_failures or page >= max_pages:
                    stop_reason = "network_error"
                    break
                if delay:
                    await asyncio.sleep(delay)
                continue
            status = int(getattr(resp, "status_code", 0) or 0)
            if status != 200:
                notes.append(f"صفحه {page}: HTTP {status}")
                if status == 429:
                    stop_reason = "rate_limited"
                    break
                if status in (401, 403):
                    stop_reason = "access_denied"
                    break
                if 500 <= status <= 599:
                    page_failures += 1
                    if page_failures >= max_page_failures or page >= max_pages:
                        stop_reason = f"http_{status}"
                        break
                    if delay:
                        await asyncio.sleep(delay)
                    continue
                stop_reason = f"http_{status}"
                break
            page_failures = 0
            stats["pages_fetched"] = stats.get("pages_fetched", 0) + 1
            try:
                parsed = parse_page(resp.text, url)
            except Exception as exc:  # noqa: BLE001 - one bad page must not stop the run
                notes.append(f"صفحه {page}: خطای تجزیه ({type(exc).__name__}: {exc})")
                parse_failures += 1
                if parse_failures >= 2 or page >= max_pages:
                    stop_reason = "parse_error"
                    break
                if delay:
                    await asyncio.sleep(delay)
                continue
            parse_failures = 0
            notes.extend(parsed.get("notes") or [])
            for stat, count in (parsed.get("stats") or {}).items():
                items.stats[stat] = items.stats.get(stat, 0) + count
            page_items = parsed.get("items") or []
            if not page_items:
                if page == 1:
                    notes.append("ساختار صفحه‌ی فهرست تغییر کرده یا فهرست خالی است.")
                stop_reason = "empty_page" if page == 1 else "no_more_items"
                break
            added = too_old = 0
            for item in page_items:
                key = item.get("url")
                if not key or key in seen:
                    continue
                seen.add(key)
                age = item.get("age_days")
                if age is not None and age > max_days:
                    too_old += 1
                    continue
                items.append(item)
                added += 1
                if limit and len(items) >= limit:
                    break
            if limit and len(items) >= limit:
                stop_reason = "limit_reached"
                break
            if added == 0:
                stop_reason = "all_items_older_than_max_days" if too_old else "no_new_items"
                break
            total_pages = parsed.get("total_pages")
            if total_pages and page >= total_pages:
                stop_reason = "last_page"
                break
            if delay and page < max_pages:
                await asyncio.sleep(delay)
        else:
            stop_reason = "max_pages_reached"
        if not stop_reason:
            stop_reason = "completed"
        stats["stop_reason"] = stop_reason
        if not items:
            combined = "; ".join(dict.fromkeys([*notes, empty_message]))
            return items, combined
        return items, "; ".join(dict.fromkeys(notes))
    except Exception as exc:  # noqa: BLE001
        stats["stop_reason"] = "crawl_error"
        stats["last_error"] = f"{type(exc).__name__}: {exc}"[:500]
        message = f"خطای اتصال/استخراج: {type(exc).__name__}: {exc}"
        return items, "; ".join(dict.fromkeys([*notes, message]))
    finally:
        if owns_client and raw_client is not None:
            await raw_client.aclose()


def dedupe_tags(tags, limit=20):
    seen, out = set(), []
    for tag in tags or []:
        text = clean_text(tag)
        key = text.casefold()
        if 2 <= len(text) <= 60 and key not in seen:
            seen.add(key)
            out.append(text)
        if len(out) >= limit:
            break
    return out
