"""ProjectX — تحلیل‌گر محلی جست‌وجوی زبان طبیعی فارسی.

این ماژول کاملاً آفلاین و قاعده‌محور است: هیچ درخواست شبکه‌ای، کلید API،
سرویس ابری یا مدل زبانی بیرونی استفاده نمی‌کند. وظیفه‌ی آن فقط «استخراج
فیلترهای ساختاریافته» از عبارت فارسی است؛ اجرای جست‌وجو در
``/api/opportunities`` انجام می‌شود و این ماژول هیچ SQL یا دیتابیسی نمی‌بیند.

قواعد مهم:
- ارقام فارسی/عربی، ی/ک عربی، نیم‌فاصله و فاصله‌های اضافی نرمال می‌شوند.
- مهارت‌ها با فهرست واژگان فارسی/انگلیسی شناسایی می‌شوند.
- «و» => همه با هم (AND)، «یا» => یکی کافی است (OR)،
  «بدون/به جز/غیر از» => حذف (NOT).
- «فقط همین مهارت‌ها» => تطبیق دقیق مهارت‌ها.
- بودجه فقط با واحد پول یا بازه‌ی عددی روشن استخراج می‌شود؛ مبلغ مبهم
  (مثلاً «بودجه‌ی خوب» یا «۵ میلیون» بدون حداقل/حداکثر) هرگز حدس زده
  نمی‌شود و به‌جای آن سؤال شفاف‌سازی برگردانده می‌شود.
- دسته‌بندی‌ها از همان تاکسونومی ``backend/categories.py`` گرفته می‌شوند.

خروجی ``parse`` یک دیکشنری با کلیدهای ``filters`` و ``api_params`` است.
"""

from __future__ import annotations

import os
import re
from functools import lru_cache
from typing import Any, Iterable

import categories

DEFAULT_MAX_QUERY_LENGTH = 500


# ---------------------------------------------------------------------------
# خطاها و لایه‌ی Provider
# ---------------------------------------------------------------------------


class ParserError(Exception):
    """خطای پایه‌ی تحلیل‌گر."""


class QueryTooLong(ParserError):
    """عبارت جست‌وجو از سقف مجاز بلندتر است."""

    def __init__(self, limit: int):
        self.limit = limit
        super().__init__(f"query is longer than {limit} characters")


class ProviderDisabled(ParserError):
    """Provider بیرونی در این نسخه غیرفعال است."""


class SearchParserProvider:
    """رابط مشترک Providerها؛ استخراج از اجرای جست‌وجو جدا است."""

    name = "base"

    def parse(self, query: str) -> dict[str, Any]:  # pragma: no cover - interface
        raise NotImplementedError


class RuleBasedProvider(SearchParserProvider):
    """تحلیل‌گر قاعده‌محور محلی (پیش‌فرض)."""

    name = "local-rules"

    def parse(self, query: str) -> dict[str, Any]:
        return _parse_local(query)


class ExternalProvider(SearchParserProvider):
    """جای‌گیر Provider بیرونی؛ عمداً غیرفعال است.

    هیچ کلید یا آدرسی در کد نیست. اگر در آینده لازم شد، باید پشت همان
    رابط و با تنظیم محیط فعال شود. تا آن زمان هر فراخوانی خطای روشن
    برمی‌گرداند تا هرگز به‌طور ناخواسته به سرویس بیرونی وصل نشویم.
    """

    name = "external"

    def parse(self, query: str) -> dict[str, Any]:
        raise ProviderDisabled("external parser provider is disabled")


_LOCAL_PROVIDER = RuleBasedProvider()
_EXTERNAL_PROVIDER = ExternalProvider()


def _max_query_length() -> int:
    raw = os.getenv("PROJECTX_SEARCH_PARSER_MAX_QUERY", "")
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = DEFAULT_MAX_QUERY_LENGTH
    return max(20, min(value, 2000))


def get_provider() -> SearchParserProvider:
    """Provider فعال را از محیط می‌خواند؛ پیش‌فرض محلی است."""
    choice = os.getenv("PROJECTX_SEARCH_PARSER_PROVIDER", "local").strip().lower()
    if choice in {"", "local", "rules", "rule", "rule-based", "offline"}:
        return _LOCAL_PROVIDER
    if choice in {"external", "llm", "api", "openrouter", "remote"}:
        return _EXTERNAL_PROVIDER
    # مقدار ناشناخته با امن‌ترین گزینه (محلی) اجرا می‌شود.
    return _LOCAL_PROVIDER


def parse(query: str) -> dict[str, Any]:
    """عبارت فارسی را به فیلترهای ساختاریافته تبدیل می‌کند."""
    raw = str(query or "")
    limit = _max_query_length()
    if len(raw) > limit:
        raise QueryTooLong(limit)
    return get_provider().parse(raw)


# ---------------------------------------------------------------------------
# نرمال‌سازی
# ---------------------------------------------------------------------------


def normalize(text: Any) -> str:
    """نرمال‌سازی فارسی/عربی برای تطبیق یکنواخت (با حافظه‌ی نهان؛ خروجی خالص است)."""
    return _normalize_cached(str(text or ""))


@lru_cache(maxsize=65536)
def _normalize_cached(text: str) -> str:
    value = categories.normalize(text)
    value = value.replace("،", ",").replace("؛", ";").replace("٪", "%")
    for dash in ("–", "—", "−"):
        value = value.replace(dash, "-")
    value = value.replace("+", " + ")
    value = re.sub(r"\s*-\s*", " - ", value)
    value = re.sub(r"\s+", " ", value)
    return value.strip()


def _to_number(token: str) -> float | None:
    cleaned = str(token or "").replace(",", "").replace("٬", "").strip()
    try:
        return float(cleaned)
    except (TypeError, ValueError):
        return None


_WORD_NUMBERS = {
    "یک": 1, "دو": 2, "سه": 3, "چهار": 4, "پنج": 5, "شش": 6, "شیش": 6,
    "هفت": 7, "هشت": 8, "نه": 9, "ده": 10, "یازده": 11, "دوازده": 12,
    "سیزده": 13, "چهارده": 14, "پانزده": 15, "شانزده": 16, "هفده": 17,
    "هجده": 18, "نوزده": 19, "بیست": 20, "سی": 30, "چهل": 40, "پنجاه": 50,
    "شصت": 60, "هفتاد": 70, "هشتاد": 80, "نود": 90, "صد": 100,
    "دویست": 200, "سیصد": 300, "چهارصد": 400, "پانصد": 500,
    "ششصد": 600, "هفتصد": 700, "هشتصد": 800, "نهصد": 900,
}

_WORD_NUMBER_RE = re.compile(
    r"(?<![\w])(" + "|".join(sorted(map(re.escape, _WORD_NUMBERS), key=len, reverse=True)) + r")"
    r"(?=\s*(?:هزار|میلیون|میلیارد|تومان|تومن|ریال|روز|هفته|ماه|ساعت|پیشنهاد))"
)


def _replace_word_numbers(text: str) -> str:
    def repl(match: re.Match[str]) -> str:
        return str(_WORD_NUMBERS.get(match.group(1), match.group(1)))

    return _WORD_NUMBER_RE.sub(repl, text)


# ---------------------------------------------------------------------------
# واژگان مهارت‌ها (فارسی/انگلیسی)
# ---------------------------------------------------------------------------

