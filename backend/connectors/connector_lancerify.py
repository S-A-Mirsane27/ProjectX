"""Lancerify (lancerify.com) public project listing connector.

Public pages: ``/search-projects?pageNumber={n}`` and ``/project/{slug}-{id}``.
robots.txt explicitly allows both. Listing cards carry budget (Toman or
«توافقی»), delivery duration, proposal count, age, short excerpt and skill
tags. Detail pages add the full description, Jalali proposal deadline,
experience level, contract type, category and status.
"""

from __future__ import annotations

import re
from urllib.parse import unquote, urljoin, urlparse

from bs4 import BeautifulSoup

from . import _common as common
from . import enrich, features, parsing

SOURCE = "lancerify"
ORIGIN = "https://lancerify.com"
LISTING_URL = "https://lancerify.com/search-projects"
PARSER = "lancerify_project_cards_v1"
DETAIL_PARSER = "lancerify_project_detail_v1"
DETAIL_REQUIRED_FIELDS = ("deadline", "experience_level", "employment_type")
DETAIL_LIMIT = 80
MAX_PAGES = 10

_PROJECT_HREF_RE = re.compile(r"^/project/([^/]+?)-(\d+)/?$")
_PROPOSAL_LABEL_RE = re.compile(r"([\d۰-۹٠-٩,٬]+)\s*نفر")


def _absolute(href: str) -> str:
    return urljoin(ORIGIN, str(href or "").strip())


def _block_value(card, label_text: str) -> str:
    """Text of the value block next to a muted label such as «بودجه»."""
    for label in card.select(".text-muted"):
        if common.clean_text(label.get_text(" ", strip=True)) == label_text:
            parent = label.parent
            if parent is None:
                continue
            text = common.clean_text(parent.get_text(" | ", strip=True))
            if text.startswith(label_text):
                text = text[len(label_text):].strip(" |")
            return text.strip(" |")
    return ""


def _parse_budget_text(value: str) -> dict:
    text = common.clean_text(str(value or "").replace("|", " "))
    hint, _ = parsing.price_hint_from_text(text)
    if hint == "negotiable":
        return {"budget_min": None, "budget_max": None, "currency": "IRT",
                "price_raw": text, "price_type_hint": "negotiable"}
    amounts = parsing.parse_amounts_toman(text, default_unit="IRT")
    if len(amounts) >= 2:
        low, high = amounts[0], amounts[1]
    elif amounts:
        low = high = amounts[0]
    else:
        low = high = None
    return {"budget_min": low, "budget_max": high, "currency": "IRT",
            "price_raw": text, "price_type_hint": hint}


def _clean_skill_name(text: str) -> str:
    return common.clean_text(re.sub(r"\s*\([^()]{1,60}\)\s*$", "", str(text or "")))


