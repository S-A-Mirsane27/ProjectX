"""Ponisha public-listing connector.

The listing page embeds the search result as structured JSON (``__NEXT_DATA__``),
which carries the real skill tags, bid count and budget range. That JSON is the
primary source; if the structure ever changes the connector falls back to the
visible HTML cards and reports the fallback in the run notes.
"""
import hashlib
import json
import re
from urllib.parse import quote, urljoin

from bs4 import BeautifulSoup

from . import _common as common

PONISHA_URL = "https://ponisha.ir/search/projects"
PONISHA_ORIGIN = "https://ponisha.ir"
HEADERS = common.HEADERS
PARSER_JSON = "ponisha_next_data_v3"
PARSER_HTML = "ponisha_html_cards_v3"
DESCRIPTION_LIMIT = 2000

DIGIT_MAP = common.DIGITS


def parse_int_value(value: str) -> int | None:
    """Convert Persian/Arabic digits and numeric separators safely."""
    return common.to_int(value)


def to_en_digits(text: str) -> str:
    return common.to_en_digits(text)


def parse_age_days(text: str) -> int | None:
    """تبدیل زمان نسبی فارسی در کارت پروژه به تعداد روز."""
    return common.parse_relative_age(text)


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


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


def _project_hrefs(soup: BeautifulSoup) -> dict[str, str]:
    """project id -> the exact href the site renders (keeps URLs stable across runs)."""
    mapping: dict[str, str] = {}
    for anchor in soup.find_all("a", href=True):
        match = re.match(r"^/project/(\d+)(?:/|$)", anchor["href"])
        if match and match.group(1) not in mapping:
            mapping[match.group(1)] = anchor["href"]
    return mapping


def _search_payload(soup: BeautifulSoup) -> dict | None:
    script = soup.find("script", id="__NEXT_DATA__")
    if not script:
        return None
    try:
        data = json.loads(script.get_text())
        queries = data["props"]["pageProps"]["dehydratedState"]["queries"]
    except (ValueError, KeyError, TypeError):
        return None
    for query in queries:
        key = query.get("queryKey") or []
        payload = (query.get("state") or {}).get("data")
        if len(key) >= 2 and key[0] == "search" and key[1] == "projects" and isinstance(payload, dict):
            if isinstance(payload.get("data"), list):
                return payload
    return None


def _item_from_json(entry: dict, hrefs: dict[str, str], listing_url: str) -> dict | None:
    pid = str(entry.get("id") or "").strip()
    title = common.clean_text(entry.get("title"))
    if not pid or not title:
        return None
    href = hrefs.get(pid)
    if href:
        url = urljoin(PONISHA_ORIGIN, href)
    else:
        slug = str(entry.get("slug") or "").strip()
        url = f"{PONISHA_ORIGIN}/project/{pid}" + (f"/{quote(slug, safe='')}" if slug else "")

    tags = common.dedupe_tags(
        [s.get("title") for s in entry.get("skills") or [] if isinstance(s, dict)]
    )
    bids = entry.get("project_bids_count")
    proposals = bids if isinstance(bids, int) and not isinstance(bids, bool) and bids >= 0 else None
    created_iso = common.iso_from_epoch_ms(entry.get("approved_at"))
    deadline_iso = common.iso_from_epoch_ms(entry.get("bidding_closed_at"))
    age = common.age_days_from_iso(created_iso)
    budget = common.budget_fields(entry.get("amount_min"), entry.get("amount_max"))
    description = str(entry.get("description") or "").strip()

    source_fields = {
        "id": pid, "title": title, "skills": tags, "proposal_count": proposals,
        "amount_min": entry.get("amount_min"), "amount_max": entry.get("amount_max"),
        "approved_at": entry.get("approved_at"), "bidding_closed_at": entry.get("bidding_closed_at"),
        "priority": entry.get("priority"),
        "promotions": [p.get("title") for p in entry.get("promotions") or [] if isinstance(p, dict)],
    }
    return {
        "source": "ponisha",
        "source_project_id": url,
        "title": title,
        "description": description[:DESCRIPTION_LIMIT],
        "url": url,
        "skills": tags,
        "proposal_count": proposals,
        "age_days": age,
        "published_text": created_iso or "",
        "source_created_at": created_iso,
        "deadline": deadline_iso,
        "project_type": None,
        **budget,
        "source_fields": source_fields,
        "raw_data": {
            "listing_url": listing_url, "parser": PARSER_JSON,
            "listing_entry": {k: v for k, v in entry.items() if k != "bidders"},
        },
        "match_url_like": f"{PONISHA_ORIGIN}/project/{pid}/%",
    }


