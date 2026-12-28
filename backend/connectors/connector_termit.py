"""Termit (termit.ir) public project listing connector.

Public pages: ``/projects?page={n}`` and ``/projects/TRMT-PRJCT-{id}``.
Listing cards expose status, category, experience level, employer, explicit
Toman budget, Jalali deadline, proposal count, published Jalali date and skill
tags. Detail pages add the full description and a JobPosting JSON-LD block.

The JSON-LD ``baseSalary.value.unitText`` is ``HOUR`` even though the visible
page labels the amount as a project budget and the values match the visible
Toman range. It is therefore *not* trusted for price_unit: the raw value is
preserved as an unvalidated site feature and the project budget range is used.
"""

from __future__ import annotations

import json
import re
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from . import _common as common
from . import enrich, features, parsing

SOURCE = "termit"
ORIGIN = "https://termit.ir"
LISTING_URL = "https://termit.ir/projects"
PARSER = "termit_project_cards_v1"
DETAIL_PARSER = "termit_project_detail_v1"
DETAIL_REQUIRED_FIELDS = ("description",)
DETAIL_LIMIT = 80
MAX_PAGES = 20


def _absolute(href: str) -> str:
    return urljoin(ORIGIN, str(href or "").strip())


def _parse_budget_text(text: str) -> dict:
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


def _budget_from_node(node) -> dict:
    if not node:
        return {"budget_min": None, "budget_max": None, "currency": "IRT",
                "price_raw": "", "price_type_hint": None}
    value_node = node.select_one("b")
    unit_node = node.select_one("span")
    value_text = common.clean_text(value_node.get_text(" ", strip=True)) if value_node else common.clean_text(node.get_text(" ", strip=True))
    unit_text = common.clean_text(unit_node.get_text(" ", strip=True)) if unit_node else ""
    full = common.clean_text(f"{value_text} {unit_text}") if unit_text and unit_text not in value_text else value_text
    return _parse_budget_text(full)


def _facts(card) -> dict[str, str]:
    facts: dict[str, str] = {}
    for span in card.select(".editorial-facts span"):
        small = span.find("small")
        bold = span.find("b")
        if small and bold:
            facts[common.clean_text(small.get_text(" ", strip=True))] = common.clean_text(bold.get_text(" ", strip=True))
    return facts


