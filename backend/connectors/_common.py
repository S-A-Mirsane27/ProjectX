"""Shared, source-independent helpers for ProjectX connectors.

Nothing here guesses data: every helper returns ``None`` (or an empty value)
when the input does not contain the information, so connectors can keep
"unknown" distinct from zero.
"""
import re
from datetime import datetime, timezone

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36",
    "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8",
}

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


async def crawl(*, page_url, parse_page, limit=250, max_days=21, max_pages=15, delay=1.3,
                client=None, empty_message="هیچ فرصت قابل استخراجی پیدا نشد."):
    """Polite, fault-tolerant listing crawler shared by all connectors.

    ``parse_page(html, url)`` returns ``{"items": [...], "total_pages": int|None,
    "notes": [...]}``. A broken page never aborts the whole run: it is recorded
    in the returned note string and (after two consecutive parse failures or any
    network/HTTP error) crawling stops with whatever was already collected.
    """
    import asyncio
    import httpx

    items, seen, notes = ItemList(), set(), []
    owns_client = client is None
    if owns_client:
        client = httpx.AsyncClient(headers=HEADERS, timeout=25, follow_redirects=True)
    try:
        parse_failures = 0
        for page in range(1, max_pages + 1):
            url = page_url(page)
            try:
                resp = await client.get(url)
            except httpx.HTTPError as exc:
                notes.append(f"صفحه {page}: خطای شبکه ({type(exc).__name__}: {exc})")
                break
            if resp.status_code != 200:
                notes.append(f"HTTP {resp.status_code} در صفحه {page}")
                break
            try:
                parsed = parse_page(resp.text, url)
            except Exception as exc:  # noqa: BLE001 - one bad page must not stop the run
                notes.append(f"صفحه {page}: خطای تجزیه ({type(exc).__name__}: {exc})")
                parse_failures += 1
                if parse_failures >= 2:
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
                if len(items) >= limit:
                    return items, "; ".join(dict.fromkeys(notes))
            total_pages = parsed.get("total_pages")
            if added == 0:
                break
            if total_pages and page >= total_pages:
                break
            if delay and page < max_pages:
                await asyncio.sleep(delay)
        if not items:
            return [], "; ".join(dict.fromkeys([*notes, empty_message]))
        return items, "; ".join(dict.fromkeys(notes))
    except Exception as exc:  # noqa: BLE001
        return [], f"خطای اتصال/استخراج: {type(exc).__name__}: {exc}"
    finally:
        if owns_client:
            await client.aclose()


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
