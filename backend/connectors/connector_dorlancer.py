"""Dorlancer (dorlancer.ir) connector using its public JSON API.

The public project page ``https://dorlancer.ir/project`` is a React shell; the
same site's public API at ``https://api.dorlancer.ir`` exposes
``GET /api/projects/latest`` and ``GET /api/projects/{id}`` without login.
robots.txt on both hosts allows crawling (api.dorlancer.ir has an empty
Disallow). No authenticated or hidden endpoint is used.

The public payload currently returns ``budget: null`` and ``budget_type: null``
for every project. Price therefore stays ``unknown`` (never zero and never
guessed); any non-null budget is preserved as raw unvalidated site data.
"""

from __future__ import annotations

import json
from typing import Any

from . import _common as common
from . import enrich, features, parsing

SOURCE = "dorlancer"
ORIGIN = "https://dorlancer.ir"
API_ORIGIN = "https://api.dorlancer.ir"
LISTING_API = f"{API_ORIGIN}/api/projects/latest"
DETAIL_API = f"{API_ORIGIN}/api/projects/{{id}}"
PUBLIC_PROJECT_URL = f"{ORIGIN}/projects/{{id}}"
PARSER = "dorlancer_public_api_v1"
DETAIL_PARSER = "dorlancer_public_api_detail_v1"
DETAIL_REQUIRED_FIELDS = ("duration",)
DETAIL_LIMIT = 60


def _skill_names(values: Any) -> list[str]:
    out: list[str] = []
    for value in values or []:
        if isinstance(value, dict):
            text = common.clean_text(value.get("name") or value.get("title") or value.get("slug"))
        else:
            text = common.clean_text(value)
        if text:
            out.append(text)
    return common.dedupe_tags(out)


def _status_from_api(value: Any) -> str:
    text = str(value or "").strip().casefold()
    if text in ("approved", "published", "active", "open"):
        return "open"
    if text in ("rejected", "closed", "expired", "cancelled", "deleted"):
        return "closed"
    if text in ("pending", "paused", "draft"):
        return "paused"
    return "unknown"


def _base_item(entry: dict[str, Any], *, parser_name: str = PARSER) -> dict[str, Any] | None:
    pid = str(entry.get("id") or "").strip()
    title = common.clean_text(entry.get("title"))
    if not pid or not title:
        return None
    uploaded = parsing.normalize_iso_date(entry.get("uploaded_at") or entry.get("published_at") or entry.get("created_at"))
    expire = parsing.normalize_iso_date(entry.get("expire_at") or entry.get("expires_at"))
    description = str(entry.get("description") or "")
    tags = _skill_names(entry.get("hashtags")) + _skill_names(entry.get("categories")) + _skill_names(entry.get("skills"))
    tags = common.dedupe_tags(tags)
    location_parts = [common.clean_text(entry.get(k)) for k in ("country", "province", "city")]
    location = "، ".join(dict.fromkeys(x for x in location_parts if x)) or common.clean_text(entry.get("location")) or None
    feature_list = []
    if entry.get("priority") is not None:
        feature_list.append(features.make_feature(
            "priority", common.clean_text(entry.get("priority")), source="api.dorlancer.ir",
            extraction_method="api_field", ftype="string"))
    for key, ftype in (("capacity", "integer"), ("remaining_capacity", "integer"),
                       ("views_count", "integer"), ("likes_count", "integer"),
                       ("max_resumes", "integer"), ("max_team_members", "integer")):
        if entry.get(key) is not None:
            feature_list.append(features.make_feature(
                key, parsing.to_int_or_none(entry.get(key)), source="api.dorlancer.ir",
                extraction_method="api_field", ftype=ftype))
    for key in ("is_urgent", "is_paid", "is_special"):
        if isinstance(entry.get(key), bool):
            feature_list.append(features.make_feature(
                key, entry[key], source="api.dorlancer.ir",
                extraction_method="api_field", ftype="boolean"))
    for key in ("slug", "ad_code", "duration"):
        if entry.get(key):
            feature_list.append(features.make_feature(
                key, common.clean_text(entry.get(key)), source="api.dorlancer.ir",
                extraction_method="api_field", ftype="string"))
    if entry.get("categories"):
        feature_list.append(features.make_feature(
            "categories", entry.get("categories"), source="api.dorlancer.ir",
            extraction_method="api_field", ftype="json"))
    raw_budget = entry.get("budget")
    if raw_budget not in (None, ""):
        feature_list.append(features.raw_feature(
            "source_budget_raw", raw_budget, source="api.dorlancer.ir",
            extraction_method="api_field", validity="unvalidated"))

    work_mode = None
    collab = common.clean_text(entry.get("collaborator_type") or entry.get("employment_type"))
    if collab.casefold() in ("remote", "onsite", "hybrid", "دورکاری", "حضوری"):
        work_mode = {"دورکاری": "remote", "حضوری": "onsite"}.get(collab, collab.casefold())
    duration_value = common.clean_text(entry.get("duration")) or None
    long_term = None
    if duration_value:
        if "بلند" in duration_value:
            long_term = True
        elif "قراردادی" in duration_value:
            long_term = False

    return {
        "source": SOURCE,
        "source_project_id": pid,
        "title": title,
        "description": description,
        "url": PUBLIC_PROJECT_URL.format(id=pid),
        "source_skills": tags,
        "skills": tags,
        "source_category": (tags[0] if tags else None) or None,
        "proposal_count": parsing.to_int_or_none(entry.get("proposals_count")),
        "status": _status_from_api(entry.get("status") or "approved"),
        "age_days": common.age_days_from_iso(uploaded) if uploaded else None,
        "published_text": uploaded or "",
        "posted_at": uploaded,
        "source_updated_at": parsing.normalize_iso_date(entry.get("updated_at")),
        "deadline": expire,
        "duration": duration_value,
        "duration_days": None,
        "work_mode": work_mode,
        "employment_type": None,
        "location": location,
        "team_size": parsing.to_int_or_none(entry.get("max_team_members")),
        "long_term": long_term,
        # Public budget fields are null; price intentionally stays unknown.
        "currency": "IRR",
        "budget_min": None,
        "budget_max": None,
        "price_raw": "",
        "price_type_hint": None,
        "_issues": (
            {"price": {"status": "uninterpretable", "detail": f"non-null API budget without documented unit: {raw_budget!r}"}}
            if raw_budget not in (None, "") else {}
        ),
        "features": feature_list,
        "source_fields": {
            "id": pid,
            "slug": entry.get("slug"),
            "ad_code": entry.get("ad_code"),
            "priority": entry.get("priority"),
            "capacity": entry.get("capacity"),
            "remaining_capacity": entry.get("remaining_capacity"),
            "budget_raw": raw_budget,
            "budget_type_raw": entry.get("budget_type"),
            "collaborator_type": entry.get("collaborator_type") or entry.get("employment_type"),
        },
        "raw_data": {
            "parser": parser_name,
            "listing_api": LISTING_API,
            "listing_entry": entry,
        },
    }