def parse_listing(html: str, listing_url: str = LISTING_URL) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    cards = soup.select("div.card.h-100")
    items: list[dict] = []
    skipped = 0
    for card in cards:
        link = None
        match = None
        for anchor in card.select("a[href]"):
            candidate = _PROJECT_HREF_RE.match(anchor.get("href") or "")
            if candidate:
                link, match = anchor, candidate
                break
        if not link or not match:
            skipped += 1
            continue
        title = common.clean_text(link.get_text(" ", strip=True))
        if not title:
            skipped += 1
            continue
        slug, pid = match.group(1), match.group(2)
        url = _absolute(link["href"])
        card_text = common.clean_text(card.get_text(" | ", strip=True))
        excerpt_node = card.select_one("p.text-gray-600")
        excerpt = common.clean_text(excerpt_node.get_text(" ", strip=True)) if excerpt_node else ""
        tags = common.dedupe_tags([
            common.clean_text(a.get_text(" ", strip=True))
            for a in card.select("a[href^='/projects/']")
        ])
        age = common.parse_relative_age(card.select_one(".text-muted.fs-8").get_text(" ", strip=True)) \
            if card.select_one(".text-muted.fs-8") else common.parse_relative_age(card_text)
        urgent = any("فوری" in common.clean_text(b.get_text(" ", strip=True)) for b in card.select(".badge"))
        budget_text = _block_value(card, "بودجه")
        price = _parse_budget_text(budget_text)
        duration_text = _block_value(card, "مهلت تحویل")
        duration_days = parsing.parse_duration_days(duration_text)
        proposals_text = _block_value(card, "پیشنهادها")
        proposals_match = _PROPOSAL_LABEL_RE.search(common.to_en_digits(proposals_text))
        proposals = int(proposals_match.group(1)) if proposals_match else None
        feature_list = []
        if urgent:
            feature_list.append(features.make_feature(
                "is_urgent", True, source="lancerify.com",
                extraction_method="listing_urgent_badge", ftype="boolean"))
        relative_text = common.clean_text(
            card.select_one(".text-muted.fs-8").get_text(" ", strip=True)
        ) if card.select_one(".text-muted.fs-8") else ""
        if relative_text:
            feature_list.append(features.make_feature(
                "posted_relative_text", relative_text, source="lancerify.com",
                extraction_method="listing_card_meta", ftype="string"))

        items.append({
            "source": SOURCE,
            "source_project_id": pid,
            "title": title,
            "description": excerpt,
            "url": url,
            "source_skills": tags,
            "skills": tags,
            "source_category": "",
            "proposal_count": proposals,
            "age_days": age,
            "published_text": relative_text,
            "posted_at": None,
            "source_updated_at": None,
            "deadline": None,
            "duration": duration_text or None,
            "duration_days": duration_days,
            "currency": price["currency"],
            "budget_min": price["budget_min"],
            "budget_max": price["budget_max"],
            "price_raw": price["price_raw"],
            "price_type_hint": price["price_type_hint"],
            "features": feature_list,
            "source_fields": {
                "slug": unquote(slug),
                "listing_budget_text": budget_text,
                "listing_duration_text": duration_text,
                "listing_proposals_text": proposals_text,
            },
            "raw_data": {
                "listing_url": listing_url,
                "parser": PARSER,
                "card_text": card_text[:3000],
                "card_html": str(card)[:8000],
            },
        })

    total_pages = None
    for anchor in soup.find_all("a", href=True):
        match = re.search(r"[?&]pageNumber=(\d+)", anchor["href"])
        if match:
            total_pages = max(total_pages or 0, int(match.group(1)))
    notes = []
    if not cards:
        notes.append("کارت پروژه‌ای در صفحه Lancerify پیدا نشد.")
    elif skipped:
        notes.append(f"{skipped} کارت ناقص رد شد.")
    return {"items": items, "total_pages": total_pages, "notes": notes,
            "stats": {"cards_seen": len(cards), "skipped_incomplete": skipped}}


def _label_pair(soup, label_text: str) -> str:
    for node in soup.find_all(string=lambda s: s and common.clean_text(s) == label_text):
        parent = node.parent
        if parent is None:
            continue
        block = parent.parent if parent.name in ("div", "span", "small") else parent
        text = common.clean_text(block.get_text(" | ", strip=True)) if block else ""
        if text.startswith(label_text):
            text = text[len(label_text):].strip(" |")
        return text
    return ""


