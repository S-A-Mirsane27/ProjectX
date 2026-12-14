import asyncio
import hashlib
import re
import httpx
from bs4 import BeautifulSoup

PONISHA_URL = "https://ponisha.ir/search/projects"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8",
}

DIGIT_MAP = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def parse_int_value(value: str) -> int | None:
    """Convert Persian/Arabic digits and numeric separators safely."""
    if value is None:
        return None
    translated = value.translate(DIGIT_MAP)
    digits = re.sub(r"[^0-9]", "", translated)
    return int(digits) if digits else None


def to_en_digits(text: str) -> str:
    return text.translate(DIGIT_MAP)


def parse_age_days(text: str) -> int | None:
    """تبدیل زمان نسبی فارسی در کارت پروژه به تعداد روز (برای فیلتر ۳ هفته اخیر)"""
    clean = to_en_digits(text)

    if any(k in clean for k in ["لحظاتی پیش", "ثانیه پیش", "دقیقه پیش", "ساعت پیش", "امروز"]):
        return 0
    if "دیروز" in clean:
        return 1

    m = re.search(r"(\d+)\s*روز\s*پیش", clean)
    if m:
        return int(m.group(1))

    m = re.search(r"(\d+)\s*هفته\s*پیش", clean)
    if m:
        return int(m.group(1)) * 7
    if "هفته پیش" in clean:
        return 7

    m = re.search(r"(\d+)\s*ماه\s*پیش", clean)
    if m:
        return int(m.group(1)) * 30
    if "ماه پیش" in clean:
        return 30

    if "سال پیش" in clean:
        return 365

    return None


def make_hash(source: str, title: str, url: str) -> str:
    raw = f"{source}|{title.strip().lower()}|{url.strip()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def get_demo_projects() -> list[dict]:
    """داده‌های نمونه واقعی‌نما برای تست سریع امتیازدهی و دمو"""
    samples = [
        {
            "source": "ponisha",
            "title": "طراحی داشبورد مدیریتی با React و اتصال به FastAPI",
            "description": "نیاز به یک برنامه‌نویس مسلط به React و Python برای ساخت پنل مدیریت و نمودارهای فروش داریم.",
            "url": "https://ponisha.ir/project/demo-101",
            "skills": ["React", "Python", "FastAPI", "JavaScript"],
            "budget": "15,000,000 تومان",
            "proposal_count": 3,
        },
        {
            "source": "ponisha",
            "title": "ساخت سایت فروشگاهی با وردپرس و ووکامرس",
            "description": "راه‌اندازی فروشگاه اینترنتی پوشاک همراه با درگاه پرداخت و سئو پایه.",
            "url": "https://ponisha.ir/project/demo-102",
            "skills": ["WordPress", "HTML", "CSS"],
            "budget": "8,000,000 تومان",
            "proposal_count": 14,
        },
        {
            "source": "ponisha",
            "title": "اسکرپینگ و جمع‌آوری قیمت محصولات سایت‌ها با پایتون",
            "description": "نوشتن اسکریپت پایتون برای استخراج خودکار قیمت و ذخیره در دیتابیس SQLite.",
            "url": "https://ponisha.ir/project/demo-103",
            "skills": ["Python", "BeautifulSoup", "SQLite"],
            "budget": "6,500,000 تومان",
            "proposal_count": 2,
        },
        {
            "source": "ponisha",
            "title": "طراحی لوگو و هویت بصری برای کافه",
            "description": "طراحی لوگو مینیمال و منوی چاپی با ایلاستریتور.",
            "url": "https://ponisha.ir/project/demo-104",
            "skills": ["Illustrator", "Photoshop", "گرافیک"],
            "budget": "نامشخص",
            "proposal_count": 22,
        },
    ]
    for item in samples:
        item["content_hash"] = make_hash(item["source"], item["title"], item["url"])
    return samples