# هر کلید، نام متعارف انگلیسی مهارت است؛ label برای نمایش فارسی است.
SKILLS: dict[str, dict[str, Any]] = {
    "React": {"label": "ری‌اکت", "aliases": ["ری اکت", "ریکت", "react", "reactjs", "react.js"]},
    "Next.js": {"label": "نکست‌جی‌اس", "aliases": ["نکست", "نکست جی اس", "nextjs", "next.js"]},
    "Vue.js": {"label": "ویو", "aliases": ["ویو", "vue", "vuejs", "vue.js"]},
    "Angular": {"label": "انگولار", "aliases": ["انگولار", "angular"]},
    "JavaScript": {"label": "جاوااسکریپت", "aliases": ["جاوا اسکریپت", "جاوااسکریپت", "javascript", "js"]},
    "TypeScript": {"label": "تایپ‌اسکریپت", "aliases": ["تایپ اسکریپت", "تایپ‌اسکریپت", "typescript"]},
    "Node.js": {"label": "نود‌جی‌اس", "aliases": ["نود", "نود جی اس", "node", "node js", "nodejs", "node.js"]},
    "Express": {"label": "اکسپرس", "aliases": ["اکسپرس", "express", "expressjs", "express.js"]},
    "NestJS": {"label": "نست‌جی‌اس", "aliases": ["نست جی اس", "nestjs", "nest.js", "nest js"]},
    "Python": {"label": "پایتون", "aliases": ["پایتون", "python", "py"]},
    "Django": {"label": "جنگو", "aliases": ["جنگو", "django"]},
    "FastAPI": {"label": "فست‌ای‌پی‌آی", "aliases": ["فست ای پی آی", "fast api", "fastapi"]},
    "Flask": {"label": "فلاسک", "aliases": ["فلاسک", "flask"]},
    "PHP": {"label": "پی‌اچ‌پی", "aliases": ["پی اچ پی", "php"]},
    "Laravel": {"label": "لاراول", "aliases": ["لاراول", "laravel"]},
    "WordPress": {"label": "وردپرس", "aliases": ["وردپرس", "ورد پرس", "wordpress"]},
    "WooCommerce": {"label": "ووکامرس", "aliases": ["ووکامرس", "وو کامرس", "woocommerce"]},
    "Elementor": {"label": "المنتور", "aliases": ["المنتور", "المنتور", "elementor"]},
    "HTML": {"label": "اچ‌تی‌ام‌ال", "aliases": ["اچ تی ام ال", "html"]},
    "CSS": {"label": "سی‌اس‌اس", "aliases": ["سی اس اس", "css"]},
    "Tailwind CSS": {"label": "تیلویند", "aliases": ["تیلویند", "tailwind", "tailwindcss"]},
    "Bootstrap": {"label": "بوت‌استرپ", "aliases": ["بوت استرپ", "bootstrap"]},
    "SQL": {"label": "اس‌کیو‌ال", "aliases": ["اس کیو ال", "sql"]},
    "SQLite": {"label": "اس‌کیو‌لایت", "aliases": ["اس کیو لایت", "sqlite"]},
    "MySQL": {"label": "مای‌اس‌کیو‌ال", "aliases": ["مای اس کیو ال", "mysql"]},
    "PostgreSQL": {"label": "پستگرس", "aliases": ["پستگرس", "postgres", "postgresql"]},
    "MongoDB": {"label": "مونگو", "aliases": ["مونگو", "mongodb"]},
    "Docker": {"label": "داکر", "aliases": ["داکر", "docker"]},
    "Kubernetes": {"label": "کوبرنتیز", "aliases": ["کوبرنتیز", "kubernetes", "k8s"]},
    "Linux": {"label": "لینوکس", "aliases": ["لینوکس", "linux"]},
    "Git": {"label": "گیت", "aliases": ["گیت", "git"]},
    "Figma": {"label": "فیگما", "aliases": ["فیگما", "figma"]},
    "Photoshop": {"label": "فتوشاپ", "aliases": ["فتوشاپ", "photoshop"]},
    "Illustrator": {"label": "ایلاستریتور", "aliases": ["ایلاستریتور", "ایلوستریتور", "illustrator"]},
    "CorelDRAW": {"label": "کورل‌دراو", "aliases": ["کورل", "کورل دراو", "coreldraw"]},
    "UI/UX": {"label": "رابط کاربری", "aliases": [
        "طراحی رابط کاربری", "طراحی رابط", "طراحی تجربه کاربری", "طراحی ui/ux", "طراحی ui ux",
        "طراحی ui", "طراحی ux", "رابط کاربری", "تجربه کاربری", "ui/ux", "ui ux", "uiux", "ui", "ux",
        "طراحی یو آی", "طراحی یو ایکس", "یو آی", "یو ای", "یو ایکس", "یوآی", "یوایکس",
    ]},
    "SEO": {"label": "سئو", "aliases": ["سئو", "seo"]},
    "Flutter": {"label": "فلاتر", "aliases": ["فلاتر", "flutter"]},
    "React Native": {"label": "ری‌اکت نیتیو", "aliases": ["ری اکت نیتیو", "react native"]},
    "Android": {"label": "اندروید", "aliases": ["اندروید", "android"]},
    "iOS": {"label": "آی‌او‌اس", "aliases": ["آی او اس", "ios", "آیفون"]},
    "Swift": {"label": "سوییفت", "aliases": ["سوییفت", "swift"]},
    "Kotlin": {"label": "کاتلین", "aliases": ["کاتلین", "kotlin"]},
    "Unity": {"label": "یونیتی", "aliases": ["یونیتی", "unity"]},
    "Machine Learning": {"label": "یادگیری ماشین", "aliases": ["یادگیری ماشین", "ماشین لرنینگ", "machine learning"]},
    "Artificial Intelligence": {"label": "هوش مصنوعی", "aliases": ["هوش مصنوعی", "artificial intelligence"]},
    "TensorFlow": {"label": "تنسورفلو", "aliases": ["تنسورفلو", "tensorflow"]},
    "PyTorch": {"label": "پای‌تورچ", "aliases": ["پای تورچ", "pytorch"]},
    "Pandas": {"label": "پانداز", "aliases": ["پانداز", "pandas"]},
    "NumPy": {"label": "نام‌پای", "aliases": ["نام پای", "numpy"]},
    "Data Analysis": {"label": "تحلیل داده", "aliases": ["تحلیل داده", "آنالیز داده", "data analysis"]},
    "Excel": {"label": "اکسل", "aliases": ["اکسل", "excel"]},
    "Video Editing": {"label": "تدوین ویدئو", "aliases": ["تدوین ویدئو", "تدوین ویدیو", "ادیت ویدئو", "video editing"]},
    "After Effects": {"label": "افترافکت", "aliases": ["افترافکت", "after effects"]},
    "Premiere": {"label": "پریمیر", "aliases": ["پریمیر", "premiere"]},
    "Translation": {"label": "ترجمه", "aliases": ["ترجمه", "translation"]},
    "Content Writing": {"label": "تولید محتوا", "aliases": ["تولید محتوا", "محتوای سئو", "content writing"]},
    "Copywriting": {"label": "کپی‌رایتینگ", "aliases": ["کپی رایتینگ", "copywriting"]},
    "Graphic Design": {"label": "طراحی گرافیک", "aliases": ["طراحی گرافیک", "گرافیک", "graphic design"]},
    "Logo Design": {"label": "طراحی لوگو", "aliases": ["طراحی لوگو", "لوگو", "logo design"]},
    "Digital Marketing": {"label": "دیجیتال مارکتینگ", "aliases": ["دیجیتال مارکتینگ", "بازاریابی دیجیتال", "digital marketing"]},
    "Google Ads": {"label": "گوگل ادز", "aliases": ["گوگل ادز", "google ads"]},
    "Telegram Bot": {"label": "ربات تلگرام", "aliases": ["ربات تلگرام", "telegram bot"]},
    "MATLAB": {"label": "متلب", "aliases": ["متلب", "matlab"]},
    "AutoCAD": {"label": "اتوکد", "aliases": ["اتوکد", "اتو کد", "autocad"]},
    "SolidWorks": {"label": "سالیدورکس", "aliases": ["سالیدورکس", "سالیدورک", "سالید ورک", "سالیدوک", "solidworks"]},
    "SPSS": {"label": "اس‌پی‌اس‌اس", "aliases": ["اس پی اس اس", "spss"]},
    "Arduino": {"label": "آردوینو", "aliases": ["آردوینو", "اردوینو", "arduino"]},
    "Blender": {"label": "بلندر", "aliases": ["بلندر", "blender"]},
    "Java": {"label": "جاوا", "aliases": ["جاوا", "java"]},
    "Spring": {"label": "اسپرینگ", "aliases": ["اسپرینگ", "spring", "spring boot"]},
    "ASP.NET": {"label": "ای‌اس‌پی‌دات‌نت", "aliases": ["ای اس پی دات نت", "asp.net", "asp net", "aspnet"]},
    "C#/.NET": {"label": "سی‌شارپ", "aliases": ["سی شارپ", "c#", ".net", "dotnet"]},
}


# خانواده‌های کنترل‌شده‌ی مهارت‌ها: کلید، مهارت پایه/زبان است و اعضا فقط
# ابزارها و فریم‌ورک‌های واقعاً وابسته به همان پایه هستند. رابطه یک‌طرفه
# تعریف شده است تا مثلاً جست‌وجوی React همه‌ی پروژه‌های JavaScript را
# برنگرداند و React با React Native اشتباه گرفته نشود.
SKILL_FAMILIES: dict[str, tuple[str, ...]] = {
    "Python": ("Django", "Flask", "FastAPI", "Pandas", "NumPy", "PyTorch", "TensorFlow"),
    "JavaScript": ("React", "Vue.js", "Angular", "Node.js", "Next.js", "TypeScript"),
    "Node.js": ("Express", "NestJS"),
    "PHP": ("Laravel", "WordPress", "WooCommerce", "Elementor"),
    "Java": ("Spring",),
    "C#/.NET": ("ASP.NET",),
    "SQL": ("MySQL", "PostgreSQL", "SQLite"),
    "Graphic Design": ("Photoshop", "Illustrator", "CorelDRAW", "Logo Design"),
    "UI/UX": ("Figma",),
    "Video Editing": ("Premiere", "After Effects"),
    "Machine Learning": ("TensorFlow", "PyTorch"),
    "Artificial Intelligence": ("Machine Learning", "TensorFlow", "PyTorch"),
}


