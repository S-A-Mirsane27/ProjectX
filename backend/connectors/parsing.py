"""Pure parsing/normalization utilities shared by connectors and pipeline."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from urllib.parse import urlparse, urlunparse

import categories
from . import _common as common

_PERSIAN_MONTHS = {
    "فروردین": 1, "اردیبهشت": 2, "خرداد": 3, "تیر": 4, "مرداد": 5,
    "شهریور": 6, "مهر": 7, "آبان": 8, "آذر": 9, "دی": 10, "بهمن": 11, "اسفند": 12,
}


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def strip_html(value) -> str:
    text = str(value or "")
    if "<" not in text and ">" not in text:
        return common.clean_text(text)
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(text, "html.parser")
    for br in soup.find_all("br"):
        br.replace_with(" ")
    for block in soup.find_all(["p", "div", "li", "h1", "h2", "h3", "h4", "tr"]):
        block.append(" ")
    return common.clean_text(soup.get_text(" ", strip=True))


def parse_json_ld(soup) -> list[dict]:
    import json
    out: list[dict] = []
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(script.get_text())
        except (TypeError, ValueError):
            continue
        if isinstance(data, dict):
            out.append(data)
        elif isinstance(data, list):
            out.extend(x for x in data if isinstance(x, dict))
    return out


def _is_gregorian_leap(year: int) -> bool:
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def jalali_to_gregorian(jy: int, jm: int, jd: int) -> tuple[int, int, int]:
    """Convert a Jalali date to Gregorian (jalaali algorithm, pure offline)."""
    jy += 1595
    days = (
        -355668
        + 365 * jy
        + (jy // 33) * 8
        + ((jy % 33) + 3) // 4
        + jd
        + ((jm - 1) * 31 if jm < 7 else (jm - 7) * 30 + 186)
    )
    gy = 400 * (days // 146097)
    days %= 146097
    if days > 36524:
        days -= 1
        gy += 100 * (days // 36524)
        days %= 36524
        if days >= 365:
            days += 1
    gy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        gy += (days - 1) // 365
        days = (days - 1) % 365
    gd = days + 1
    sal_a = [0, 31, 29 if _is_gregorian_leap(gy) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    gm = 0
    while gm < 13 and gd > sal_a[gm]:
        gd -= sal_a[gm]
        gm += 1
    return gy, gm, gd


def parse_jalali_date(value) -> str | None:
    """Return ISO date (YYYY-MM-DD) from common Jalali representations."""
    text = common.clean_text(common.to_en_digits(value))
    if not text:
        return None
    year = month = day = None
    m = re.search(r"(?<!\d)(1[34]\d{2})\s*[/\-.]\s*(\d{1,2})\s*[/\-.]\s*(\d{1,2})(?!\d)", text)
    if m:
        year, month, day = int(m.group(1)), int(m.group(2)), int(m.group(3))
    else:
        m = re.search(r"(?<!\d)(\d{1,2})\s+([\u0600-\u06FF]+)\s+(1[34]\d{2})(?!\d)", text)
        if m and m.group(2) in _PERSIAN_MONTHS:
            day, month, year = int(m.group(1)), _PERSIAN_MONTHS[m.group(2)], int(m.group(3))
        else:
            m = re.search(r"(1[34]\d{2})\s+([\u0600-\u06FF]+)\s+(\d{1,2})(?!\d)", text)
            if m and m.group(2) in _PERSIAN_MONTHS:
                year, month, day = int(m.group(1)), _PERSIAN_MONTHS[m.group(2)], int(m.group(3))
    if not (year and month and day) or not (1 <= month <= 12 and 1 <= day <= 31):
        return None
    try:
        gy, gm, gd = jalali_to_gregorian(year, month, day)
        # round-trip calendar bounds check
        if not (1 <= gm <= 12 and 1 <= gd <= 31):
            return None
        return f"{gy:04d}-{gm:02d}-{gd:02d}"
    except Exception:
        return None


def normalize_iso_date(value) -> str | None:
    """Normalize a Gregorian date/datetime to ISO-8601; None if invalid."""
    text = common.clean_text(common.to_en_digits(value))
    if not text:
        return None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        try:
            datetime.strptime(text, "%Y-%m-%d")
            return text
        except ValueError:
            return None
    # ISO datetime with Z or offset / milliseconds
    candidate = text.replace("Z", "+00:00").replace("z", "+00:00")
    try:
        dt = datetime.fromisoformat(candidate)
    except ValueError:
        for fmt in ("%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d"):
            try:
                dt = datetime.strptime(text, fmt)
                break
            except ValueError:
                continue
        else:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    dt = dt.astimezone(timezone.utc)
    if text and len(text) <= 10:
        return dt.strftime("%Y-%m-%d")
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_amounts_toman(value, default_unit: str = "IRT") -> list[int]:
    """Extract Toman amounts from a price label, supporting Persian digits.

    Explicit «ریال» (when no «تومان» is present) is converted to Toman by
    dividing by 10, because the internal canonical currency is IRR. Missing
    values never produce zero or a guessed number.
    """
    text = common.to_en_digits(str(value or ""))
    if not text:
        return []
    text = re.sub(r"(?<=\d)[,٬،\s\u200c](?=\d)", "", text)
    unit_is_rial = "ریال" in text and "تومان" not in text and "تومن" not in text
    if default_unit.upper() == "IRR" and "تومان" not in text and "تومن" not in text:
        unit_is_rial = True
    multipliers = {"هزار": 1_000, "میلیون": 1_000_000, "میلیارد": 1_000_000_000}
    out: list[int] = []
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*(هزار|میلیون|میلیارد)?", text):
        number = float(m.group(1))
        number *= multipliers.get(m.group(2) or "", 1)
        amount = int(round(number))
        if unit_is_rial:
            amount //= 10
        if amount > 0:
            out.append(amount)
    return out


def price_hint_from_text(value) -> tuple[str | None, str | None]:
    """Detect non-numeric price types/units in raw Persian price text.

    Returns ``(price_type_hint, price_unit)``.
    """
    text = categories.normalize(value)
    if not text:
        return None, None
    if any(x in text for x in ("رایگان", "free")):
        return "free", "project"
    if any(x in text for x in ("حراج", "auction", "مزایده")):
        return "auction", "project"
    if any(x in text for x in ("توافقی", "مذاکره", "negotiable", "قابل مذاکره")):
        return "negotiable", "project"
    if any(x in text for x in ("ساعتی", "در ساعت", "per hour", "hourly")):
        return "hourly", "hour"
    if any(x in text for x in ("ماهانه", "در ماه", "per month")):
        return "range", "month"
    if any(x in text for x in ("روزانه", "در روز", "per day")):
        return "range", "day"
    return None, "project"


def status_from_text(value) -> str:
    text = categories.normalize(value)
    if not text:
        return "unknown"
    if any(x in text for x in ("بسته", "پایان یافته", "منقضی", "closed", "expired", "rejected", "cancelled", "لغو")):
        return "closed"
    if any(x in text for x in ("باز", "در حال پذیرش", "آماده دریافت", "active", "open", "approved")):
        return "open"
    if any(x in text for x in ("متوقف", "paused", "pending", "در انتظار تایید")):
        return "paused"
    return "unknown"


def parse_duration_days(value) -> int | None:
    text = categories.normalize(common.to_en_digits(value))
    if not text:
        return None
    m = re.search(r"(\d+)\s*(روز|روزه|هفته|ماه|سال)", text)
    if not m:
        return None
    number = int(m.group(1))
    unit = m.group(2)
    return number * {"روز": 1, "روزه": 1, "هفته": 7, "ماه": 30, "سال": 365}[unit]


def canonical_url_key(value) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    try:
        parsed = urlparse(raw)
    except ValueError:
        return raw.casefold()
    host = (parsed.hostname or "").lower().removeprefix("www.")
    path = (parsed.path or "").rstrip("/")
    return f"{host}{path}" if host else raw.casefold()


def text_dedup_hash(title, description) -> str:
    norm_title = re.sub(r"\s+", " ", categories.normalize(title or "")).strip()
    norm_desc = re.sub(r"\s+", " ", categories.normalize(description or "")).strip()[:240]
    if not norm_title or not norm_desc:
        return ""
    return hashlib.sha256(f"{norm_title}|{norm_desc}".encode("utf-8")).hexdigest()


def make_content_hash(payload: dict) -> str:
    import json
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


def clean_url(value) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    try:
        parsed = urlparse(raw)._replace(fragment="")
    except ValueError:
        return raw
    return urlunparse(parsed)


def project_id_from_url(url: str) -> str:
    raw = str(url or "").strip()
    if not raw:
        return ""
    try:
        path = urlparse(raw).path.rstrip("/")
    except ValueError:
        return raw
    return path.rsplit("/", 1)[-1] if path else ""


def to_int_or_none(value) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    digits = re.sub(r"[^0-9]", "", common.to_en_digits(value))
    if not digits:
        return None
    try:
        return int(digits)
    except ValueError:
        return None


def to_float_or_none(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = common.clean_text(common.to_en_digits(value)).replace("٬", "").replace(",", "")
    m = re.search(r"-?\d+(?:\.\d+)?", text)
    if not m:
        return None
    try:
        return float(m.group(0))
    except ValueError:
        return None