def parse_detail(html: str, item: dict, detail_url: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    out: dict = {"features": [], "source_fields": {"detail_url": detail_url, "detail_parser": DETAIL_PARSER}}
    fields = out["source_fields"]
    h1 = soup.select_one("h1")
    if h1:
        out["title"] = common.clean_text(h1.get_text(" ", strip=True))

    head = h1.parent if h1 else soup
    badges = [common.clean_text(b.get_text(" ", strip=True)) for b in head.select(".badge")] if head else []
    status_text = next((b for b in badges if "پیشنهاد" in b or "بسته" in b or "پذیرش" in b), "")
    status = parsing.status_from_text(status_text) if status_text else "unknown"
    if status != "unknown":
        out["status"] = status
    fields["badges_text"] = " | ".join(badges)
    category_badge = head.select_one(".badge-light-primary") if head else None
    if category_badge:
        out["source_category"] = common.clean_text(category_badge.get_text(" ", strip=True))

    header_text = common.clean_text(head.get_text(" | ", strip=True)) if head else ""
    posted_match = re.search(r"ثبت[\s\u200c]*شده\s*([^|]+)", header_text)
    posted_relative = common.clean_text(posted_match.group(1)) if posted_match else ""
    if posted_relative:
        age = common.parse_relative_age(posted_relative)
        if age is not None:
            out["age_days"] = age
        out["features"].append(features.make_feature(
            "posted_relative_text", posted_relative, source="lancerify.com",
            extraction_method="detail_header", ftype="string"))
    views_match = re.search(r"([\d۰-۹٠-٩,٬]+)\s*بازدید", header_text)
    if views_match:
        out["features"].append(features.make_feature(
            "views_count", parsing.to_int_or_none(views_match.group(1)), source="lancerify.com",
            extraction_method="detail_header", ftype="integer"))
    if any("فوری" in b for b in badges):
        out["features"].append(features.make_feature(
            "is_urgent", True, source="lancerify.com",
            extraction_method="detail_badge", ftype="boolean"))

    # Budget block: label «بودجه تعیین‌شده» followed by value and currency.
    for label in soup.find_all(string=lambda s: s and "بودجه" in common.clean_text(s) and len(common.clean_text(s)) < 40):
        label_text = common.clean_text(label)
        if not label_text.startswith("بودجه"):
            continue
        block = label.parent.parent if label.parent else None
        if block is None:
            continue
        value_node = block.select_one(".fs-2hx, .fw-bolder")
        if value_node:
            value_text = common.clean_text(block.get_text(" | ", strip=True))
            if value_text.startswith(label_text):
                value_text = value_text[len(label_text):].strip(" |")
            price = _parse_budget_text(value_text)
            out.update(price)
            fields["budget_block_text"] = value_text
            break

    deadline_text = _label_pair(soup, "مهلت ارسال پیشنهاد")
    if deadline_text:
        fields["deadline_text"] = deadline_text
        deadline = parsing.parse_jalali_date(deadline_text) or parsing.normalize_iso_date(deadline_text)
        if deadline:
            out["deadline"] = deadline
        else:
            out["_issues"] = {"deadline": {"status": "uninterpretable", "detail": deadline_text[:120]}}

    duration_text = _label_pair(soup, "مدت تحویل")
    if duration_text:
        out["duration"] = duration_text
        days = parsing.parse_duration_days(duration_text)
        if days is not None:
            out["duration_days"] = days
    level_text = _label_pair(soup, "سطح مورد نیاز")
    if level_text:
        out["experience_level"] = level_text
        fields["experience_level_text"] = level_text
    contract_text = _label_pair(soup, "نوع قرارداد")
    if contract_text:
        fields["contract_type_text"] = contract_text
        norm = common.clean_text(contract_text).casefold()
        if "ثابت" in norm or "fixed" in norm:
            out["employment_type"] = "fixed"
        elif "ساعت" in norm or "hour" in norm:
            out["employment_type"] = "hourly"
        out["features"].append(features.make_feature(
            "contract_type_text", contract_text, source="lancerify.com",
            extraction_method="detail_sidebar", ftype="string"))
    proposals_text = _label_pair(soup, "تعداد پیشنهاد")
    if proposals_text:
        match = re.search(r"([\d۰-۹٠-٩,٬]+)", common.to_en_digits(proposals_text))
        if match:
            out["proposal_count"] = parsing.to_int_or_none(match.group(1))
        fields["proposals_text"] = proposals_text

    # Description card
    for label in soup.find_all(string=lambda s: s and common.clean_text(s) == "توضیحات پروژه"):
        card = label.find_parent(class_="card")
        body = card.select_one(".card-body") if card else None
        if body:
            out["description"] = common.clean_text(body.get_text(" ", strip=True))
            break

    # Skills card
    for label in soup.find_all(string=lambda s: s and "الزامات و مهارت" in common.clean_text(s)):
        card = label.find_parent(class_="card")
        if not card:
            continue
        raw_skills = []
        for col in card.select(".col-md-6"):
            label_node = col.select_one(".fw-bold")
            if label_node and "ضروری" in label_node.get_text(" ", strip=True):
                raw_skills.extend(common.clean_text(s.get_text(" ", strip=True)) for s in col.select("span.fs-7"))
        raw_skills = [s for s in raw_skills if s]
        fields["skills_raw"] = raw_skills
        cleaned = common.dedupe_tags([_clean_skill_name(s) for s in raw_skills])
        if cleaned:
            out["skills"] = cleaned
        break
    return out


async def fetch_projects(limit: int = 250, max_days: int = 21, max_pages: int = MAX_PAGES,
                         client=None, delay: float = 1.2, detail_limit: int = DETAIL_LIMIT):
    async with common.fetch_session(client, delay=delay) as client:
        items, error = await common.crawl(
            page_url=lambda page: LISTING_URL if page == 1 else f"{LISTING_URL}?pageNumber={page}",
            parse_page=parse_listing,
            limit=limit, max_days=max_days, max_pages=min(max_pages, MAX_PAGES),
            delay=delay, client=client,
            empty_message="پروژه‌ی عمومی جدیدی در Lancerify یافت نشد.",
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