def _build_alias_table() -> list[tuple[str, str]]:
    table: dict[str, str] = {}
    for canonical, data in SKILLS.items():
        for alias in [canonical, *data.get("aliases", [])]:
            norm = normalize(alias)
            if norm and norm not in table:
                table[norm] = canonical
    return sorted(table.items(), key=lambda item: (-len(item[0]), item[0]))


_ALIAS_TABLE = _build_alias_table()


def _boundary_regex(term: str) -> re.Pattern[str]:
    escaped = re.escape(term).replace(r"\ ", r"\s+")
    return re.compile(r"(?<![\w])" + escaped + r"(?![\w])", re.IGNORECASE)


def _skill_alias_regex(term: str) -> re.Pattern[str]:
    """مرز واژه برای alias مهارت؛ aliasهای فارسی پسوندهای رایج (وردپرسی، پایتون‌ها) را می‌پذیرند."""
    escaped = re.escape(term).replace(r"\ ", r"\s+")
    suffix = "" if re.search(r"[a-z0-9]", term) else r"(?:ی|ها|های|هایی|ای|ان)?"
    return re.compile(r"(?<![\w])" + escaped + suffix + r"(?![\w])", re.IGNORECASE)


_ALIAS_REGEX = {alias: _skill_alias_regex(alias) for alias, _ in _ALIAS_TABLE}
_ALIAS_ORDER = [alias for alias, _ in _ALIAS_TABLE]
_ALIAS_CANON = dict(_ALIAS_TABLE)


def _overlaps(span: tuple[int, int], spans: Iterable[tuple[int, int]]) -> bool:
    start, end = span
    return any(not (end <= a or start >= b) for a, b in spans)


def _find_skills(text: str) -> list[tuple[int, int, str]]:
    """همه‌ی مهارت‌های ذکرشده را با طولانی‌ترین تطبیق پیدا می‌کند."""
    found: list[tuple[int, int, str]] = []
    occupied: list[tuple[int, int]] = []
    for alias in _ALIAS_ORDER:
        # پیش‌فیلتر ارزان: اگر خود alias زیررشته‌ی متن نیست، regex اجرا نمی‌شود.
        if alias not in text:
            continue
        canonical = _ALIAS_CANON.get(alias)
        if not canonical:
            continue
        for match in _ALIAS_REGEX[alias].finditer(text):
            span = match.span()
            if _overlaps(span, occupied):
                continue
            found.append((span[0], span[1], canonical))
            occupied.append(span)
    found.sort(key=lambda item: item[0])
    return found


@lru_cache(maxsize=4096)
def skill_forms(skill: str) -> tuple[str, ...]:
    """همه‌ی شکل‌های نرمال‌شده‌ی یک مهارت برای تطبیق در فیلترها."""
    key = normalize(skill)
    canonical = key if key in SKILLS else _ALIAS_CANON.get(key)
    if canonical is None:
        return (key,) if key else ()
    data = SKILLS[canonical]
    forms = {normalize(canonical), *(normalize(alias) for alias in data.get("aliases", []))}
    forms.discard("")
    return tuple(sorted(forms, key=lambda item: (-len(item), item)))


@lru_cache(maxsize=4096)
def canonical_skill(skill: str) -> str | None:
    """نام متعارف یک مهارت/alias را برمی‌گرداند؛ ناشناخته‌ها None."""
    key = normalize(skill)
    if not key:
        return None
    if key in SKILLS:
        return key
    return _ALIAS_CANON.get(key)


_RELATED_CACHE: dict[str, tuple[str, ...]] = {}


def related_skills(skill: str) -> tuple[str, ...]:
    """مهارت و اعضای خانواده‌ی کنترل‌شده‌ی آن (بدون زنجیره‌ی بی‌پایان).

    مثال: Python → Python, Django, Flask, FastAPI, ...
    این تابع فقط برای فیلترهای زبان طبیعی استفاده می‌شود؛ خروجی پارسر و
    تطبیق exact تغییری نمی‌کند.
    """
    key = normalize(skill)
    cached = _RELATED_CACHE.get(key)
    if cached is not None:
        return cached
    canonical = canonical_skill(key)
    if canonical is None:
        result = (key,) if key else ()
    else:
        members = tuple(member for member in SKILL_FAMILIES.get(canonical, ()) if member in SKILLS)
        result = (canonical, *members)
    _RELATED_CACHE[key] = result
    return result


_FORM_PATTERN_CACHE: dict[str, re.Pattern[str]] = {}


def _form_pattern(form: str) -> re.Pattern[str]:
    """الگوی تطبیق یک شکل مهارت: مرز واژه برای لاتین، زیررشته برای فارسی."""
    pattern = _FORM_PATTERN_CACHE.get(form)
    if pattern is None:
        if re.search(r"[a-z0-9]", form):
            pattern = _boundary_regex(form)
        else:
            # مرز واژه‌ی فارسی با پسوندهای رایج (وردپرسی، پایتون‌ها)؛ بدون این مرز،
            # «گیت» داخل «گیتار» و «نود» داخل «نودل» به‌اشتباه مهارت شناخته می‌شد.
            escaped = re.escape(form).replace(r"\ ", r"\s+")
            pattern = re.compile(
                r"(?<![\u0600-\u06FF])" + escaped + r"(?:ی|ها|های|هایی|ای|ان)?(?![\u0600-\u06FF])"
            )
        _FORM_PATTERN_CACHE[form] = pattern
    return pattern


def detect_skills(text: str) -> list[tuple[int, int, str]]:
    """مهارت‌های موجود در متن را با طولانی‌ترین alias پیدا می‌کند."""
    return _find_skills(normalize(text))


def text_has_skill(
    text: str,
    skill: str,
    detected: list[tuple[int, int, str]] | None = None,
) -> bool:
    """تطبیق متنی یک مهارت با اولویت aliasهای بلندتر.

    اگر در همان موقعیت، alias بلندتری از مهارت دیگری شروع شود (مثلاً
    «جاوااسکریپت» برای «جاوا» یا «ری اکت نیتیو» برای «ری اکت»)، تطبیق
    کوتاه‌تر نادیده گرفته می‌شود تا مهارت‌های مشابه با هم اشتباه نشوند.
    """
    normalized = normalize(skill)
    forms = skill_forms(normalized)
    if not forms:
        return False
    requested = set(forms)
    if detected is None:
        detected = detect_skills(text)
    for form in forms:
        for match in _form_pattern(form).finditer(text):
            start, end = match.span()
            shadowed = False
            for alias_start, alias_end, canonical in detected:
                if alias_start != start or alias_end <= end:
                    continue
                other = set(skill_forms(canonical))
                if other and not (other & requested):
                    shadowed = True
                    break
            if not shadowed:
                return True
    return False


_TEXT_PREFIX_NEG_RE = re.compile(
    r"(?<![\w])(?:بدون|به\s+جز|به\s+غیر\s+از|غیر\s+از|عدم(?:\s+نیاز(?:\s+به)?)?"
    r"|بی\s+نیاز(?:\s+(?:از|به))?|without|except)"
    r"(?:\s+(?:نیاز\s+به|نیاز|طراحی|استفاده\s+از|استفاده|کار\s+با|کدنویسی\s+با|از|به)){0,3}\s*$",
    re.IGNORECASE,
)