def parse_listing_payload(payload: Any, listing_url: str = LISTING_API) -> dict:
    if isinstance(payload, dict):
        entries = payload.get("data")
    elif isinstance(payload, list):
        entries = payload
    else:
        entries = None
    items: list[dict] = []
    skipped = 0
    for entry in entries or []:
        if not isinstance(entry, dict):
            skipped += 1
            continue
        item = _base_item(entry)
        if item is None:
            skipped += 1
        else:
            item["raw_data"]["listing_api"] = listing_url
            items.append(item)
    notes = []
    if not entries:
        notes.append("پاسخی از API عمومی دورلنسر دریافت نشد یا آرایه data خالی بود.")
    return {"items": items, "notes": notes,
            "stats": {"api_entries": len(entries or []), "skipped_incomplete": skipped}}


def parse_detail_payload(payload: Any, item: dict, detail_url: str) -> dict | None:
    if not isinstance(payload, dict):
        return None
    pid = str(payload.get("id") or "")
    if pid and item.get("source_project_id") and pid != str(item["source_project_id"]):
        return None
    out: dict = {"features": [], "source_fields": {"detail_url": detail_url, "detail_parser": DETAIL_PARSER},
                 "raw_data": {"entry": payload}}
    fields = out["source_fields"]
    if payload.get("title"):
        out["title"] = common.clean_text(payload.get("title"))
    description = str(payload.get("description") or "")
    if description:
        # Store plain text for the normalizer; raw HTML stays in raw_data.
        out["description"] = parsing.strip_html(description)
    uploaded = parsing.normalize_iso_date(payload.get("published_at") or payload.get("created_at") or payload.get("uploaded_at"))
    if uploaded:
        out["posted_at"] = uploaded
        out["age_days"] = common.age_days_from_iso(uploaded)
    expire = parsing.normalize_iso_date(payload.get("expires_at") or payload.get("expire_at"))
    if expire:
        out["deadline"] = expire
    updated = parsing.normalize_iso_date(payload.get("updated_at"))
    if updated:
        out["source_updated_at"] = updated
    tags = common.dedupe_tags(
        _skill_names(payload.get("hashtags")) + _skill_names(payload.get("categories")) + _skill_names(payload.get("skills"))
    )
    if tags:
        out["skills"] = tags
    if payload.get("categories"):
        out["source_category"] = _skill_names(payload.get("categories"))[0] if _skill_names(payload.get("categories")) else None
    proposals = parsing.to_int_or_none(payload.get("proposals_count"))
    if proposals is not None:
        out["proposal_count"] = proposals
    status = _status_from_api(payload.get("status"))
    if status != "unknown":
        out["status"] = status
    duration = common.clean_text(payload.get("duration"))
    if duration:
        out["duration"] = duration
        out["features"].append(features.make_feature(
            "duration", duration, source="api.dorlancer.ir",
            extraction_method="detail_api_field", ftype="string"))
        if "بلند" in duration:
            out["long_term"] = True
        elif "قراردادی" in duration:
            out["long_term"] = False
    collab = common.clean_text(payload.get("collaborator_type") or payload.get("employment_type"))
    if collab:
        fields["collaborator_type"] = collab
        if collab.casefold() in ("remote", "onsite", "hybrid"):
            out["work_mode"] = collab.casefold()
    location_parts = [common.clean_text(payload.get(k)) for k in ("country", "province", "city")]
    location = "، ".join(dict.fromkeys(x for x in location_parts if x))
    if location:
        out["location"] = location
    if payload.get("max_team_members") is not None:
        out["team_size"] = parsing.to_int_or_none(payload.get("max_team_members"))
    for key, ftype in (("capacity", "integer"), ("remaining_capacity", "integer"),
                       ("views_count", "integer"), ("likes_count", "integer"),
                       ("max_resumes", "integer"), ("max_team_members", "integer")):
        if payload.get(key) is not None:
            out["features"].append(features.make_feature(
                key, parsing.to_int_or_none(payload.get(key)), source="api.dorlancer.ir",
                extraction_method="detail_api_field", ftype=ftype))
    for key in ("is_urgent", "is_paid", "is_special"):
        if isinstance(payload.get(key), bool):
            out["features"].append(features.make_feature(
                key, payload[key], source="api.dorlancer.ir",
                extraction_method="detail_api_field", ftype="boolean"))
    fields.update({
        key: payload.get(key) for key in ("slug", "ad_code", "priority", "capacity", "remaining_capacity")
        if payload.get(key) is not None
    })
    raw_budget = payload.get("budget")
    fields["budget_raw"] = raw_budget
    fields["budget_type_raw"] = payload.get("budget_type")
    if raw_budget not in (None, ""):
        out["features"].append(features.raw_feature(
            "source_budget_raw", raw_budget, source="api.dorlancer.ir",
            extraction_method="detail_api_field", validity="unvalidated"))
        out["_issues"] = {"price": {"status": "uninterpretable",
                                    "detail": f"non-null API budget without documented unit: {raw_budget!r}"}}
    return out