def parse_listing(html: str, listing_url: str = LISTING_URL) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    cards = soup.select(".editorial-project-card")
    items: list[dict] = []
    skipped = 0
    for card in cards:
        link = card.select_one("a[href*='/projects/']")
        if not link:
            skipped += 1
            continue
        href = link.get("href") or ""
        match = re.search(r"/projects/(TRMT-PRJCT-\d+)", href)
        if not match:
            skipped += 1
            continue
        code = match.group(1)
        heading = link.find(["h2", "h3"])
        title = common.clean_text((heading or link).get_text(" ", strip=True))
        if not title:
            skipped += 1
            continue
        url = _absolute(href)
        status_node = card.select_one(".opportunity-status")
        status_text = common.clean_text(status_node.get_text(" ", strip=True)) if status_node else ""
        status = parsing.status_from_text(status_text)
        category = ""
        experience_level = None
        employer = ""
        meta_small = card.select_one(".editorial-project-body header + small, .editorial-project-body > small")
        if meta_small:
            parts = [common.clean_text(x) for x in meta_small.stripped_strings if common.clean_text(x)]
            if parts:
                category = parts[0]
                if len(parts) > 1 and parts[1].startswith("سطح"):
                    experience_level = parts[1].replace("سطح", "").strip()
                if len(parts) > 1:
                    employer = parts[-1] if (len(parts) > 2 or (len(parts) == 2 and not experience_level)) else ""
        desc_node = card.select_one(".project-markdown")
        description = common.clean_text(desc_node.get_text(" ", strip=True)) if desc_node else ""
        tags = common.dedupe_tags([
            common.clean_text(s.get_text(" ", strip=True))
            for s in card.select(".editorial-skills span")
        ])
        price = _budget_from_node(card.select_one(".editorial-budget"))
        facts = _facts(card)
        deadline_text = facts.get("مهلت", "")
        deadline = parsing.parse_jalali_date(deadline_text) if deadline_text else None
        proposals_text = facts.get("پیشنهادها", "")
        proposals = parsing.to_int_or_none(proposals_text) if proposals_text else None
        date_node = card.select_one(".editorial-date")
        date_text = common.clean_text(date_node.get_text(" ", strip=True)) if date_node else ""
        posted_at = parsing.parse_jalali_date(date_text) if date_text else None
        feature_list = []
        if status_text:
            feature_list.append(features.make_feature(
                "source_status_text", status_text, source="termit.ir",
                extraction_method="listing_status_label", ftype="string"))
        if employer:
            feature_list.append(features.make_feature(
                "employer_name", employer, source="termit.ir",
                extraction_method="listing_card_meta", ftype="string"))
        if date_text and not posted_at:
            feature_list.append(features.raw_feature(
                "posted_date_text", date_text, source="termit.ir",
                extraction_method="listing_card_meta", validity="uninterpretable"))

        items.append({
            "source": SOURCE,
            "source_project_id": code,
            "title": title,
            "description": description,
            "url": url,
            "source_skills": tags,
            "skills": tags,
            "source_category": category,
            "status": status,
            "proposal_count": proposals,
            "age_days": common.age_days_from_iso(posted_at) if posted_at else None,
            "published_text": date_text,
            "posted_at": posted_at,
            "source_updated_at": None,
            "deadline": deadline,
            "experience_level": experience_level,
            "currency": price["currency"],
            "budget_min": price["budget_min"],
            "budget_max": price["budget_max"],
            "price_raw": price["price_raw"],
            "price_type_hint": price["price_type_hint"],
            "features": feature_list,
            "source_fields": {
                "code": code,
                "status_text": status_text,
                "listing_facts": facts,
                "listing_date_text": date_text,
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
        match = re.search(r"[?&]page=(\d+)", anchor["href"])
        if match:
            total_pages = max(total_pages or 0, int(match.group(1)))
    notes = []
    if not cards:
        notes.append("کارت پروژه‌ای در صفحه ترمیت پیدا نشد.")
    elif skipped:
        notes.append(f"{skipped} کارت ناقص رد شد.")
    return {"items": items, "total_pages": total_pages, "notes": notes,
            "stats": {"cards_seen": len(cards), "skipped_incomplete": skipped}}


def _json_ld_job_posting(soup) -> dict:
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(script.get_text())
        except (TypeError, ValueError):
            continue
        candidates = data if isinstance(data, list) else [data]
        for entry in candidates:
            if isinstance(entry, dict) and entry.get("@type") == "JobPosting":
                return entry
            if isinstance(entry, dict) and "@graph" in entry:
                for sub in entry.get("@graph") or []:
                    if isinstance(sub, dict) and sub.get("@type") == "JobPosting":
                        return sub
    return {}


def parse_detail(html: str, item: dict, detail_url: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    out: dict = {"features": [], "source_fields": {"detail_url": detail_url, "detail_parser": DETAIL_PARSER}}
    fields = out["source_fields"]
    showcase = soup.select_one(".project-showcase") or soup
    h1 = showcase.select_one("h1")
    if h1:
        out["title"] = common.clean_text(h1.get_text(" ", strip=True))
    heading = showcase.select_one(".project-showcase-heading > div > span")
    if heading:
        out["source_category"] = common.clean_text(heading.get_text(" ", strip=True))
    employer = showcase.select_one(".project-showcase-heading p")
    if employer:
        # Remove svg text noise; get_text only text nodes already.
        out["features"].append(features.make_feature(
            "employer_name", common.clean_text(employer.get_text(" ", strip=True)),
            source="termit.ir", extraction_method="detail_employer", ftype="string"))
    budget_node = showcase.select_one(".project-showcase-budget")
    if budget_node:
        price = _budget_from_node(budget_node)
        out.update(price)
    for block in showcase.select(".project-showcase-facts span"):
        small = block.find("small")
        bold = block.find("b")
        if not small or not bold:
            continue
        label = common.clean_text(small.get_text(" ", strip=True))
        value = common.clean_text(bold.get_text(" ", strip=True))
        if label == "مهلت انجام":
            fields["deadline_text"] = value
            deadline = parsing.parse_jalali_date(value)
            if deadline:
                out["deadline"] = deadline
            else:
                out["_issues"] = {"deadline": {"status": "uninterpretable", "detail": value[:120]}}
        elif "پیشنهاد" in label:
            out["proposal_count"] = parsing.to_int_or_none(value)
            fields["proposals_text"] = value
        elif "پرداخت" in label:
            out["features"].append(features.make_feature(
                "payment_model", value, source="termit.ir",
                extraction_method="detail_facts", ftype="string"))
    desc = showcase.select_one(".project-markdown")
    if desc:
        out["description"] = common.clean_text(desc.get_text(" ", strip=True))
    skill_section = None
    for section in showcase.select("section"):
        heading_node = section.find(["h2", "h3", "h4"])
        if heading_node and "مهارت" in common.clean_text(heading_node.get_text(" ", strip=True)):
            skill_section = section
            break
    if skill_section:
        tags = common.dedupe_tags([
            common.clean_text(s.get_text(" ", strip=True)) for s in skill_section.select("span")
        ])
        if tags:
            out["skills"] = tags

    ld = _json_ld_job_posting(soup)
    if ld:
        fields["jsonld"] = {k: ld.get(k) for k in ("datePosted", "validThrough", "employmentType", "jobLocationType") if k in ld}
        if ld.get("datePosted"):
            posted = parsing.normalize_iso_date(ld.get("datePosted"))
            if posted:
                out["posted_at"] = posted
                out["age_days"] = common.age_days_from_iso(posted)
        if ld.get("employmentType"):
            raw_type = str(ld.get("employmentType"))
            out["employment_type"] = "contractor" if raw_type.upper() == "CONTRACTOR" else raw_type
        if ld.get("jobLocationType"):
            raw_mode = str(ld.get("jobLocationType"))
            out["work_mode"] = "remote" if raw_mode.upper() == "TELECOMMUTE" else raw_mode
        # baseSalary.unitText conflicts with the visible project budget label;
        # preserve it as raw unvalidated site data instead of trusting it.
        try:
            unit_text = ld["baseSalary"]["value"]["unitText"]
        except (KeyError, TypeError):
            unit_text = None
        if unit_text:
            out["features"].append(features.raw_feature(
                "jsonld_salary_unit_text", unit_text, source="termit.ir",
                extraction_method="detail_jsonld", validity="unvalidated"))
    return out


async def fetch_projects(limit: int = 250, max_days: int = 21, max_pages: int = MAX_PAGES,
                         client=None, delay: float = 1.2, detail_limit: int = DETAIL_LIMIT):
    async with common.fetch_session(client, delay=delay) as client:
        items, error = await common.crawl(
            page_url=lambda page: LISTING_URL if page == 1 else f"{LISTING_URL}?page={page}",
            parse_page=parse_listing,
            limit=limit, max_days=max_days, max_pages=min(max_pages, MAX_PAGES),
            delay=delay, client=client,
            empty_message="پروژه‌ی عمومی جدیدی در ترمیت یافت نشد.",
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
