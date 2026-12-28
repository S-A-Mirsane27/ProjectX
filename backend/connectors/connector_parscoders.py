"""ParsCoders public-listing connector (dedicated HTML parser).

Every project card (``div.project-list-item``) exposes, without logging in:
title, a short description snippet, the official skill tags, the age
(«بیست و دو دقیقه پیش»), the received proposal count («با ۹ پیشنهاد رسیده») and
the maximum budget. Cards that are not real, readable projects are skipped:

- «پروژه مخفی»: hidden project (details are only visible after login),
- «پاداش برای مجری»: a bonus notice for a user, not a project.

Titles are kept exactly as the site publishes them. Many ParsCoders titles are
short tool names plus the site's own code (``NVivo - 121710``); no better title
exists in the public page data, so none is invented. The code is recorded in
``source_fields`` and the description snippet/skill tags carry the real content.
"""
import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from . import _common as common

LISTING_URL = "https://parscoders.com/project"
ORIGIN = "https://parscoders.com"
PARSER = "parscoders_cards_v3"
DESCRIPTION_LIMIT = 2000
LOGIN_PLACEHOLDER = "برای مشاهده اطلاعات پروژه لطفا وارد شوید"

_CODE_SUFFIX_RE = re.compile(r"[\s\-–—:()]*(\d{5,7})\)?\s*$")
_CODE_PREFIX_RE = re.compile(r"^\s*(\d{5,7})\s*[:\-–—]*\s*")
_DESC_HEADER_RE = re.compile(r"^\s*🔢?\s*کد\s*پروژه\s*:?\s*\d+\s*📌?\s*عنوان\s*پروژه\s*:?\s*")
_ATTACHMENT_RE = re.compile(r"\s*📎\s*فایل[‌ ]?های\s*پروژه\s*در\s*ادامه\s*پیام\s*ارسال\s*شده\s*است\.?\s*")
_PROPOSALS_RE = re.compile(r"با\s*(\d+)\s*پیشنهاد\s*رسیده")
_BUDGET_RE = re.compile(r"(?:حداکثر\s*)?بودجه\s*:?\s*([\d,٬۰-۹٠-٩]+)\s*(تومان|ریال)")


def split_title_code(title: str) -> tuple[str, str | None]:
    """(base title without ParsCoders' own project code, code or None)."""
    text = common.clean_text(title)
    match = _CODE_SUFFIX_RE.search(text)
    if match and len(text[:match.start()].strip()) >= 2:
        return text[:match.start()].strip(), match.group(1)
    match = _CODE_PREFIX_RE.match(text)
    if match and len(text[match.end():].strip()) >= 2:
        return text[match.end():].strip(), match.group(1)
    return text, None


def clean_description(raw: str, title: str) -> str:
    """Strip login placeholders and the «🔢 کد پروژه … 📌 عنوان پروژه» boilerplate."""
    text = common.clean_text(raw)
    if not text or LOGIN_PLACEHOLDER in text:
        return ""
    stripped = _DESC_HEADER_RE.sub("", text, count=1)
    if stripped != text:
        base, _ = split_title_code(title)
        for candidate in (base, common.clean_text(title)):
            if candidate and stripped.startswith(candidate):
                stripped = stripped[len(candidate):]
                break
    stripped = _ATTACHMENT_RE.sub(" ", stripped)
    return common.clean_text(stripped)[:DESCRIPTION_LIMIT]


def _budget(card_text: str) -> dict:
    match = _BUDGET_RE.search(card_text)
    if not match:
        return common.budget_fields(None, None)
    amount = common.to_int(match.group(1))
    if amount and match.group(2) == "ریال":
        amount //= 10
    return common.budget_fields(None, amount)


def _parse_card(card, listing_url: str) -> dict | None:
    link = card.select_one("a.project--link[href]")
    if link is None:
        return None
    match = re.match(r"^/project/(\d+)", link["href"])
    title = common.clean_text(link.get_text(" ", strip=True))
    if not match or len(title) < 2:
        return None
    pid = match.group(1)
    url = urljoin(ORIGIN, link["href"])

    meta_node = card.select_one("div.text-secondary.font-small-3")
    meta_text = common.clean_text(meta_node.get_text(" ", strip=True)) if meta_node else ""
    proposals_match = _PROPOSALS_RE.search(common.to_en_digits(meta_text))
    proposals = int(proposals_match.group(1)) if proposals_match else None

    text_node = card.select_one("div.project-text")
    raw_text = text_node.get_text(" ", strip=True) if text_node else ""
    description = clean_description(raw_text, title)

    tags = [a.get_text(" ", strip=True) for a in card.select("div.skills--slide.is--desk a.skill--item")]
    if not tags:
        tags = [a.get_text(" ", strip=True) for a in card.select("a.skill--item")]
    tags = common.dedupe_tags(tags)

    budget_node = None
    for node in card.select("div.font-small-3"):
        if "بودجه" in node.get_text():
            budget_node = node
            break
    budget = _budget(common.clean_text(budget_node.get_text(" ", strip=True)) if budget_node else "")
    base_title, code = split_title_code(title)
    age = common.parse_relative_age(meta_text)

    return {
        "source": "parscoders",
        "source_project_id": f"/project/{pid}",
        "title": title,
        "description": description,
        "url": url,
        "skills": tags,
        "proposal_count": proposals,
        "age_days": age,
        "published_text": meta_text.split(" با ")[0] if " با " in meta_text else meta_text,
        "source_created_at": None,
        "deadline": None,
        "project_type": None,
        **budget,
        "source_fields": {
            "id": pid, "title": title, "title_base": base_title, "site_project_code": code,
            "skills": tags, "proposal_count": proposals, "meta_text": meta_text,
            "description_is_listing_snippet": True,
        },
        "raw_data": {
            "listing_url": listing_url, "parser": PARSER,
            "card_text": common.clean_text(card.get_text(" ", strip=True))[:2500],
        },
        "match_url_like": f"{ORIGIN}/project/{pid}/%",
    }


def parse_listing(html: str, listing_url: str = LISTING_URL) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    cards = soup.select("div.project-list-item")
    items, skipped = [], 0
    for card in cards:
        item = _parse_card(card, listing_url)
        if item is None:
            skipped += 1
        else:
            items.append(item)
    notes = []
    if not cards:
        notes.append("هیچ کارت پروژه‌ای (div.project-list-item) پیدا نشد؛ ساختار صفحه‌ی پارس‌کدرز تغییر کرده است.")
    elif not items:
        notes.append("کارت‌های پروژه پیدا شد ولی هیچ‌کدام قابل تجزیه نبود؛ ساختار کارت تغییر کرده است.")
    return {"items": items, "total_pages": None, "notes": notes, "stats": {"skipped_non_projects": skipped}}


async def fetch_projects(limit: int = 250, max_days: int = 21, max_pages: int = 1,
                         client=None, delay: float = 1.3):
    # robots.txt of parscoders.com disallows every URL containing a query
    # string (``Disallow: *?*``), so only the canonical first listing page is
    # fetched. A caller cannot raise this limit to a disallowed URL.
    return await common.crawl(
        page_url=lambda page: LISTING_URL,
        parse_page=parse_listing,
        limit=limit, max_days=max_days, max_pages=1, delay=delay, client=client,
        empty_message="پروژه‌ای در بازه‌ی زمانی خواسته‌شده پیدا نشد یا ساختار صفحه تغییر کرده است.",
    )