def _items_from_html(soup: BeautifulSoup, listing_url: str) -> list[dict]:
    """Fallback: read the rendered cards (title, description, skills, bid count)."""
    items = []
    for card in soup.find_all("article"):
        anchor = card.select_one('a[href^="/project/"]')
        if not anchor:
            continue
        match = re.match(r"^/project/(\d+)", anchor["href"])
        title = common.clean_text(anchor.get_text(" ", strip=True))
        if not match or len(title) < 3:
            continue
        url = urljoin(PONISHA_ORIGIN, anchor["href"])
        description = ""
        for span in card.find_all("span"):
            classes = " ".join(span.get("class", []))
            if "subtitle1" in classes and not span.find_parent("a"):
                description = common.clean_text(span.get_text(" ", strip=True))
                break
        tags: list[str] = []
        label = card.find("span", string=re.compile(r"^\s*مهارت\s*ها\s*:?\s*$"))
        if label:
            for sibling in label.find_next_siblings("span"):
                tags.append(sibling.get_text(" ", strip=True))
        proposals = None
        title_span = card.find("span", class_="title", string=re.compile(r"^\s*پیشنهادها\s*$"))
        if title_span:
            value = title_span.find_next_sibling("span", class_="value")
            if value and value.get_text(strip=True):
                proposals = common.to_int(value.get_text(strip=True))
        tags = common.dedupe_tags(tags)
        items.append({
            "source": "ponisha", "source_project_id": url, "title": title,
            "description": description[:DESCRIPTION_LIMIT], "url": url, "skills": tags,
            "proposal_count": proposals, "age_days": None, "published_text": "",
            "source_created_at": None, "deadline": None, "project_type": None,
            **common.budget_fields(None, None),
            "source_fields": {"id": match.group(1), "title": title, "skills": tags, "proposal_count": proposals},
            "raw_data": {"listing_url": listing_url, "parser": PARSER_HTML, "card_text": common.clean_text(card.get_text(" ", strip=True))[:2500]},
            "match_url_like": f"{PONISHA_ORIGIN}/project/{match.group(1)}/%",
        })
    return items


def parse_listing(html: str, listing_url: str = PONISHA_URL) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    payload = _search_payload(soup)
    notes: list[str] = []
    if payload is not None:
        hrefs = _project_hrefs(soup)
        items = [i for i in (_item_from_json(e, hrefs, listing_url) for e in payload["data"] if isinstance(e, dict)) if i]
        pagination = (payload.get("meta") or {}).get("pagination") or {}
        total_pages = pagination.get("total_pages") if isinstance(pagination.get("total_pages"), int) else None
        return {"items": items, "total_pages": total_pages, "notes": notes}
    items = _items_from_html(soup, listing_url)
    if items:
        notes.append("ساختار JSON پونیشا پیدا نشد؛ از کارت‌های HTML استفاده شد (بودجه و زمان انتشار در دسترس نیست).")
    return {"items": items, "total_pages": None, "notes": notes}


async def fetch_projects(limit: int = 250, max_days: int = 21, max_pages: int = 15,
                         client=None, delay: float = 1.2) -> tuple[list[dict], str]:
    """خواندن صفحات عمومی پونیشا؛ خطای یک صفحه کل اجرا را متوقف نمی‌کند."""
    return await common.crawl(
        page_url=lambda page: PONISHA_URL if page == 1 else f"{PONISHA_URL}?page={page}",
        parse_page=parse_listing,
        limit=limit, max_days=max_days, max_pages=max_pages, delay=delay, client=client,
        empty_message="پروژه‌ای در بازه‌ی زمانی خواسته‌شده پیدا نشد یا ساختار صفحه تغییر کرده است.",
    )