def text_has_skill_positive(
    text: str,
    skill: str,
    detected: list[tuple[int, int, str]] | None = None,
) -> bool:
    """آیا متن پروژه شواهد *مثبت* از نیاز به این مهارت دارد؟

    تطبیق متنی با اولویت aliasهای بلندتر مثل ``text_has_skill`` است، اما
    عبارت‌های منفی («بدون طراحی رابط کاربری»، «طراحی UI نیاز ندارد») شاهد
    مثبت حساب نمی‌شوند. نبود اطلاعات هم شاهد مثبت نیست؛ فقط ذکر مثبت مهارت
    (یا تگ مهارت در لایه‌ی API) مبنا قرار می‌گیرد.
    """
    normalized = normalize(skill)
    forms = skill_forms(normalized)
    if not forms:
        return False
    requested = set(forms)
    if detected is None:
        detected = detect_skills(text)
    for form in forms:
        for match in _form_pattern(form).finditer(text):
            start, end = match.span()
            shadowed = False
            for alias_start, alias_end, canonical in detected:
                if alias_start != start or alias_end <= end:
                    continue
                other = set(skill_forms(canonical))
                if other and not (other & requested):
                    shadowed = True
                    break
            if shadowed:
                continue
            prefix = text[max(0, start - 40):start]
            if _TEXT_PREFIX_NEG_RE.search(prefix):
                continue
            suffix = text[end:min(len(text), end + 40)].lstrip(" \t،,؛;:.-")
            if _POST_NEG_RE.search(suffix):
                continue
            return True
    return False


def positive_skill_mentions(text: str) -> list[tuple[int, int, str, str]]:
    """همه‌ی ذکرهای *مثبت* مهارت‌ها در متن: (شروع، پایان، مهارت متعارف، عبارت).

    ذکرهایی که در محدوده‌ی نفی قرار دارند («بدون React»، «Python نیاز نیست»)
    شاهد درخواست مهارت نیستند و حذف می‌شوند. تطبیق با مرز واژه و طولانی‌ترین
    alias است؛ بنابراین Java/JavaScript و React/React Native قاطی نمی‌شوند.
    """
    normalized = normalize(text)
    results: list[tuple[int, int, str, str]] = []
    for start, end, canonical in _find_skills(normalized):
        prefix = normalized[max(0, start - 40):start]
        if _TEXT_PREFIX_NEG_RE.search(prefix):
            continue
        suffix = normalized[end:min(len(normalized), end + 40)].lstrip(" \t،,؛;:.-")
        if _POST_NEG_RE.search(suffix):
            continue
        results.append((start, end, canonical, normalized[start:end]))
    return results


def skill_label(skill: str) -> str:
    key = normalize(skill)
    for canonical, data in SKILLS.items():
        if normalize(canonical) == key or key in {normalize(a) for a in data.get("aliases", [])}:
            return str(data.get("label") or canonical)
    return str(skill or "")


# ---------------------------------------------------------------------------
# دسته‌بندی از categories.py
# ---------------------------------------------------------------------------


def _build_category_phrases() -> dict[str, list[tuple[str, float]]]:
    table: dict[str, list[tuple[str, float]]] = {}
    for slug in categories.ORDER:
        items: list[tuple[str, float]] = []
        for entry in categories.RAW.get(slug, []):
            term, _, rest = entry.rpartition(":")
            try:
                weight = float(rest.rstrip("!"))
            except ValueError:
                continue
            if weight < 4.0:
                continue
            norm = normalize(term)
            if norm:
                items.append((norm, weight))
        table[slug] = items
    return table


_CATEGORY_PHRASES = _build_category_phrases()
_CATEGORY_REGEX = {
    slug: [(_boundary_regex(term), weight) for term, weight in items]
    for slug, items in _CATEGORY_PHRASES.items()
}


def _find_categories(
    text: str, occupied: list[tuple[int, int]], excluded_spans: Iterable[tuple[int, int]] = ()
) -> tuple[list[str], list[tuple[int, int]], set[str]]:
    scores: dict[str, float] = {}
    spans: list[tuple[int, int]] = []
    implied: set[str] = set()
    excluded = list(excluded_spans)
    for slug, patterns in _CATEGORY_REGEX.items():
        for pattern, weight in patterns:
            for match in pattern.finditer(text):
                span = match.span()
                # اگر عبارت دسته همان مهارت حذف‌شده است، دسته را هم اضافه نکن.
                if _overlaps(span, excluded):
                    continue
                same_as_skill = span in occupied
                if _overlaps(span, occupied) and not (same_as_skill and weight >= 6.0):
                    continue
                scores[slug] = max(scores.get(slug, 0.0), weight)
                spans.append(span)
                if same_as_skill:
                    implied.add(slug)
    ordered = sorted(
        scores.items(),
        key=lambda item: (-item[1], categories.ORDER.index(item[0]) if item[0] in categories.ORDER else 999),
    )
    selected = [slug for slug, _ in ordered[:3] if slug in categories.SLUGS and slug != "other"]
    return selected, spans, implied


# ---------------------------------------------------------------------------
# استخراج عددی: بودجه، زمان، تعداد پیشنهاد
# ---------------------------------------------------------------------------

_NUM = r"\d+(?:[.,]\d+)?"
_UNIT = r"(?:هزار|میلیون|میلیارد|تومان|تومن|ریال)"
_UNIT_FACTORS = {
    "هزار": 1_000,
    "میلیون": 1_000_000,
    "میلیارد": 1_000_000_000,
    "تومان": 1,
    "تومن": 1,
    "ریال": 0.1,
}

_RANGE_RE = re.compile(
    rf"(?:بین|از)?\s*({_NUM})\s*({_UNIT})?\s*(?:تا|الی|to|-)\s*({_NUM})\s*({_UNIT})?"
)
# بین واژهٔ «حداقل/حداکثر/زیر/بالای» و مبلغ ممکن است «بودجه»، «بودجه‌اش» یا
# «مبلغ» بیاید («حداقل بودجه‌اش ۵ میلیون»)؛ فقط اسم‌های بودجه‌پذیر فاصله می‌گیرند
# تا عبارت دیگری مثل «حداقل دو روز…» به اشتباه به عدد بعدی وصل نشود.
_BUDGET_NOUN = r"(?:بودجه(?:\s*ی)?(?:\s*(?:اش|ای|ام|ات|مان|شان))?|مبلغ|سقف|پول)"
_BUDGET_FILLER = rf"(?:\s+{_BUDGET_NOUN})*"
_MIN_RE = re.compile(
    rf"(?:بیشتر\s+از|بیش\s+از|بالاتر\s+از|بالای|حداقل|از){_BUDGET_FILLER}\s*({_NUM})\s*({_UNIT})"
)
_MIN_SUFFIX_RE = re.compile(rf"({_NUM})\s*({_UNIT})\s*(?:به\s+بالا|یا\s+بیشتر|و\s+بیشتر)")
_MAX_RE = re.compile(
    rf"(?:کمتر\s+از|کمتر|زیر|حداکثر|حد\s+نهایت|تا\s+سقف|تا){_BUDGET_FILLER}\s*({_NUM})\s*({_UNIT})"
)
_MAX_SUFFIX_RE = re.compile(rf"({_NUM})\s*({_UNIT})\s*(?:یا\s+کمتر|به\s+پایین|و\s+کمتر|حداکثر)")
_EXACT_BUDGET_RE = re.compile(rf"(?:دقیقا|دقیقا|همین)\s*({_NUM})\s*({_UNIT})")
_APPROX_BUDGET_RE = re.compile(rf"(?:حدود|حدودی|تقریبا|حوالی|در\s+حدود)\s*({_NUM})\s*({_UNIT})")
_BARE_BUDGET_RE = re.compile(rf"({_NUM})\s*({_UNIT})")
_VAGUE_BUDGET_RE = re.compile(
    r"(?:بودجه\s*(?:ی)?\s*(?:خوب|مناسب|کافی|بالا|پایین|زیاد|کم|مقرون\s+به\s+صرفه|ارزان|گران)"
    r"|(?:ارزان|مقرون\s+به\s+صرفه|قیمت\s+مناسب|بودجه\s+مناسب))"
)
_NO_BUDGET_RE = re.compile(r"(?:بدون\s+محدودیت\s+بودجه|بودجه\s+مهم\s+نیست|هر\s+بودجه(?:\s+ای)?)")


def _money(value: float, unit: str | None, tail: str = "") -> int:
    factor = _UNIT_FACTORS.get(unit or "تومان", 1)
    # «۵ میلیون ریال» باید یک‌دهم «۵ میلیون تومان» باشد؛ واحد پول پس از
    # ضریب ممکن است در گروه regex نیفتد، بنابراین دنباله‌ی متن را هم می‌بینیم.
    if unit in ("هزار", "میلیون", "میلیارد") and re.match(r"\s*ریال", tail):
        factor *= 0.1
    return int(round(value * factor))


def _currency_context(text: str, start: int, end: int) -> bool:
    window = text[max(0, start - 30): min(len(text), end + 30)]
    return bool(re.search(r"بودجه|تومان|تومن|ریال|میلیون|میلیارد|هزار", window))


