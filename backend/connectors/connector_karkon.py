"""Karkon (karkon.me) public project listing connector.

robots.txt has ``Disallow: /*?*``, so only the canonical ``/projects`` listing
(and canonical detail URLs ``/projects/{slug}``) are requested; no paginated
query URLs are ever fetched.

Listing cards provide title, excerpt, skill tags, explicit Toman budget range,
duration and proposal count. Detail pages provide the full description, the
relative age («ثبت‌شده ۵ ماه پیش»), proposal count, experience level and
collaboration type. The site does not publish an absolute posting date, so
``age_days``/``published_text`` are stored and ``posted_at`` stays absent.
"""

from __future__ import annotations

import re
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from . import _common as common
from . import enrich, features, parsing

SOURCE = "karkon"
ORIGIN = "https://karkon.me"
LISTING_URL = "https://karkon.me/projects"
PARSER = "karkon_project_cards_v1"
DETAIL_PARSER = "karkon_project_detail_v1"
DETAIL_REQUIRED_FIELDS = ("description", "posted_at", "experience_level")
MAX_PAGES = 1  # robots.txt disallows query strings; canonical page only
DETAIL_LIMIT = 30


def _absolute(href: str) -> str:
    return urljoin(ORIGIN, str(href or "").strip())


def _budget_from_text(text: str) -> dict:
    text = common.clean_text(text)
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


def parse_listing(html: str, listing_url: str = LISTING_URL) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    cards = soup.select("article.project-card, article.card.project-card")
    items: list[dict] = []
    skipped = 0
    for card in cards:
        link = card.select_one("h3 a[href], a[href*='/projects/']")
        if not link:
            skipped += 1
            continue
        url = _absolute(link["href"])
        path = urlparse(url).path.rstrip("/")
        slug = path.rsplit("/", 1)[-1] if path else ""
        title = common.clean_text(link.get_text(" ", strip=True))
        if not slug or len(title) < 3:
            skipped += 1
            continue
        topline_badges = [common.clean_text(b.get_text(" ", strip=True)) for b in card.select(".card-topline .badge")]
        verified_label = card.select_one(".verified-label")
        payment_verified = bool(verified_label and "پرداخت" in common.clean_text(verified_label.get_text(" ", strip=True)))
        excerpt_node = card.select_one("p")
        excerpt = common.clean_text(excerpt_node.get_text(" ", strip=True)) if excerpt_node else ""
        tags = common.dedupe_tags([
            common.clean_text(s.get_text(" ", strip=True)) for s in card.select(".tag-list span")
        ])
        stats = card.select(".project-stats span")
        budget_text = common.clean_text(stats[0].get_text(" ", strip=True)) if len(stats) > 0 else ""
        duration_text = common.clean_text(stats[1].get_text(" ", strip=True)) if len(stats) > 1 else ""
        price = _budget_from_text(budget_text)
        duration_days = parsing.parse_duration_days(duration_text) if duration_text else None
        footer = card.select_one(".card-footer")
        footer_text = common.clean_text(footer.get_text(" | ", strip=True)) if footer else ""
        proposals_match = re.search(r"([\d۰-۹٠-٩,٬]+)\s*پیشنهاد", footer_text)
        proposals = parsing.to_int_or_none(proposals_match.group(1)) if proposals_match else None
        feature_list = []
        if topline_badges:
            feature_list.append(features.make_feature(
                "project_type_label", " | ".join(topline_badges), source="karkon.me",
                extraction_method="listing_topline_badge", ftype="string"))
        if verified_label:
            feature_list.append(features.make_feature(
                "payment_verified_label", payment_verified, source="karkon.me",
                extraction_method="listing_verified_badge", ftype="boolean"))

        items.append({
            "source": SOURCE,
            "source_project_id": slug,
            "title": title,
            "description": excerpt,
            "url": url,
            "source_skills": tags,
            "skills": tags,
            "source_category": "",
            "proposal_count": proposals,
            "age_days": None,
            "published_text": "",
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
                "slug": slug,
                "topline_badges": topline_badges,
                "listing_footer_text": footer_text,
                "listing_budget_text": budget_text,
                "listing_duration_text": duration_text,
            },
            "raw_data": {
                "listing_url": listing_url,
                "parser": PARSER,
                "card_text": common.clean_text(card.get_text(" | ", strip=True))[:3000],
                "card_html": str(card)[:8000],
            },
        })
    notes = []
    if not cards:
        notes.append("کارت پروژه‌ای در صفحه کارکن پیدا نشد.")
    elif skipped:
        notes.append(f"{skipped} کارت ناقص رد شد.")
    return {"items": items, "total_pages": 1, "notes": notes,
            "stats": {"cards_seen": len(cards), "skipped_incomplete": skipped}}