async def fetch_projects(
    max_pages: int = 15,
    max_days: int = 21,
    limit: int = 250,
) -> tuple[list[dict], str]:
    """
    خواندن صفحات عمومی پونیشا تا سقف max_pages صفحه
    و فیلتر کردن پروژه‌های ثبت‌شده در max_days روز اخیر (پیش‌فرض: ۲۱ روز = ۳ هفته).
    """
    projects = []
    seen_urls = set()

    try:
        async with httpx.AsyncClient(headers=HEADERS, timeout=20.0, follow_redirects=True) as client:
            for page in range(1, max_pages + 1):
                url = PONISHA_URL if page == 1 else f"{PONISHA_URL}?page={page}"
                resp = await client.get(url)
                if resp.status_code != 200:
                    if page == 1:
                        return [], f"پونیشا وضعیت HTTP {resp.status_code} برگرداند."
                    break

                soup = BeautifulSoup(resp.text, "html.parser")
                page_added = 0
                page_too_old = 0

                for a_tag in soup.find_all("a", href=True):
                    href = a_tag["href"]
                    if "/project/" not in href:
                        continue

                    full_url = href if href.startswith("http") else f"https://ponisha.ir{href}"
                    if full_url in seen_urls:
                        continue

                    title = a_tag.get_text(" ", strip=True)
                    if len(title) < 8:
                        continue

                    seen_urls.add(full_url)
                    card = None
                    for parent in a_tag.parents:
                        if getattr(parent, "name", None) not in ("article", "div", "li", "section"):
                            continue
                        candidate_text = parent.get_text(" ", strip=True)
                        # Select a compact card container; avoid extracting an entire page/section.
                        if len(candidate_text) > len(title) + 25 and len(candidate_text) <= 1800 and title in candidate_text:
                            card = parent
                            break
                    card_text = card.get_text(" ", strip=True) if card else title

                    # بررسی سن پروژه (حذف موارد قدیمی‌تر از ۲۱ روز)
                    age_days = parse_age_days(card_text)
                    if age_days is not None and age_days > max_days:
                        page_too_old += 1
                        continue

                    budget_match = re.search(r"([\d,،۰-۹]+\s*(?:تومان|ریال))", card_text)
                    budget = budget_match.group(1) if budget_match else "نامشخص"

                    skill_tags = []
                    if card:
                        for tag in card.find_all(["a", "span"]):
                            t = tag.get_text(strip=True)
                            if 2 <= len(t) <= 22 and t != title and "تومان" not in t and "پیشنهاد" not in t:
                                if tag.get("href", "").startswith("/search/projects/skill") or "skill" in " ".join(tag.get("class", [])):
                                    skill_tags.append(t)

                    proposal_match = re.search(r"([\d,،۰-۹٠-٩]+)\s*پیشنهاد", card_text)
                    proposal_count = parse_int_value(proposal_match.group(1)) if proposal_match else None
                    published_match = re.search(
                        r"(لحظاتی پیش|\d+\s*(?:ثانیه|دقیقه|ساعت|روز|هفته|ماه)\s*پیش|امروز|دیروز)",
                        card_text
                    )
                    published_text = published_match.group(0) if published_match else ""
                    normalized_skills = list(dict.fromkeys(skill_tags))[:6]
                    projects.append({
                        "source": "ponisha",
                        "title": title,
                        "description": card_text[:280],
                        "url": full_url,
                        "skills": normalized_skills,
                        "budget": budget,
                        "proposal_count": proposal_count,
                        "source_project_id": full_url.split("?")[0].rstrip("/"),
                        "age_days": age_days,
                        "published_text": published_text,
                        "source_fields": {
                            "title": title,
                            "budget_text": budget,
                            "proposal_count": proposal_count,
                            "published_text": published_text,
                            "skills": normalized_skills,
                            "age_days": age_days,
                        },
                        "raw_data": {"listing_card_text": card_text[:2500], "listing_url": url, "parser": "ponisha_listing_v2"},
                        "content_hash": make_hash("ponisha", title, full_url),
                    })
                    page_added += 1

                    if len(projects) >= limit:
                        return projects, ""

                # اگر کل صفحه قدیمی‌تر از ۲۱ روز بود یا پروژه‌ای نداشت، اسکن را متوقف کن
                if page_added == 0:
                    break

                # مکث محترمانه بین صفحات برای جلوگیری از مسدود شدن
                if page < max_pages:
                    await asyncio.sleep(1.2)

        if not projects:
            return [], "پروژه‌ای در بازه ۳ هفته اخیر یافت نشد."

        return projects, ""
    except Exception as e:
        return [], f"خطای شبکه هنگام اتصال به پونیشا: {str(e)}"