def _extract_budget(text: str) -> tuple[int | None, int | None, list[tuple[int, int]], str | None]:
    spans: list[tuple[int, int]] = []
    notes: list[str] = []
    minimum: int | None = None
    maximum: int | None = None
    ambiguous: str | None = None

    # ۱) بازه‌ی بودجه
    range_hits: list[tuple[int, int]] = []
    for match in _RANGE_RE.finditer(text):
        unit1, unit2 = match.group(2), match.group(4)
        if not unit1 and not unit2:
            # بدون واحد پول، بازه را حدس نمی‌زنیم.
            if _currency_context(text, match.start(), match.end()):
                ambiguous = (
                    "واحد بودجه مشخص نیست؛ مبلغ را روشن بنویس (مثلاً «بین ۵ تا ۱۰ میلیون تومان»)."
                )
                range_hits.append(match.span())
            continue
        num1, num2 = _to_number(match.group(1)), _to_number(match.group(3))
        if num1 is None or num2 is None:
            continue
        unit1 = unit1 or unit2 or "تومان"
        unit2 = unit2 or unit1
        tail = text[match.end():match.end() + 12]
        low, high = _money(num1, unit1, tail), _money(num2, unit2, tail)
        if low > high:
            ambiguous = "بازه‌ی بودجه معتبر نیست: حداقل از حداکثر بیشتر است. بازه را اصلاح کن."
        elif minimum is not None or maximum is not None:
            ambiguous = "بیش از یک بازه‌ی بودجه ذکر شده است؛ فقط یک بازه مشخص کن."
        else:
            minimum, maximum = low, high
        range_hits.append(match.span())
    spans.extend(range_hits)
    local = _scrub(text, spans)

    # ۲) مبلغ دقیق
    exact_hits: list[tuple[int, int]] = []
    for match in _EXACT_BUDGET_RE.finditer(local):
        value = _to_number(match.group(1))
        if value is None:
            continue
        amount = _money(value, match.group(2), local[match.end():match.end() + 12])
        if (minimum is not None and minimum != amount) or (maximum is not None and maximum != amount):
            ambiguous = "مبلغ دقیق با بازه‌ی بودجه‌ی قبلی هم‌خوان نیست؛ فقط یکی را مشخص کن."
        else:
            minimum = maximum = amount
        exact_hits.append(match.span())
    spans.extend(exact_hits)
    local = _scrub(text, spans)

    # ۳) مبلغ تقریبی => حدس نمی‌زنیم
    approx_hits: list[tuple[int, int]] = []
    for match in _APPROX_BUDGET_RE.finditer(local):
        approx_hits.append(match.span())
        ambiguous = "مبلغ تقریبی («حدود») کافی نیست؛ حداقل، حداکثر یا بازه‌ی دقیق بودجه را بنویس."
    spans.extend(approx_hits)
    local = _scrub(text, spans)

    # ۴) حداقل
    min_hits: list[tuple[int, int]] = []
    for pattern in (_MIN_RE, _MIN_SUFFIX_RE):
        for match in pattern.finditer(local):
            value = _to_number(match.group(1))
            if value is None:
                continue
            amount = _money(value, match.group(2), local[match.end():match.end() + 12])
            if minimum is not None and minimum != amount:
                ambiguous = "چند حداقل بودجه‌ی متفاوت ذکر شده است؛ فقط یکی را مشخص کن."
            else:
                minimum = amount
            min_hits.append(match.span())
    spans.extend(min_hits)
    local = _scrub(text, spans)

    # ۵) حداکثر
    max_hits: list[tuple[int, int]] = []
    for pattern in (_MAX_RE, _MAX_SUFFIX_RE):
        for match in pattern.finditer(local):
            value = _to_number(match.group(1))
            if value is None:
                continue
            amount = _money(value, match.group(2), local[match.end():match.end() + 12])
            if maximum is not None and maximum != amount:
                ambiguous = "چند حداکثر بودجه‌ی متفاوت ذکر شده است؛ فقط یکی را مشخص کن."
            else:
                maximum = amount
            max_hits.append(match.span())
    spans.extend(max_hits)
    local = _scrub(text, spans)

    # ۶) مبلغ بدون مقایسه => مبهم
    bare_hits: list[tuple[int, int]] = []
    for match in _BARE_BUDGET_RE.finditer(local):
        bare_hits.append(match.span())
        bare_amount = _money(
            _to_number(match.group(1)) or 0,
            match.group(2),
            local[match.end():match.end() + 12],
        )
        if minimum is None and maximum is None:
            ambiguous = (
                "مبلغ ذکرشده حداقل است یا حداکثر؟ عبارت را روشن کن؛ مثلاً "
                "«حداقل ۵ میلیون تومان» یا «بین ۵ تا ۱۰ میلیون تومان»."
            )
        elif (minimum is not None and minimum != bare_amount) or (
            maximum is not None and maximum != bare_amount
        ):
            ambiguous = "مبلغ اضافه‌ای غیر از بازه‌ی بودجه ذکر شده است؛ فقط یک بازه مشخص کن."
    spans.extend(bare_hits)

    if minimum is not None and maximum is not None and minimum > maximum:
        ambiguous = "بازه‌ی بودجه معتبر نیست: حداقل از حداکثر بیشتر است. بازه را اصلاح کن."
        minimum = maximum = None

    if minimum is None and maximum is None and not ambiguous:
        if _NO_BUDGET_RE.search(text):
            notes.append("محدودیت بودجه اعمال نشد.")
        elif _VAGUE_BUDGET_RE.search(text):
            ambiguous = "بودجه‌ی «خوب/مناسب» قابل اندازه‌گیری نیست؛ حداقل، حداکثر یا بازه‌ی عددی را بنویس."
        elif re.search(r"(?<![\w])بودجه(?![\w])", text):
            ambiguous = "بودجه ذکر شده اما عدد یا بازه‌ی آن مشخص نیست؛ مبلغ را به تومان بنویس."

    return minimum, maximum, _merge_spans(spans), ambiguous


_TIME_DAY_RE = re.compile(rf"({_NUM})\s*(?:روز|روزه)\s*(?:اخیر|گذشته|قبل|پیش|آخر)")
_TIME_WEEK_RE = re.compile(rf"({_NUM})\s*هفته\s*(?:اخیر|گذشته|قبل|پیش|آخر)?")
_TIME_MONTH_RE = re.compile(rf"({_NUM})\s*ماه\s*(?:اخیر|گذشته|قبل|پیش|آخر)?")
_TIME_HOUR_RE = re.compile(rf"({_NUM})\s*ساعت\s*(?:اخیر|گذشته|قبل|پیش|آخر)?")
_TIME_NAMED = [
    (re.compile(r"(?<![\w])امروز(?![\w])"), 1),
    (re.compile(r"(?<![\w])دیروز(?![\w])"), 2),
    (re.compile(r"(?:این|همین)\s+هفته|هفته\s+(?:اخیر|گذشته|جاری)"), 7),
    (re.compile(r"(?:این|همین)\s+ماه|ماه\s+(?:اخیر|گذشته|جاری)"), 30),
]


def _extract_time(text: str) -> tuple[int | None, list[tuple[int, int]], str | None]:
    values: set[int] = set()
    spans: list[tuple[int, int]] = []
    local = text

    for pattern, factor in ((_TIME_HOUR_RE, 1 / 24), (_TIME_DAY_RE, 1), (_TIME_WEEK_RE, 7), (_TIME_MONTH_RE, 30)):
        hits: list[tuple[int, int]] = []
        for match in pattern.finditer(local):
            number = _to_number(match.group(1))
            if number is None:
                continue
            values.add(max(1, int(round(number * factor))))
            hits.append(match.span())
        spans.extend(hits)
        local = _scrub(local, hits)

    for pattern, days in _TIME_NAMED:
        for match in pattern.finditer(local):
            values.add(days)
            spans.append(match.span())

    if not values:
        return None, _merge_spans(spans), None
    if len(values) > 1:
        return None, _merge_spans(spans), "چند بازه‌ی زمانی متفاوت ذکر شده است؛ فقط یک بازه مشخص کن (مثلاً «۳ روز اخیر»)."
    return next(iter(values)), _merge_spans(spans), None


_PROPOSALS_RANGE_RE = re.compile(rf"({_NUM})\s*(?:تا|الی)\s*({_NUM})\s*پیشنهاد")
_PROPOSALS_MAX_RE = re.compile(rf"(?:حداکثر|کمتر\s+از|کمتر|زیر|تا\s+سقف|تا)\s*({_NUM})\s*پیشنهاد")
_PROPOSALS_MAX_SUFFIX_RE = re.compile(rf"({_NUM})\s*پیشنهاد\s*(?:یا\s+کمتر|به\s+پایین|حداکثر)")
_PROPOSALS_ZERO_RE = re.compile(r"(?:بدون|هیچ|صفر)\s*پیشنهاد")
_PROPOSALS_BARE_RE = re.compile(rf"({_NUM})\s*پیشنهاد")
_LOW_COMPETITION_RE = re.compile(r"(?:کمترین\s+رقابت|کم\s+رقابت|رقابت\s+کم|بدون\s+رقابت)")


