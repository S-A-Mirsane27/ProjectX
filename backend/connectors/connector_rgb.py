"""RGB (rgb.ir) public project listing connector.

Public pages used: ``/projects/`` and ``/projects/page/{n}/`` plus detail pages
``/projects/{slug}/``. robots.txt disallows query strings on ``/projects/`` so
pagination uses path segments only (never ``?page=``).

Listing cards expose explicit Toman budget attributes (``data-budget-min/max``;
0/0 with «بودجه توافقی» means negotiable, never zero), visible skill chips
(plus a hidden remainder counter preserved as a feature), proposal count and
relative age. Detail pages add the full description. RGB's «۳ روز مهلت» is a
relative submission window, not an absolute deadline, so it is preserved as a
feature and no fabricated deadline is produced.
"""

from __future__ import annotations

import re
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

import categories
from . import _common as common
from . import enrich, features, parsing

SOURCE = "rgb"
ORIGIN = "https://rgb.ir"
LISTING_URL = "https://rgb.ir/projects/"
PARSER = "rgb_project_cards_v1"
DETAIL_PARSER = "rgb_project_detail_v1"
DETAIL_REQUIRED_FIELDS = ("description",)
DETAIL_LIMIT = 80
MAX_PAGES = 7


def _absolute(href: str) -> str:
    return urljoin(ORIGIN, str(href or "").strip())


def _skill_chips(card) -> list[str]:
    container = card.select_one(".rgbf-project-card-skills")
    if not container:
        return []
    tags = []
    for chip in container.select("span.rgbf-chip, span.rgbf-chip-sm"):
        classes = " ".join(chip.get("class") or [])
        if "rgbf-chip-more" in classes:
            continue
        text = common.clean_text(chip.get_text(" ", strip=True))
        if text and not re.fullmatch(r"[+＋]\s*[\d۰-۹٠-٩]+", text):
            tags.append(text)
    return common.dedupe_tags(tags)


def _price_from_text(text: str, raw_min=None, raw_max=None) -> dict:
    price_raw = common.clean_text(text)
    hint, _ = parsing.price_hint_from_text(price_raw)
    if hint == "negotiable":
        return {
            "budget_min": None, "budget_max": None, "currency": "IRT",
            "price_raw": price_raw, "price_type_hint": "negotiable",
        }
    minimum = parsing.to_int_or_none(raw_min)
    maximum = parsing.to_int_or_none(raw_max)
    if (minimum is None or minimum <= 0) and (maximum is None or maximum <= 0):
        amounts = parsing.parse_amounts_toman(price_raw, default_unit="IRT")
        if amounts:
            minimum = amounts[0]
            maximum = amounts[-1] if len(amounts) > 1 else amounts[0]
        else:
            minimum = maximum = None
    if minimum is not None and minimum <= 0:
        minimum = None
    if maximum is not None and maximum <= 0:
        maximum = None
    return {
        "budget_min": minimum, "budget_max": maximum, "currency": "IRT",
        "price_raw": price_raw, "price_type_hint": hint,
    }


def parse_listing(html: str, listing_url: str = LISTING_URL) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    cards = soup.select("article.rgbf-project-card, article[data-project-id]")
    items: list[dict] = []
    skipped = 0
    for card in cards:
        link = card.select_one("h3 a[href], a.rgbf-pro-link[href]")
        pid = str(card.get("data-project-id") or "").strip()
        if not pid and link:
            match = re.search(r"/projects/([^/]+)/?$", link.get("href", ""))
            pid = match.group(1) if match else ""
        title = common.clean_text((link or card.select_one("h3")).get_text(" ", strip=True)) if (link or card.select_one("h3")) else ""
        if not pid or not title or not link:
            skipped += 1
            continue
        url = _absolute(link["href"])
        excerpt_node = card.select_one("p.rgbf-project-card-excerpt, p")
        excerpt = common.clean_text(excerpt_node.get_text(" ", strip=True)) if excerpt_node else ""
        category_node = card.select_one(".rgbf-project-cat-chip")
        source_category = common.clean_text(category_node.get_text(" ", strip=True)) if category_node else ""
        data_cat = str(card.get("data-cat") or "").strip()
        budget_node = card.select_one(".rgbf-budget")
        budget_text = common.clean_text(budget_node.get_text(" ", strip=True)) if budget_node else ""
        price = _price_from_text(budget_text, card.get("data-budget-min"), card.get("data-budget-max"))
        nums_text = common.clean_text(card.select_one(".rgbf-project-card-nums").get_text(" | ", strip=True)) if card.select_one(".rgbf-project-card-nums") else ""
        proposals_match = re.search(r"([\d۰-۹٠-٩,٬]+)\s*پیشنهاد", nums_text)
        proposals = parsing.to_int_or_none(proposals_match.group(1)) if proposals_match else None
        window_match = re.search(r"([\d۰-۹٠-٩]+)\s*(روزه?|روز)\b", nums_text)
        window_text = window_match.group(0) if window_match else ""
        age = common.parse_relative_age(nums_text)
        tags = _skill_chips(card)
        feature_list = []
        if window_text:
            feature_list.append(features.make_feature(
                "submission_window_text", window_text, source="rgb.ir",
                extraction_method="listing_card_meta", ftype="string"))
        more_node = card.select_one(".rgbf-chip-more")
        if more_node:
            feature_list.append(features.make_feature(
                "hidden_skills_count_text", common.clean_text(more_node.get_text(" ", strip=True)),
                source="rgb.ir", extraction_method="listing_card_meta", ftype="string"))

        items.append({
            "source": SOURCE,
            "source_project_id": pid,
            "title": title,
            "description": excerpt,
            "url": url,
            "source_skills": tags,
            "skills": tags,
            "source_category": source_category,
            "category": data_cat if data_cat in categories.SLUGS else None,
            "proposal_count": proposals,
            "age_days": age,
            "published_text": nums_text,
            "posted_at": None,
            "source_updated_at": None,
            "deadline": None,
            "currency": price["currency"],
            "budget_min": price["budget_min"],
            "budget_max": price["budget_max"],
            "price_raw": price["price_raw"],
            "price_type_hint": price["price_type_hint"],
            "features": feature_list,
            "source_fields": {
                "data_project_id": pid,
                "data_cat": data_cat,
                "data_cat_sub": card.get("data-cat-sub"),
                "data_budget_min": card.get("data-budget-min"),
                "data_budget_max": card.get("data-budget-max"),
                "listing_meta_text": nums_text,
                "listing_skills_text": common.clean_text(
                    card.select_one(".rgbf-project-card-skills").get_text(" ", strip=True))
                if card.select_one(".rgbf-project-card-skills") else "",
            },
            "raw_data": {
                "listing_url": listing_url,
                "parser": PARSER,
                "card_text": common.clean_text(card.get_text(" | ", strip=True))[:3000],
                "card_html": str(card)[:8000],
            },
        })

    total_pages = None
    for anchor in soup.find_all("a", href=True):
        match = re.search(r"/projects/page/(\d+)/?", anchor["href"])
        if match:
            page_no = int(match.group(1))
            total_pages = max(total_pages or 0, page_no)
    notes = []
    if not cards:
        notes.append("کارت پروژه‌ای در صفحه RGB پیدا نشد.")
    elif skipped:
        notes.append(f"{skipped} کارت ناقص رد شد.")
    return {"items": items, "total_pages": total_pages, "notes": notes,
            "stats": {"cards_seen": len(cards), "skipped_incomplete": skipped}}


