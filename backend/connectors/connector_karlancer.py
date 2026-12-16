"""Karlancer public-listing connector.

Karlancer renders its listing with Angular and embeds the server state as JSON
(``<script id="ng-state">``). That state carries the real skill tags, budget
range and description. The public pages do **not** expose the number of
proposals (it is visible only to signed-in users), so ``proposal_count`` is
always ``None`` for this source. If the JSON ever disappears the connector falls
back to the visible HTML cards and says so in the run notes.
"""
import json
import re
from urllib.parse import quote, unquote, urljoin, urlparse

from bs4 import BeautifulSoup

from . import _common as common

LISTING_URL = "https://www.karlancer.com/search"
ORIGIN = "https://www.karlancer.com"
PARSER_JSON = "karlancer_ng_state_v3"
PARSER_HTML = "karlancer_html_cards_v3"
DESCRIPTION_LIMIT = 2000


def _projects_state(soup: BeautifulSoup) -> dict | None:
    script = soup.find("script", id="ng-state")
    if not script:
        return None
    try:
        state = json.loads(script.get_text())
    except ValueError:
        return None
    if not isinstance(state, dict):
        return None
    for value in state.values():
        data = value.get("b", {}).get("data") if isinstance(value, dict) and isinstance(value.get("b"), dict) else None
        if isinstance(data, dict) and isinstance(data.get("projects"), dict) and isinstance(data["projects"].get("data"), list):
            return data["projects"]
    return None


def _href_by_slug(soup: BeautifulSoup) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for anchor in soup.find_all("a", href=True):
        match = re.match(r"^/projects/([^/?#]+)$", anchor["href"])
        if match:
            mapping.setdefault(unquote(match.group(1)), anchor["href"])
    return mapping


def _project_type(entry: dict) -> str | None:
    if entry.get("is_fulltime"):
        return "fulltime"
    if entry.get("is_onsite"):
        return "onsite"
    return None


def _item_from_json(entry: dict, hrefs: dict[str, str], listing_url: str) -> dict | None:
    slug = str(entry.get("url") or "").strip()
    title = common.clean_text(entry.get("title"))
    if not slug or not title:
        return None
    href = hrefs.get(slug)
    url = urljoin(ORIGIN, href) if href else f"{ORIGIN}/projects/{quote(slug, safe='-')}"
    tags = common.dedupe_tags([s.get("name") for s in entry.get("skills") or [] if isinstance(s, dict)])
    past_time = common.clean_text(entry.get("past_time"))
    budget = common.budget_fields(entry.get("min_budget"), entry.get("max_budget"))
    code = slug.rsplit("-", 1)[-1]
    source_fields = {
        "id": entry.get("id"), "title": title, "skills": tags,
        "min_budget": entry.get("min_budget"), "max_budget": entry.get("max_budget"),
        "job_duration_days": entry.get("job_duration"), "published_text": past_time,
        "ladder_at": entry.get("ladder_at"), "country": entry.get("country"),
        "category_id": entry.get("category_id"),
        "flags": {k: bool(entry.get(k)) for k in ("is_urgent", "is_fulltime", "is_onsite", "is_highlight", "is_pin")},
        "proposal_count": None,
    }
    return {
        "source": "karlancer",
        "source_project_id": urlparse(url).path,
        "title": title,
        "description": str(entry.get("description") or "").strip()[:DESCRIPTION_LIMIT],
        "url": url,
        "skills": tags,
        "proposal_count": None,
        "age_days": common.parse_relative_age(past_time),
        "published_text": past_time,
        "source_created_at": None,
        "deadline": None,
        "project_type": _project_type(entry),
        **budget,
        "source_fields": source_fields,
        "raw_data": {"listing_url": listing_url, "parser": PARSER_JSON, "listing_entry": entry},
        "match_url_like": f"%/projects/%{code}" if code and re.fullmatch(r"[A-Za-z0-9]{6,}", code) else None,
    }


def _items_from_html(soup: BeautifulSoup, listing_url: str) -> list[dict]:
    """Fallback: visible cards only (title, budget upper bound, relative time)."""
    items, seen = [], set()
    for anchor in soup.find_all("a", href=True):
        if not re.match(r"^/projects/[^/?#]+$", anchor["href"]):
            continue
        heading = anchor.find(["h4", "h3", "h2"])
        title = common.clean_text((heading or anchor).get_text(" ", strip=True))
        if len(title) < 3 or anchor["href"] in seen:
            continue
        seen.add(anchor["href"])
        card = anchor
        for _ in range(6):
            card = card.parent
            if card is None or "بودجه" in card.get_text(" ", strip=True):
                break
        text = common.clean_text(card.get_text(" ", strip=True)) if card is not None else title
        match = re.search(r"بودجه\s*([\d۰-۹٠-٩,،]+)\s*تومان", text)
        budget = common.budget_fields(None, common.to_int(match.group(1)) if match else None)
        url = urljoin(ORIGIN, anchor["href"])
        past = re.search(r"(?:[\d۰-۹]+|\S+)\s+(?:دقیقه|ساعت|روز|هفته|ماه)\s+پیش", text)
        items.append({
            "source": "karlancer", "source_project_id": urlparse(url).path, "title": title,
            "description": "", "url": url, "skills": [], "proposal_count": None,
            "age_days": common.parse_relative_age(past.group(0)) if past else None,
            "published_text": past.group(0) if past else "",
            "source_created_at": None, "deadline": None, "project_type": None, **budget,
            "source_fields": {"title": title}, "raw_data": {"listing_url": listing_url, "parser": PARSER_HTML, "card_text": text[:2500]},
            "match_url_like": None,
        })
    return items


def parse_listing(html: str, listing_url: str = LISTING_URL) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    projects = _projects_state(soup)
    if projects is not None:
        hrefs = _href_by_slug(soup)
        items = [i for i in (_item_from_json(e, hrefs, listing_url) for e in projects["data"] if isinstance(e, dict)) if i]
        last_page = projects.get("last_page")
        return {"items": items, "total_pages": last_page if isinstance(last_page, int) else None, "notes": []}
    items = _items_from_html(soup, listing_url)
    notes = []
    if items:
        notes.append("ساختار ng-state کارلنسر پیدا نشد؛ از کارت‌های HTML استفاده شد (مهارت‌ها و توضیحات کامل در دسترس نیست).")
    return {"items": items, "total_pages": None, "notes": notes}


async def fetch_projects(limit: int = 250, max_days: int = 21, max_pages: int = 5,
                         client=None, delay: float = 1.3) -> tuple[list[dict], str]:
    return await common.crawl(
        page_url=lambda page: LISTING_URL if page == 1 else f"{LISTING_URL}?page={page}",
        parse_page=parse_listing,
        limit=limit, max_days=max_days, max_pages=max_pages, delay=delay, client=client,
        empty_message="هیچ فرصت قابل استخراجی پیدا نشد؛ ساختار صفحه ممکن است تغییر کرده باشد.",
    )