def _extract_proposals(text: str) -> tuple[int | None, list[tuple[int, int]], str | None, bool]:
    spans: list[tuple[int, int]] = []
    ambiguous: str | None = None
    low_competition = False
    values: set[int] = set()
    local = text

    for match in _PROPOSALS_RANGE_RE.finditer(local):
        spans.append(match.span())
        ambiguous = "بازه‌ی تعداد پیشنهاد پشتیبانی نمی‌شود؛ فقط «حداکثر N پیشنهاد» را بنویس."
    local = _scrub(local, spans)

    for pattern in (_PROPOSALS_MAX_RE, _PROPOSALS_MAX_SUFFIX_RE):
        hits: list[tuple[int, int]] = []
        for match in pattern.finditer(local):
            number = _to_number(match.group(1))
            if number is not None:
                values.add(int(number))
            hits.append(match.span())
        spans.extend(hits)
        local = _scrub(local, hits)

    for match in _PROPOSALS_ZERO_RE.finditer(local):
        values.add(0)
        spans.append(match.span())
    local = _scrub(local, spans)

    for match in _LOW_COMPETITION_RE.finditer(local):
        low_competition = True
        spans.append(match.span())
    local = _scrub(local, spans)

    for match in _PROPOSALS_BARE_RE.finditer(local):
        spans.append(match.span())
        if not values:
            ambiguous = "تعداد پیشنهاد را با «حداکثر» مشخص کن؛ مثلاً «حداکثر ۵ پیشنهاد»."

    if len(values) > 1:
        return None, _merge_spans(spans), "چند مقدار متفاوت برای تعداد پیشنهاد ذکر شده است؛ فقط یکی را مشخص کن.", low_competition
    if not values:
        return None, _merge_spans(spans), ambiguous, low_competition
    return next(iter(values)), _merge_spans(spans), ambiguous, low_competition


# ---------------------------------------------------------------------------
# منبع، مرتب‌سازی و عبارت‌های ویژه
# ---------------------------------------------------------------------------

_SOURCE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("ponisha", _boundary_regex("پونیشا")),
    ("ponisha", _boundary_regex("ponisha")),
    ("karlancer", _boundary_regex("کارلنسر")),
    ("karlancer", _boundary_regex("کار لنسر")),
    ("karlancer", _boundary_regex("karlancer")),
    ("parscoders", _boundary_regex("پارس کدرز")),
    ("parscoders", _boundary_regex("پارسکدرز")),
    ("parscoders", _boundary_regex("parscoders")),
]
_SOURCE_ALL_RE = re.compile(r"(?:همه\s+منابع|همه\s+سایت\s*ها|همه\s+سایت‌ها|all\s+sources)")


def _extract_source(text: str) -> tuple[str, list[tuple[int, int]], list[str]]:
    found: list[str] = []
    spans: list[tuple[int, int]] = []
    for source, pattern in _SOURCE_PATTERNS:
        for match in pattern.finditer(text):
            if source not in found:
                found.append(source)
            spans.append(match.span())
    all_hit = bool(_SOURCE_ALL_RE.search(text))
    if all_hit:
        for match in _SOURCE_ALL_RE.finditer(text):
            spans.append(match.span())
    notes: list[str] = []
    if len(found) > 1:
        notes.append("چند منبع ذکر شده است؛ جست‌وجو روی همه‌ی منابع انجام می‌شود.")
        return "all", _merge_spans(spans), notes
    if len(found) == 1:
        return found[0], _merge_spans(spans), notes
    return "all", _merge_spans(spans), notes


_SORT_PATTERNS = [
    ("newest", re.compile(r"(?:جدیدترین|تازه\s*ترین|newest)")),
    ("competition", re.compile(r"(?:کمترین\s+رقابت|کم\s+رقابت|رقابت\s+کم|competition)")),
    ("fit", re.compile(r"(?:بیشترین\s+تناسب|بهترین\s+تناسب|بیشترین\s+امتیاز\s+تناسب|fit)")),
    ("relevance", re.compile(r"(?:مرتبط\s*ترین|relevance)")),
    ("priority", re.compile(r"(?:بیشترین\s+اولویت|اولویت|priority)")),
]


def _extract_sort(text: str) -> tuple[str | None, list[tuple[int, int]]]:
    for mode, pattern in _SORT_PATTERNS:
        match = pattern.search(text)
        if match:
            return mode, [match.span()]
    return None, []


_EXACT_SKILLS_RE = re.compile(
    r"(?:فقط\s+(?:همین|این)\s+مهارت\s*ها|فقط\s+مهارت\s*های\s+(?:همین|زیر)|only\s+these\s+skills|exact\s+skills)"
)


def _extract_exact_skills(text: str) -> tuple[bool, list[tuple[int, int]]]:
    spans = [match.span() for match in _EXACT_SKILLS_RE.finditer(text)]
    return bool(spans), spans


# ---------------------------------------------------------------------------
# گروه‌بندی مهارت‌ها (AND/OR/NOT)
# ---------------------------------------------------------------------------

_EXCLUDE_RE = re.compile(
    r"(?<![\w])(?:بدون|به\s+جز|به\s+غیر\s+از|غیر\s+از|غیر|نه|عدم(?:\s+نیاز(?:\s+به)?)?"
    r"|بی\s+نیاز(?:\s+(?:از|به))?|without|except|no\s+need\s+for)(?![\w])",
    re.IGNORECASE,
)
# نفی پیشین موضعی (فقط همان مهارت، نه فهرست بعدی): «نمی‌خوام طراحی UI...».
_PREFIX_NEG_LOCAL_RE = re.compile(
    r"(?<![\w])(?:نمی\s*خوا\w*|نمیخوا\w*|نخوا\w*"
    r"|لازم\s+نیست|لازم\s+نباش\w*|نیاز\s+نیست|نیاز\s+ندار\w*|نیازی\s+نیست|نیازی\s+ندار\w*"
    r"|احتیاج(?:ی)?\s+نیست|احتیاج(?:ی)?\s+ندار\w*|مورد\s+نیاز\s+نیست|مجاز\s+نیست)(?![\w])",
    re.IGNORECASE,
)
# نفی پسین: «طراحی رابط کاربری نداشته باشه / نمی‌خوام / لازم نیست».
_POST_NEG_RE = re.compile(
    r"^\s*(?:را|رو|هم|نیز|دیگه|دیگر|اصلا|هیچ|مطلقا|خیلی)?\s*"
    r"(?:نداشته(?:\s+باش\w*)?|ندار\w*|نمی\s*خوا\w*|نمیخوا\w*"
    r"|نخوا\w*|لازم\s+نیست|لازم\s+نباش\w*|لازم\s+ندار\w*"
    r"|نیاز\s+نیست|نیاز\s+نباش\w*|نیاز\s+ندار\w*|نیازی\s+نیست|نیازی\s+ندار\w*"
    r"|احتیاج(?:ی)?\s+نیست|احتیاج(?:ی)?\s+ندار\w*|مورد\s+نیاز\s+(?:نیست|نباش\w*)"
    r"|نیست|ممنوعه?|نباش\w*)(?![\w])"
)
_OR_RE = re.compile(r"(?<![\w])(?:یا|or)(?![\w])", re.IGNORECASE)
_AND_RE = re.compile(r"(?<![\w])(?:و|هم|همچنین|به\s+همراه|and|also)(?![\w])", re.IGNORECASE)
_CLAUSE_RE = re.compile(r"(?:[;.!?]|(?<![\w])(?:اما|ولی|بلکه)(?![\w]))")
_CONTRAST_RE = re.compile(r"(?<![\w])(?:اما|ولی|بلکه)(?![\w])")


def _connector(prefix: str) -> str:
    if not prefix.strip() or _CLAUSE_RE.search(prefix):
        return "start"
    if _OR_RE.search(prefix):
        return "or"
    if _AND_RE.search(prefix) or "," in prefix:
        return "and"
    return "and"