def parse_detail(html: str, item: dict, detail_url: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    out: dict = {}
    title_node = soup.select_one(".rgbf-single-title, h1")
    if title_node:
        out["title"] = common.clean_text(title_node.get_text(" ", strip=True))
    desc_node = soup.select_one(".rgbf-single-desc")
    if desc_node:
        out["description"] = common.clean_text(desc_node.get_text(" ", strip=True))
    meta_node = soup.select_one(".rgbf-single-meta-row")
    if meta_node:
        meta_text = common.clean_text(meta_node.get_text(" | ", strip=True))
        out["source_fields"] = {"detail_meta_text": meta_text}
        budget_node = meta_node.select_one(".rgbf-budget")
        if budget_node:
            price = _price_from_text(budget_node.get_text(" ", strip=True))
            out.update(price)
        proposals_match = re.search(r"([\d۰-۹٠-٩,٬]+)\s*پیشنهاد", meta_text)
        if proposals_match:
            out["proposal_count"] = parsing.to_int_or_none(proposals_match.group(1))
        age = common.parse_relative_age(meta_text)
        if age is not None:
            out["age_days"] = age
        window_match = re.search(r"([\d۰-۹٠-٩]+)\s*روزه?\s*مهلت", meta_text)
        out["features"] = []
        if window_match:
            out["features"].append(features.make_feature(
                "submission_window_text", window_match.group(0), source="rgb.ir",
                extraction_method="detail_meta_row", ftype="string"))
    badge = soup.select_one(".rgbf-status, .badge, .rgbf-chip")
    if badge:
        out["source_fields"] = {**(out.get("source_fields") or {}),
                                "status_text": common.clean_text(badge.get_text(" ", strip=True))}
    out["source_fields"] = {**(out.get("source_fields") or {}),
                            "detail_url": detail_url, "detail_parser": DETAIL_PARSER}
    return out


async def fetch_projects(limit: int = 250, max_days: int = 21, max_pages: int = MAX_PAGES,
                         client=None, delay: float = 1.2, detail_limit: int = DETAIL_LIMIT):
    async with common.fetch_session(client, delay=delay) as client:
        items, error = await common.crawl(
            page_url=lambda page: LISTING_URL if page == 1 else f"{ORIGIN}/projects/page/{page}/",
            parse_page=parse_listing,
            limit=limit, max_days=max_days, max_pages=min(max_pages, MAX_PAGES),
            delay=delay, client=client,
            empty_message="پروژه‌ی عمومی جدیدی در RGB یافت نشد.",
        )
        if items:
            notes, stats = await enrich.enrich_items(
                items, client=client,
                detail_url=lambda item: item["url"],
                parse_detail=parse_detail,
                max_items=min(detail_limit, limit),
                concurrency=3, delay=min(0.4, delay / 2) if delay else 0,
                detail_required_fields=DETAIL_REQUIRED_FIELDS,
            )
            got = getattr(items, "stats", None)
            if got is not None:
                got.update(stats)
            if notes:
                error = "; ".join(x for x in (error, *notes) if x)
        return items, error