def parse_detail(html: str, item: dict, detail_url: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    out: dict = {"features": [], "source_fields": {"detail_url": detail_url, "detail_parser": DETAIL_PARSER}}
    fields = out["source_fields"]
    h1 = soup.select_one("h1")
    if h1:
        out["title"] = common.clean_text(h1.get_text(" ", strip=True))

    subtitle = soup.select_one(".detail-subtitle")
    if subtitle:
        subtitle_text = common.clean_text(subtitle.get_text(" ", strip=True))
        fields["detail_subtitle"] = subtitle_text
        age = common.parse_relative_age(subtitle_text)
        if age is not None:
            out["age_days"] = age
        posted_match = re.search(r"ثبت[\s\u200c]*شده\s*([^•|]+)", subtitle_text)
        if posted_match:
            relative = common.clean_text(posted_match.group(1))
            out["published_text"] = relative
            out["features"].append(features.make_feature(
                "posted_relative_text", relative, source="karkon.me",
                extraction_method="detail_subtitle", ftype="string"))
        proposals_match = re.search(r"([\d۰-۹٠-٩,٬]+)\s*پیشنهاد", subtitle_text)
        if proposals_match:
            out["proposal_count"] = parsing.to_int_or_none(proposals_match.group(1))

    badges = [common.clean_text(b.get_text(" ", strip=True)) for b in soup.select(".detail-badges .badge")]
    if badges:
        fields["detail_badges"] = badges
        out["features"].append(features.make_feature(
            "project_type_label", " | ".join(badges), source="karkon.me",
            extraction_method="detail_badges", ftype="string"))
        if any("پرداخت" in b for b in badges):
            out["features"].append(features.make_feature(
                "payment_verified_label", True, source="karkon.me",
                extraction_method="detail_badges", ftype="boolean"))

    for span in soup.select(".detail-meta-boxes span"):
        strong = span.find("strong")
        if not strong:
            continue
        label = common.clean_text(span.get_text(" ", strip=True))
        value = common.clean_text(strong.get_text(" ", strip=True))
        if not label.startswith(value):
            label = common.clean_text(label.replace(value, "", 1))
        if "بودجه" in label:
            out.update(_budget_from_text(value))
            fields["detail_budget_text"] = value
        elif "زمان" in label or "مدت" in label or "تحویل" in label:
            out["duration"] = value
            days = parsing.parse_duration_days(value)
            if days is not None:
                out["duration_days"] = days
        elif "سطح" in label:
            out["experience_level"] = value
        elif "همکاری" in label:
            fields["collaboration_type_text"] = value
            out["features"].append(features.make_feature(
                "collaboration_type_text", value, source="karkon.me",
                extraction_method="detail_meta_boxes", ftype="string"))

    # Description: content-card containing <h2>شرح پروژه</h2> + .rich-content
    for card in soup.select(".content-card"):
        heading = card.find("h2")
        if heading and "شرح پروژه" in common.clean_text(heading.get_text(" ", strip=True)):
            body = card.select_one(".rich-content") or card
            text = common.clean_text(body.get_text(" ", strip=True))
            if text:
                out["description"] = text
            break

    for heading in soup.find_all(["h2", "h3"]):
        title_text = common.clean_text(heading.get_text(" ", strip=True))
        if "مهارت‌های موردنیاز" in title_text or "مهارت های موردنیاز" in title_text or "مهارت‌ها" == title_text:
            siblings = []
            sib = heading.find_next_sibling()
            while sib is not None and sib.name not in ("h2", "h3"):
                for span in sib.select(".tag-list span") or sib.select("span") or [sib]:
                    text = common.clean_text(span.get_text(" ", strip=True))
                    if text and len(text) < 80:
                        siblings.append(text)
                sib = sib.find_next_sibling()
            tags = common.dedupe_tags(siblings)
            if tags:
                out["skills"] = tags
            break

    for heading in soup.find_all(["h2", "h3"]):
        title_text = common.clean_text(heading.get_text(" ", strip=True))
        if "نقش‌های موردنیاز" in title_text:
            container = heading.find_parent()
            text = common.clean_text(container.get_text(" ", strip=True)) if container else ""
            text = text.replace(title_text, "", 1).strip()
            if text:
                out["features"].append(features.make_feature(
                    "team_roles_text", text[:500], source="karkon.me",
                    extraction_method="detail_roles_section", ftype="string"))
            break
    return out


async def fetch_projects(limit: int = 250, max_days: int = 21, max_pages: int = MAX_PAGES,
                         client=None, delay: float = 1.2, detail_limit: int = DETAIL_LIMIT):
    async with common.fetch_session(client, delay=delay) as client:
        items, error = await common.crawl(
            page_url=lambda page: LISTING_URL,
            parse_page=parse_listing,
            limit=limit, max_days=max_days, max_pages=1,
            delay=delay, client=client,
            empty_message="پروژه‌ی عمومی جدیدی در کارکن یافت نشد.",
        )
        if items:
            notes, stats = await enrich.enrich_items(
                items, client=client,
                detail_url=lambda item: item["url"],
                parse_detail=parse_detail,
                max_items=min(detail_limit, limit),
                concurrency=2, delay=min(0.5, delay / 2) if delay else 0,
                detail_required_fields=DETAIL_REQUIRED_FIELDS,
            )
            got = getattr(items, "stats", None)
            if max_days and max_days > 0:
                kept = []
                dropped = 0
                for item in items:
                    age = item.get("age_days")
                    if age is not None and age > max_days:
                        dropped += 1
                    else:
                        kept.append(item)
                if dropped:
                    items = common.ItemList(kept, stats=dict(got or {}))
                    items.stats["dropped_older_than_max_days"] = dropped
                    notes.append(f"{dropped} پروژه قدیمی‌تر از بازه {max_days} روز کنار گذاشته شد.")
            if got is not None:
                (items.stats if hasattr(items, "stats") else got).update(stats)
            if notes:
                error = "; ".join(x for x in (error, *notes) if x)
            if not items and not error:
                error = "پروژه‌ی عمومی جدیدی در بازه زمانی مشخص‌شده در کارکن یافت نشد."
        return items, error