def detail_url(item: dict[str, Any]) -> str:
    return DETAIL_API.format(id=item["source_project_id"])


def parse_detail(html: str, item: dict[str, Any], detail_url: str) -> dict[str, Any] | None:
    """Adapt the JSON detail API response to the shared detail parser contract."""
    try:
        payload = json.loads(html)
    except (TypeError, ValueError):
        return None
    return parse_detail_payload(payload, item, detail_url)


async def fetch_projects(limit: int = 250, max_days: int = 21, max_pages: int = 1,
                         client=None, delay: float = 1.2, detail_limit: int = DETAIL_LIMIT):
    async with common.fetch_session(client, delay=delay) as client:
        notes: list[str] = []
        items = common.ItemList()
        items.stats = client.stats
        try:
            response = await client.get(LISTING_API)
            if response.status_code != 200:
                status = int(response.status_code)
                client.stats["stop_reason"] = (
                    "rate_limited" if status == 429
                    else "access_denied" if status in (401, 403)
                    else f"http_{status}"
                )
                return items, f"HTTP {response.status_code} از API عمومی دورلنسر"
            payload = response.json()
        except common.RobotsBlocked as exc:
            client.stats["stop_reason"] = "robots_disallowed"
            return items, f"robots.txt مانع دریافت API عمومی دورلنسر شد: {exc}"
        except Exception as exc:  # noqa: BLE001
            client.stats["stop_reason"] = "network_error"
            return items, f"خطا در دریافت API عمومی دورلنسر: {type(exc).__name__}: {exc}"
        parsed = parse_listing_payload(payload)
        notes.extend(parsed.get("notes") or [])
        items.stats.update(parsed.get("stats") or {})
        items.stats["pages_fetched"] = 1
        accepted = 0
        for item in parsed["items"]:
            age = item.get("age_days")
            if limit and len(items) >= limit:
                break
            if max_days and max_days > 0 and age is not None and age > max_days:
                continue
            items.append(item)
            accepted += 1

        # Detail enrichment via public API, isolated per project and bounded by
        # the same limit/backfill metadata contract as the HTML connectors.
        if items:
            detail_notes, stats = await enrich.enrich_items(
                items, client=client,
                detail_url=detail_url,
                parse_detail=parse_detail,
                max_items=min(detail_limit, limit),
                concurrency=3, delay=min(0.4, delay / 2) if delay else 0,
                detail_required_fields=DETAIL_REQUIRED_FIELDS,
            )
            items.stats.update(stats)
            if detail_notes:
                notes.extend(detail_notes)
        items.stats["stop_reason"] = (
            "completed" if items else "empty_page"
        )
        if not items:
            notes.append("پروژه‌ی عمومی جدیدی در دورلنسر یافت نشد.")
        return items, "; ".join(dict.fromkeys(notes))