def _group_skills(
    text: str, mentions: list[tuple[int, int, str]]
) -> tuple[list[str], list[str], list[str], bool, str | None]:
    included: list[tuple[str, str]] = []
    excluded: list[str] = []
    previous_end = 0
    excluded_mode = False
    first_included = True

    for index, (start, end, canonical) in enumerate(mentions):
        prefix = text[previous_end:start]
        next_start = mentions[index + 1][0] if index + 1 < len(mentions) else len(text)
        suffix = text[end:next_start]
        clause_break = _CLAUSE_RE.search(suffix)
        if clause_break:
            suffix = suffix[:clause_break.start()]
        suffix_match = _POST_NEG_RE.search(suffix)
        suffix_negative = bool(suffix_match)
        prefix_local_negative = bool(_PREFIX_NEG_LOCAL_RE.search(prefix))

        if _CLAUSE_RE.search(prefix):
            excluded_mode = False
        if _EXCLUDE_RE.search(prefix):
            excluded_mode = True
        elif excluded_mode and _CONTRAST_RE.search(prefix):
            excluded_mode = False

        # نفی پسین/پیشین موضعی فقط برای همان مهارت است و به مهارت‌های بعدی
        # سرایت نمی‌کند؛ نفی پیشین کلاسیک (مثل «بدون Django و Laravel») ادامه دارد.
        if excluded_mode or prefix_local_negative or suffix_negative:
            excluded.append(canonical)
        else:
            # نخستین مهارت شروع فهرست است؛ «و/یا» فقط بین مهارت‌ها معنا دارد.
            included.append((canonical, "start" if first_included else _connector(prefix)))
            first_included = False
        # عبارت نفی پسین متعلق به همین مهارت است و از prefix مهارت بعدی حذف
        # می‌شود تا به‌اشتباه به‌عنوان نفی پیشین مهارت بعدی خوانده نشود.
        previous_end = end + suffix_match.end() if suffix_match else end

    exact, exact_spans = _extract_exact_skills(text)
    modes = {connector for _, connector in included if connector in {"and", "or"}}
    ambiguous: str | None = None

    if exact and "or" in modes:
        ambiguous = "«فقط همین مهارت‌ها» با «یا» هم‌زمان معنی روشنی ندارد؛ یا همه‌ی مهارت‌ها را بخواه یا یکی را."
    if "and" in modes and "or" in modes:
        ambiguous = "مشخص کن مهارت‌ها باید همه با هم باشند یا یکی کافی است (ترکیب «و» و «یا» مبهم است)."

    ordered_unique: list[str] = []
    for canonical, _ in included:
        if canonical not in ordered_unique:
            ordered_unique.append(canonical)
    excluded_unique: list[str] = []
    for canonical in excluded:
        if canonical not in excluded_unique and canonical not in ordered_unique:
            excluded_unique.append(canonical)

    if exact and not ordered_unique:
        ambiguous = "برای «فقط همین مهارت‌ها» باید حداقل یک مهارت مشخص کنی."

    if exact or "or" not in modes:
        skills_all = ordered_unique
        skills_any: list[str] = []
    else:
        skills_all = []
        skills_any = ordered_unique

    if exact_spans:
        # عبارت «فقط همین مهارت‌ها» در متن جست‌وجوی آزاد نمی‌ماند.
        pass
    return skills_all, skills_any, excluded_unique, bool(exact and exact_spans), ambiguous


# ---------------------------------------------------------------------------
# متن آزاد باقی‌مانده
# ---------------------------------------------------------------------------

_STOPWORDS = {
    "پروژه", "پروJECT", "پروJECT ها", "پروJECTهای", "پروJECT هایی", "پروJECTها", "پروJECT ها", "پروJECT های", "پروJECTProject", "کار", "کارها",
    "فرصت", "فرصت ها", "فرصتهای", "فرصت هایی", "با", "برای", "در", "از", "به",
    "تا", "و", "یا", "که", "این", "آن", "یک", "یه", "می خواهم", "میخوام",
    "دنبال", "پیدا", "کن", "کنم", "کنید", "بگرد", "جستجو", "جست وجو", "نمایش",
    "بده", "ده", "حداقل", "حداکثر", "بیشتر", "کمتر", "بین", "حدود", "تومان",
    "تومن", "میلیون", "میلیارد", "هزار", "ریال", "پیشنهاد", "پیشنهادها",
    "روز", "هفته", "ماه", "اخیر", "جدید", "جدیدترین", "امروز", "دیروز",
    "منبع", "منابع", "دسته", "دسته بندی", "مهارت", "مهارت ها", "فقط", "همین",
    "هم", "همه", "لطفا", "را", "رو", "است", "هست", "باشد", "باشه", "خواهم",
    "خوام", "دادن", "سایت", "های", "ها", "ای", "یک", "بودجه", "بودجه ای",
    "بدون", "به جز", "به غیر از", "غیر از", "غیر", "نه", "without", "except",
    "خوب", "مناسب", "کافی", "زیاد", "کم", "بالا", "پایین", "ارزان", "گران",
    "مقرون", "صرفه", "محدودیت", "قیمت", "سلام", "درود", "hello", "hi",
    "موبایل", "اپلیکیشن", "اپلیکشن", "وب",
    "همچنین", "همراه", "به همراه", "بعلاوه", "علاوه", "also", "plus", "اینکه",
    # افعال کمکی و نشانه‌های نفی که نباید به عبارت جست‌وجوی متنی تبدیل شوند.
    "می", "نمی", "خوام", "خواهم", "خوای", "خواد", "خواهد", "خواهیم", "خواهند",
    "میخوام", "میخواهم", "میخواد", "میخواهد", "نمیخوام", "نمیخواهم", "نمیخواد", "نمیخواهد",
    "می‌خوام", "می خوام", "می‌خواهم", "می خواهم", "می‌خواه", "می خواه", "می‌خواد", "می خواد", "می‌خواهد", "می خواهد",
    "نمی‌خوام", "نمی خوام", "نمی‌خواهم", "نمی خواهم", "نمی‌خواه", "نمی خواه", "نمی‌خواد", "نمی خواد", "نمی‌خواهد", "نمی خواهد",
    "بخوام", "بخواهم", "بخوای", "بخواد", "بخواهد", "بخواهیم", "بخواهند",
    "نخوام", "نخواهم", "نخوای", "نخواد", "نخواهد",
    "نداشته", "ندارد", "ندارم", "نداره", "نداری", "ندارند", "نداریم",
    "نباشه", "نباشد", "نباشند", "نیست", "نیستند",
    "باشن", "باشین", "باشید", "باشیم", "باشند", "بشه", "بشن", "بشود", "بشوند", "اش", "ام", "ات", "مون", "تون", "شون",
    "نیاز", "نیازی", "لازم", "احتیاج", "احتیاجی", "ممنوع", "ممنوعه", "عدم",
    "دارم", "داره", "دارد", "دارند", "داریم", "داشته", "داشتن",
    "انجام", "بدم", "بده", "بدید", "بدیم", "کنه", "کنیم", "کنند", "کند", "کنی", "کردن", "کرد",
    # کلمات محاوره‌ای و آوایی که نباید به فیلتر تبدیل شوند
    "چیزی", "هر", "بض", "لطفاً", "لطفا", "ممنون", "خواهش", "لطف", "ممنونم",
    "درخواست", "خواست", "خواستن", "درخواستی", "خواستم", "خواستی", "خواسته", "خواستیم", "خواستند",
    "حال", "محتمل", "احتمال", "قابل", "مهم", "کوچک", "بزرگ", "جدید", "قدیمی", "آسان", "سخت", "سریع", "کند", "زیاد", "کمی", "زیادی",
    "برام", "برایم", "برات", "برایت", "براتون", "برایتون", "بهم", "به من", "با من", "با تو",
    "پروject", "پروژه‌ای", "پروژه ای", "حوزه", "گردم", "درآمدش", "درآمد", "تو",
    "من", "ما", "شما", "اون", "ایشون", "خودم", "خودت", "خودش",
}
_STOPWORD_RE = re.compile(
    r"(?<![\w])(?:" + "|".join(re.escape(word) for word in sorted(_STOPWORDS, key=len, reverse=True)) + r")(?![\w])"
)


def _scrub(text: str, spans: Iterable[tuple[int, int]]) -> str:
    """بازه‌ها را با فاصله جایگزین می‌کند تا طول متن و اندیس‌ها حفظ شود."""
    chars = list(text)
    for start, end in spans:
        for index in range(max(0, start), min(len(chars), end)):
            chars[index] = " "
    return "".join(chars)


