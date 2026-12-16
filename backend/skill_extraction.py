"""استخراج مهارت‌های استاندارد از داده‌ی هر فرصت (کاملاً آفلاین و قابل توضیح).

ورودی: عنوان، توضیحات و تگ‌های رسمی منبع. خروجی فهرستی از مهارت‌های
متعارف (همان واژگان ``search_parser.SKILLS``) با منبع و روش استخراج:

- ``tag``         : از تگ رسمی سایت (اطمینان بالا، درخواست صریح)
- ``title``       : ذکر مثبت در عنوان (اطمینان متوسط، درخواست صریح)
- ``description`` : ذکر مثبت در توضیحات (اطمینان پایین؛ فقط «ذکر»)

قواعد ایمنی:
- مهارت بدون شاهد اضافه نمی‌شود؛ خانواده‌ی مهارت (Python → Django) این‌جا
  گسترش داده نمی‌شود و فقط در لایه‌ی جست‌وجو و با وزن کمتر دیده می‌شود.
- ذکر منفی («بدون React») شاهد مثبت نیست.
- aliasهای مبهم فارسی (مثل «نود» به معنی ۹۰ یا «گیت») در متن آزاد نادیده
  گرفته می‌شوند؛ در تگ‌های رسمی قابل قبول‌اند.
- چند مهارت تک‌کلمه‌ای (Express، Spring، Swift) در متن آزاد فقط با زمینه‌ی
  فنی مرتبط پذیرفته می‌شوند.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

import search_parser

SOURCE_ORDER = {"tag": 0, "title": 1, "description": 2}
CONFIDENCE = {"tag": "high", "title": "medium", "description": "low"}
METHOD = {"tag": "source_tag_alias", "title": "title_alias", "description": "description_alias"}

# aliasهای فارسی/لاتین که در متن آزاد معنای دیگری هم دارند.
AMBIGUOUS_FREE_TEXT_ALIASES = {
    "نود", "ویو", "نکست", "گیت", "کورل", "نست", "ورد",
}

# مهارت‌هایی که نام‌شان واژه‌ی عمومی هم هست: فقط با زمینه‌ی فنی پذیرفته می‌شوند.
CONTEXT_REQUIRED: dict[str, set[str]] = {
    "Express": {"Node.js", "JavaScript", "TypeScript", "NestJS"},
    "Spring": {"Java"},
    "Swift": {"iOS"},
    "Premiere": {"Video Editing", "After Effects"},
}

_PAREN_RE = re.compile(r"\(([^()]{1,40})\)")


def _tag_candidates(tag: str) -> list[str]:
    """«فوتوشاپ (Photoshop)» → [کل برچسب، «فوتوشاپ»، «Photoshop»]."""
    text = str(tag or "").strip()
    if not text:
        return []
    candidates = [text]
    inner = [m.group(1).strip() for m in _PAREN_RE.finditer(text)]
    outer = _PAREN_RE.sub(" ", text).strip()
    if outer and outer != text:
        candidates.append(outer)
    candidates.extend(inner)
    return candidates


def _free_text_mentions(text: str) -> list[tuple[str, str]]:
    """ذکرهای مثبت و غیرمبهم مهارت در متن آزاد: [(مهارت متعارف، عبارت)]."""
    mentions = search_parser.positive_skill_mentions(text)
    present = {canonical for _, _, canonical, _ in mentions}
    out: list[tuple[str, str]] = []
    for _, _, canonical, phrase in mentions:
        if phrase in AMBIGUOUS_FREE_TEXT_ALIASES:
            continue
        required = CONTEXT_REQUIRED.get(canonical)
        if required and not (required & present) and " " not in phrase:
            continue
        out.append((canonical, phrase))
    return out


def free_text_skills(text: Any) -> set[str]:
    """مهارت‌های متعارفِ ذکرشده‌ی مثبت و غیرمبهم در یک متن آزاد (برای جست‌وجو)."""
    return {canonical for canonical, _ in _free_text_mentions(str(text or ""))}


def extract(title: Any, description: Any, tags: Iterable[Any] | None = None) -> list[dict[str, Any]]:
    """مهارت‌های متعارف را با منبع و شاهد برمی‌گرداند (بدون تکرار)."""
    found: dict[str, dict[str, Any]] = {}

    def add(canonical: str, source: str, evidence: str) -> None:
        current = found.get(canonical)
        if current and SOURCE_ORDER[current["source"]] <= SOURCE_ORDER[source]:
            return
        found[canonical] = {
            "name": canonical,
            "source": source,
            "confidence": CONFIDENCE[source],
            "explicit": source in ("tag", "title"),
            "method": METHOD[source],
            "evidence": str(evidence)[:60],
        }

    for tag in tags or []:
        for candidate in _tag_candidates(str(tag)):
            for _, _, canonical in search_parser.detect_skills(candidate):
                add(canonical, "tag", str(tag))
    for canonical, phrase in _free_text_mentions(str(title or "")):
        add(canonical, "title", phrase)
    for canonical, phrase in _free_text_mentions(str(description or "")[:1500]):
        add(canonical, "description", phrase)

    return sorted(found.values(), key=lambda item: (SOURCE_ORDER[item["source"]], item["name"]))


def names(meta: Iterable[dict[str, Any]] | None, sources: Iterable[str] | None = None) -> list[str]:
    allowed = set(sources) if sources else None
    return [
        str(item.get("name"))
        for item in meta or []
        if item.get("name") and (allowed is None or item.get("source") in allowed)
    ]