def _merge_spans(spans: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    unique = sorted({(int(start), int(end)) for start, end in spans if end > start})
    merged: list[tuple[int, int]] = []
    for start, end in unique:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _search_remainder(text: str, spans: Iterable[tuple[int, int]]) -> str:
    remainder = _scrub(text, spans)
    remainder = _STOPWORD_RE.sub(" ", remainder)
    remainder = re.sub(r"[,;:.!?()\[\]{}\"'`«»]", " ", remainder)
    remainder = re.sub(r"(?<![\w])\d+(?:[.,]\d+)?(?![\w])", " ", remainder)
    remainder = re.sub(r"\s+", " ", remainder).strip(" -")
    if len(remainder) < 2:
        return ""
    return remainder


# ---------------------------------------------------------------------------
# ساخت خروجی و API params
# ---------------------------------------------------------------------------


def _to_api_params(filters: dict[str, Any], implied_categories: Iterable[str] = ()) -> dict[str, Any]:
    params: dict[str, Any] = {}
    if filters.get("search"):
        params["search"] = filters["search"]
    source = filters.get("source") or "all"
    if source != "all":
        params["source"] = source
    if filters.get("categories"):
        # دسته‌ای که عیناً از عبارت یک مهارت آمده، فیلتر سخت نمی‌شود؛ مهارت
        # (به‌همراه خانواده و شاهد دسته‌بندی) همان نتیجه را می‌دهد و
        # دسته‌بندیِ محاسبه‌شده‌ی ناهم‌خوان، پروژه‌ی مرتبط را حذف نمی‌کند.
        implied = set(implied_categories)
        cats = [slug for slug in filters["categories"] if slug not in implied]
        if cats:
            params["category"] = ",".join(cats)
    if filters.get("skills_all"):
        params["skills_all"] = ",".join(filters["skills_all"])
    if filters.get("skills_any"):
        params["skills_any"] = ",".join(filters["skills_any"])
    if filters.get("skills_excluded"):
        params["skills_excluded"] = ",".join(filters["skills_excluded"])
    if filters.get("exact_skills"):
        params["exact_skills"] = "1"
    if filters.get("budget_min") is not None:
        params["budget_min"] = int(filters["budget_min"])
    if filters.get("budget_max") is not None:
        params["budget_max"] = int(filters["budget_max"])
    if filters.get("max_age_days") is not None:
        params["max_age_days"] = int(filters["max_age_days"])
    if filters.get("max_proposals") is not None:
        params["max_proposals"] = int(filters["max_proposals"])
    if filters.get("sort"):
        params["sort"] = filters["sort"]
    return params


def _confidence(filters: dict[str, Any], needs_clarification: bool) -> float:
    score = 0.25
    if filters.get("skills_all") or filters.get("skills_any") or filters.get("skills_excluded"):
        score += 0.2
    if filters.get("categories"):
        score += 0.15
    if filters.get("budget_min") is not None or filters.get("budget_max") is not None:
        score += 0.2
    if filters.get("max_age_days") is not None:
        score += 0.1
    if filters.get("max_proposals") is not None:
        score += 0.1
    if filters.get("source") and filters["source"] != "all":
        score += 0.05
    if filters.get("search"):
        score += 0.05
    if needs_clarification:
        score = min(score, 0.35)
    return round(min(score, 0.98), 2)


def _parse_local(query: str) -> dict[str, Any]:
    original = str(query or "").strip()
    if not original:
        return {
            "query": original,
            "normalized": "",
            "filters": {
                "search": "",
                "source": "all",
                "categories": [],
                "skills_all": [],
                "skills_any": [],
                "skills_excluded": [],
                "exact_skills": False,
                "budget_min": None,
                "budget_max": None,
                "max_age_days": None,
                "max_proposals": None,
                "sort": None,
            },
            "api_params": {},
            "skill_labels": {},
            "needs_clarification": True,
            "clarification_question": "عبارت جست‌وجو خالی است. مهارت، دسته، بودجه یا بازه‌ی زمانی مورد نظرت را بنویس.",
            "confidence": 0.0,
            "notes": [],
            "provider": get_provider().name,
        }

    normalized = _replace_word_numbers(normalize(original))
    notes: list[str] = []
    questions: list[str] = []

    # مهارت‌ها اول شناسایی و گروه‌بندی می‌شوند تا دسته‌های مربوط به
    # مهارت‌های حذف‌شده (مثل «بدون فلاتر») به‌اشتباه اضافه نشوند.
    skill_mentions = _find_skills(normalized)
    skill_spans = [(start, end) for start, end, _ in skill_mentions]
    skills_all, skills_any, skills_excluded, exact_from_group, group_issue = _group_skills(
        normalized, skill_mentions
    )
    exact_skills, exact_spans = _extract_exact_skills(normalized)
    exact_skills = bool(exact_skills or exact_from_group)

    excluded_spans = [
        (start, end) for start, end, canonical in skill_mentions if canonical in skills_excluded
    ]
    category_slugs, category_spans, implied_categories = _find_categories(
        normalized, skill_spans, excluded_spans
    )
    base_spans = _merge_spans([*skill_spans, *category_spans])

    # فیلترهای عددی روی متنی که مهارت/دسته از آن حذف شده‌اند.
    numeric_text = _scrub(normalized, base_spans)
    budget_min, budget_max, budget_spans, budget_issue = _extract_budget(numeric_text)
    age_days, time_spans, time_issue = _extract_time(numeric_text)
    max_proposals, proposal_spans, proposal_issue, low_competition = _extract_proposals(numeric_text)
    source, source_spans, source_notes = _extract_source(numeric_text)
    sort, sort_spans = _extract_sort(numeric_text)

    if low_competition and not sort:
        sort = "competition"

    notes.extend(source_notes)
    if budget_issue:
        questions.append(budget_issue)
    if time_issue:
        questions.append(time_issue)
    if proposal_issue:
        questions.append(proposal_issue)
    if group_issue:
        questions.append(group_issue)

    all_spans = _merge_spans([
        *base_spans,
        *budget_spans,
        *time_spans,
        *proposal_spans,
        *source_spans,
        *sort_spans,
        *exact_spans,
    ])
    remainder = _search_remainder(normalized, all_spans)

    if not any([skills_all, skills_any, skills_excluded, category_slugs,
                budget_min is not None, budget_max is not None, age_days is not None,
                max_proposals is not None, source != "all", sort, remainder]):
        questions.append(
            "فیلتر مشخصی پیدا نشد. مثلاً بنویس «پروژه ری‌اکت با بودجه بین ۵ تا ۱۰ میلیون تومان، حداکثر ۱۰ پیشنهاد»."
        )

    has_structured = any([
        skills_all, skills_any, skills_excluded, category_slugs,
        budget_min is not None, budget_max is not None, age_days is not None,
        max_proposals is not None, source != "all", sort,
    ])
    if not has_structured and not remainder and not questions:
        questions.append(
            "درخواست مبهم است. مهارت، دسته، بودجه یا بازه‌ی زمانی را روشن‌تر بنویس."
        )

    if skills_all or skills_any:
        if skills_any:
            notes.append("مهارت‌ها به صورت «یکی از این‌ها» (OR) اعمال می‌شوند.")
        else:
            notes.append("مهارت‌ها به صورت «همه با هم» (AND) اعمال می‌شوند.")
    if skills_excluded:
        notes.append("مهارت‌های ذکرشده با «بدون/به جز» از نتایج حذف می‌شوند.")
    if exact_skills:
        notes.append("تطبیق مهارت‌ها دقیق است (نه تطبیق متنی).")
    if budget_min is not None or budget_max is not None:
        notes.append("بودجه به تومان اعمال می‌شود.")
    if max_proposals is not None:
        notes.append("فقط فرصت‌هایی با تعداد پیشنهاد مشخص و در محدوده‌ی خواسته‌شده می‌آیند.")

    filters = {
        "search": remainder,
        "source": source,
        "categories": category_slugs,
        "skills_all": skills_all,
        "skills_any": skills_any,
        "skills_excluded": skills_excluded,
        "exact_skills": exact_skills,
        "budget_min": budget_min,
        "budget_max": budget_max,
        "max_age_days": age_days,
        "max_proposals": max_proposals,
        "sort": sort,
    }

    needs_clarification = bool(questions)
    question = " ".join(dict.fromkeys(question for question in questions if question)) or None
    mentioned_skills = {*skills_all, *skills_any, *skills_excluded}
    labels = {name: skill_label(name) for name in mentioned_skills}

    return {
        "query": original,
        "normalized": normalized,
        "filters": filters,
        "api_params": _to_api_params(filters, implied_categories),
        "skill_labels": labels,
        "needs_clarification": needs_clarification,
        "clarification_question": question,
        "confidence": _confidence(filters, needs_clarification),
        "notes": notes,
        "provider": get_provider().name,
    }
