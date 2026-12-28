"""Shared normalizer: raw connector item -> canonical ProjectX opportunity.

All connectors, old and new, feed raw items into ``normalize_record``. The
normalizer never guesses missing values. Missing/unknown fields are classified
in the canonical Phase 2 completeness report (``available``,
``site_lacks_data``, ``detail_not_fetched``,
``detail_not_fetched_due_to_limit``, ``extraction_failed``, ``unparseable``).
Legacy issue statuses are accepted and canonicalized for compatibility.
"""

from __future__ import annotations

import json
import re
from typing import Any

import categories
import skill_taxonomy
from . import contracts, features as feature_lib, parsing
from . import _common as common

_SOURCE_DOMAINS = {
    "ponisha": "ponisha.ir",
    "karlancer": "karlancer.com",
    "parscoders": "parscoders.com",
    "rgb": "rgb.ir",
    "lancerify": "lancerify.com",
    "termit": "termit.ir",
    "karkon": "karkon.me",
    "dorlancer": "api.dorlancer.ir",
}

_CURRENCY_ALIASES = {
    "IRT": "IRT", "TOMAN": "IRT", "تومان": "IRT", "تومن": "IRT",
    "IRR": "IRR", "RIAL": "IRR", "ریال": "IRR",
}


def _get(connector, name, default=None):
    if connector is None:
        return default
    if isinstance(connector, dict):
        return connector.get(name, default)
    return getattr(connector, name, default)


def _as_set(value) -> set[str]:
    if not value:
        return set()
    if isinstance(value, str):
        return {value}
    return {str(v) for v in value}


def _nonempty_logical(value) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, dict, tuple, set)):
        return len(value) > 0
    return True


_ISSUE_STATUS_ALIASES = {
    "present": "available",
    "extraction_failure": "extraction_failed",
    "uninterpretable": "unparseable",
    "fetched": "available",
    "failed": "extraction_failed",
    "error": "extraction_failed",
}

_DETAIL_STATUS_ALIASES = dict(contracts.DETAIL_STATUS_ALIASES)


def _canonical_status(value: Any, *, default: str = "extraction_failed") -> str:
    text = str(value or "").strip()
    text = contracts.COMPLETENESS_STATUS_ALIASES.get(text, text)
    text = _ISSUE_STATUS_ALIASES.get(text, text)
    if text in contracts.COMPLETENESS_STATUSES:
        return text
    return default


def _normalize_issue(issues: dict[str, Any] | None, field: str) -> dict[str, Any] | None:
    if not isinstance(issues, dict):
        return None
    issue = issues.get(field)
    if not issue:
        return None
    if isinstance(issue, str):
        status = _canonical_status(issue)
        return {"status": status, "detail": ""}
    if isinstance(issue, dict):
        status = _canonical_status(issue.get("status"))
        return {"status": status, "detail": str(issue.get("detail") or issue.get("raw") or "")[:300]}
    return {"status": "extraction_failed", "detail": str(issue)[:300]}


def _detail_metadata(raw: dict[str, Any], connector=None
                     ) -> tuple[str, set[str], dict[str, Any]]:
    """Read deterministic detail fetch metadata from a raw connector item.

    Pre-Phase-2 raw rows have no ``_detail`` block; their legacy detail markers
    are inferred, and for detail-capable connectors an unknown state means the
    detail was not fetched yet (never that the site lacks the data).
    """
    meta = raw.get("_detail") if isinstance(raw.get("_detail"), dict) else {}
    effective_meta = dict(meta)
    raw_status = meta.get("status") or raw.get("_detail_status") or ""
    if raw_status:
        status = contracts.canonical_detail_status(
            _DETAIL_STATUS_ALIASES.get(str(raw_status).strip(), raw_status),
            default="",
        )
    else:
        inferred = contracts.legacy_detail_status(raw)
        status = contracts.canonical_detail_status(
            _DETAIL_STATUS_ALIASES.get(inferred, inferred), default="",
        )
        if status:
            effective_meta.setdefault("status", status)
            if status == "extraction_failed":
                sf = raw.get("source_fields") if isinstance(raw.get("source_fields"), dict) else {}
                if sf.get("detail_error") and not effective_meta.get("error"):
                    effective_meta["error"] = str(sf.get("detail_error"))[:300]
    fields_value = (
        meta.get("required_fields")
        if meta.get("required_fields") is not None
        else raw.get("_detail_required_fields")
    )
    fields: set[str] = set()
    if isinstance(fields_value, str):
        fields = {fields_value}
    elif isinstance(fields_value, (list, tuple, set)):
        fields = {str(f) for f in fields_value if str(f or "").strip()}
    if not fields:
        connector_fields = _get(connector, "DETAIL_REQUIRED_FIELDS", None)
        if connector_fields is None:
            connector_fields = _get(connector, "detail_required_fields", None)
        if isinstance(connector_fields, str):
            fields = {connector_fields}
        elif isinstance(connector_fields, (list, tuple, set)):
            fields = {str(f) for f in connector_fields if str(f or "").strip()}
        if fields and not status:
            status = "detail_not_fetched"
    if not effective_meta.get("parser"):
        raw_data = raw.get("raw_data") if isinstance(raw.get("raw_data"), dict) else {}
        sf = raw.get("source_fields") if isinstance(raw.get("source_fields"), dict) else {}
        parser = raw_data.get("detail_parser") or sf.get("detail_parser") or ""
        if parser:
            effective_meta["parser"] = str(parser)
    return status, fields, effective_meta


def _normalize_price(raw: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None, str]:
    """Return (price block, optional issue, provenance)."""
    issues: dict[str, Any] = {}
    raw_currency = str(raw.get("currency") or raw.get("source_currency") or "IRT").strip().upper()
    source_currency = _CURRENCY_ALIASES.get(raw_currency)
    currency_issue = False
    if source_currency is None:
        source_currency = "IRT"
        currency_issue = True
        issues["price"] = {"status": "unparseable", "raw": raw_currency}

    raw_min = parsing.to_int_or_none(raw.get("budget_min"))
    raw_max = parsing.to_int_or_none(raw.get("budget_max"))
    if raw_min is not None and raw_min <= 0:
        raw_min = None
    if raw_max is not None and raw_max <= 0:
        raw_max = None
    if raw_min is not None and raw_min < 0:
        raw_min = None
        issues["price"] = {"status": "unparseable", "raw": str(raw.get("budget_min"))}
    if raw_max is not None and raw_max < 0:
        raw_max = None
        issues["price"] = {"status": "unparseable", "raw": str(raw.get("budget_max"))}

    price_raw = str(raw.get("price_raw") or "").strip()
    legacy_budget = str(raw.get("budget") or "").strip()
    if not price_raw and legacy_budget and legacy_budget not in ("نامشخص", "unknown"):
        price_raw = legacy_budget

    hint = raw.get("price_type_hint") or raw.get("price_type")
    hint = str(hint or "").strip().lower()
    if hint not in contracts.PRICE_TYPES:
        hint = ""
    text_hint, text_unit = parsing.price_hint_from_text(price_raw) if price_raw else (None, None)
    if not hint and text_hint:
        hint = text_hint

    price_unit = str(raw.get("price_unit") or text_unit or "project").strip().lower()
    if price_unit not in contracts.PRICE_UNITS:
        price_unit = "unknown"

    # Fallback extraction from explicit price text when a connector supplied
    # only the raw wording. This never reads description/title.
    if raw_min is None and raw_max is None and price_raw and not hint and not currency_issue:
        amounts = parsing.parse_amounts_toman(price_raw, default_unit="IRT")
        if len(amounts) >= 2:
            raw_min, raw_max = amounts[0], amounts[1]
            issues.setdefault("price_source", {"status": "extraction_failed", "detail": "amount parsed by normalizer fallback"})
        elif len(amounts) == 1:
            raw_min = raw_max = amounts[0]

    # Convert raw Toman/IRR to internal canonical IRR (Rial).
    multiplier = 10 if source_currency == "IRT" else 1
    canon_min = raw_min * multiplier if raw_min is not None else None
    canon_max = raw_max * multiplier if raw_max is not None else None
    if canon_min is not None and canon_max is not None and canon_min > canon_max:
        canon_min, canon_max = canon_max, canon_min

    legacy_type = str(raw.get("budget_type") or "").strip().lower()
    if hint == "free":
        price_type = "free"
        canon_min = canon_max = 0
    elif hint in ("negotiable", "auction", "hourly"):
        price_type = hint
        if hint == "hourly":
            price_unit = "hour" if price_unit in ("project", "unknown") else price_unit
    elif hint in ("fixed", "range") and hint == "fixed" and canon_min is None and canon_max is None:
        price_type = "fixed"  # explicit fixed label without an amount
        if currency_issue:
            price_type = "unknown"
    elif canon_min is not None or canon_max is not None:
        if canon_min is not None and canon_max is not None and canon_min == canon_max:
            price_type = "fixed"
        else:
            price_type = "range"
        if legacy_type == "fixed" and canon_min is not None and canon_max is None:
            canon_max = canon_min
            price_type = "fixed"
    else:
        price_type = "unknown"
        if legacy_type in ("negotiable", "auction", "free", "hourly"):
            price_type = legacy_type

    price_known = price_type != "unknown"
    if price_known:
        provenance = "extracted" if "price_source" in issues and issues["price_source"]["status"] == "extraction_failed" else "direct"
        # normalizer fallback is still extraction, not a direct source field
        if "price_source" in issues:
            provenance = "extracted"
    else:
        provenance = "unavailable"
        if price_raw and not currency_issue:
            existing = issues.get("price")
            if not existing or existing.get("status") != "unparseable":
                issues["price"] = {"status": "unparseable", "raw": price_raw[:300]}
        # Remove helper marker from public issue output.
    issues.pop("price_source", None)

    block = {
        "price_type": price_type,
        "budget_min": canon_min,
        "budget_max": canon_max,
        "currency": "IRR",
        "price_unit": price_unit if price_known else "unknown",
        "price_raw": price_raw,
        "price_known": price_known,
    }
    # If there were conflicting bounds, keep an issue for completeness even
    # when a type was explicitly negotiable (no numeric bounds needed).
    issue = None
    if "price" in issues:
        issue = issues["price"]
    elif price_known:
        issue = None
    return block, issue, provenance


def _legacy_features(source: str, raw: dict[str, Any]) -> list[dict[str, Any]]:
    """Site-specific features for legacy connectors that only set source_fields."""
    sf = raw.get("source_fields") if isinstance(raw.get("source_fields"), dict) else {}
    domain = _SOURCE_DOMAINS.get(source, source)
    out: list[dict[str, Any]] = []

    def add(name, value, method="source_json_field", ftype="string", validity=None):
        if value is None:
            return
        out.append(feature_lib.make_feature(name, value, source=domain, extraction_method=method,
                                            ftype=ftype, validity=validity))

    if source == "ponisha":
        if sf.get("priority") is not None:
            add("priority", str(sf.get("priority")), ftype="string")
        if sf.get("promotions") is not None:
            add("promotions", sf.get("promotions"), ftype="json")
        if sf.get("approved_at") is not None:
            add("source_approved_at_ms", sf.get("approved_at"), ftype="integer")
        if sf.get("bidding_closed_at") is not None:
            add("source_bidding_closed_at_ms", sf.get("bidding_closed_at"), ftype="integer")
    elif source == "karlancer":
        if sf.get("job_duration_days") is not None:
            add("job_duration_days", sf.get("job_duration_days"), ftype="integer")
        if sf.get("country") is not None:
            add("country", str(sf.get("country")), ftype="string")
        if sf.get("ladder_at") is not None:
            add("ladder_at", sf.get("ladder_at"), ftype="string")
        if sf.get("category_id") is not None:
            add("source_category_id", sf.get("category_id"), ftype="integer")
        for flag, value in (sf.get("flags") or {}).items():
            add(f"flag_{flag}", bool(value), ftype="boolean")
    elif source == "parscoders":
        if sf.get("site_project_code"):
            add("site_project_code", str(sf.get("site_project_code")), ftype="string")
        if sf.get("title_base"):
            add("title_base", str(sf.get("title_base")), ftype="string")
        if sf.get("meta_text"):
            add("listing_meta_text", str(sf.get("meta_text")), ftype="string")
        if sf.get("description_is_listing_snippet") is not None:
            add("description_is_listing_snippet", bool(sf.get("description_is_listing_snippet")), ftype="boolean")
    return out


def _normalize_features(source: str, raw: dict[str, Any]) -> list[dict[str, Any]]:
    raw_features = list(raw.get("features") or []) if isinstance(raw.get("features"), (list, tuple)) else []
    raw_features.extend(_legacy_features(source, raw))
    validated = feature_lib.validate_features(raw_features)
    # De-duplicate identical feature name+source records while keeping first.
    seen: set[tuple[str, str]] = set()
    out: list[dict[str, Any]] = []
    for feature in validated:
        key = (feature.get("name") or "", feature.get("source") or "")
        if key in seen:
            continue
        seen.add(key)
        out.append(feature)
    return out


def _normalize_category(raw: dict[str, Any], title: str, description: str,
                        skills: list[str]) -> tuple[str, str, str]:
    source_category = str(raw.get("source_category") or "").strip()
    explicit = str(raw.get("category") or "").strip()
    if explicit and explicit in categories.SLUGS:
        return explicit, source_category or explicit, "direct"
    if explicit:
        mapped = categories.classify(standard_category=explicit)
        if mapped != "other" or source_category:
            return mapped, source_category or explicit, "direct"
    if source_category:
        normalized = categories.normalize(source_category).replace(" ", "_")
        if source_category in categories.SLUGS:
            return source_category, source_category, "direct"
        if normalized in categories.SLUGS:
            return normalized, source_category, "direct"
    derived = categories.classify(title, description, skills)
    return derived, source_category, ("inferred" if derived != "other" else "unavailable")


def _age_from_posted(posted_at: str | None) -> int | None:
    if not posted_at:
        return None
    try:
        from datetime import datetime, timezone
        dt = datetime.fromisoformat(str(posted_at).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = datetime.now(timezone.utc) - dt.astimezone(timezone.utc)
        return max(0, delta.days)
    except (TypeError, ValueError):
        return None


def normalize_record(source: str, raw_item: dict[str, Any], connector=None) -> dict[str, Any]:
    """Normalize one raw connector item. Pure: no database or network access."""
    raw = dict(raw_item or {})
    source = str(source or raw.get("source") or "").strip()
    issues = dict(raw.get("_issues")) if isinstance(raw.get("_issues"), dict) else {}

    title = common.clean_text(raw.get("title"))
    description = parsing.strip_html(raw.get("description"))
    url = parsing.clean_url(raw.get("url"))
    source_project_id = str(raw.get("source_project_id") or raw.get("external_id") or "").strip()
    if not source_project_id and url:
        # Legacy/demo items may only provide a URL; keep a stable identity
        # instead of rejecting otherwise usable records.
        source_project_id = parsing.project_id_from_url(url) or url
    source_skills = [common.clean_text(x) for x in (raw.get("source_skills") or raw.get("skills") or []) if common.clean_text(x)]
    source_skills = list(dict.fromkeys(source_skills))

    # Remove duplicate tags case-insensitively while preserving first spelling.
    deduped: list[str] = []
    seen_tags: set[str] = set()
    for tag in source_skills:
        key = tag.casefold()
        if key not in seen_tags:
            seen_tags.add(key)
            deduped.append(tag)
    source_skills = deduped

    skills_meta = skill_taxonomy.enrich(title, description, source_skills)
    # Standard skills list = all directly evidenced canonical names (official
    # tags, title and description mentions; unknown tags kept verbatim).
    # Inferred parent technologies live only in skills_meta with
    # source="inferred" and are never presented as explicit requirements.
    direct_names: list[str] = []
    seen_skill_names: set[str] = set()
    for meta in skills_meta:
        if meta.get("source") == "inferred":
            continue
        name = meta.get("canonical_name") or meta.get("name")
        if not name:
            continue
        key = str(name).casefold()
        if key in seen_skill_names:
            continue
        seen_skill_names.add(key)
        direct_names.append(str(name))
    skills = direct_names

    price, price_issue, price_provenance = _normalize_price(raw)
    if price_issue:
        issues.setdefault("price", price_issue)

    posted_raw = raw.get("posted_at") if raw.get("posted_at") is not None else raw.get("source_created_at")
    posted_at = parsing.normalize_iso_date(posted_raw) if posted_raw else None
    if posted_raw and not posted_at:
        issues.setdefault("posted_at", {"status": "unparseable", "raw": str(posted_raw)[:120]})

    deadline_raw = raw.get("deadline")
    deadline = parsing.normalize_iso_date(deadline_raw) if deadline_raw else None
    if deadline_raw and not deadline:
        issues.setdefault("deadline", {"status": "unparseable", "raw": str(deadline_raw)[:120]})

    source_updated_raw = raw.get("source_updated_at")
    source_updated_at = parsing.normalize_iso_date(source_updated_raw) if source_updated_raw else None
    if source_updated_raw and not source_updated_at:
        issues.setdefault("source_updated_at", {"status": "unparseable", "raw": str(source_updated_raw)[:120]})

    age_days = parsing.to_int_or_none(raw.get("age_days"))
    if age_days is not None and age_days < 0:
        age_days = None
    if age_days is None and posted_at:
        age_days = _age_from_posted(posted_at)

    proposal_count = parsing.to_int_or_none(raw.get("proposal_count"))
    if proposal_count is None:
        proposal_count = parsing.to_int_or_none(raw.get("proposals_count"))
    if proposal_count is not None and proposal_count < 0:
        proposal_count = None

    duration_text = common.clean_text(raw.get("duration")) or None
    duration_days = parsing.to_int_or_none(raw.get("duration_days"))
    if duration_days is None and duration_text:
        duration_days = parsing.parse_duration_days(duration_text)
    if raw.get("duration_days") is not None and duration_days is None:
        issues.setdefault("duration", {"status": "unparseable", "raw": str(raw.get("duration_days"))[:120]})

    team_size = parsing.to_int_or_none(raw.get("team_size"))
    employer_rating = parsing.to_float_or_none(raw.get("employer_rating"))
    if raw.get("employer_rating") not in (None, "", "-") and employer_rating is None:
        issues.setdefault("employer_rating", {"status": "unparseable", "raw": str(raw.get("employer_rating"))[:120]})
    employer_history = raw.get("employer_history")
    if employer_history is None:
        employer_history = {}
    if not isinstance(employer_history, (dict, list)):
        employer_history = {"raw": employer_history}

    def bool_field(name):
        value = raw.get(name)
        if value is None or isinstance(value, bool):
            return value
        if isinstance(value, (int, float)) and value in (0, 1):
            return bool(value)
        norm = str(value).strip().casefold()
        if norm in ("true", "1", "yes", "بله"):
            return True
        if norm in ("false", "0", "no", "خیر"):
            return False
        return None

    portfolio_required = bool_field("portfolio_required")
    long_term = bool_field("long_term")
    status = raw.get("status") if raw.get("status") in contracts.STATUS_VALUES else parsing.status_from_text(raw.get("status") or raw.get("status_text"))
    if status == "unknown" and raw.get("status_text"):
        status = parsing.status_from_text(raw.get("status_text"))
    category, source_category, category_provenance = _normalize_category(raw, title, description, skills)

    features = _normalize_features(source, raw)
    field_issues = {}
    for field, issue in issues.items():
        normalized = _normalize_issue({field: issue}, field)
        if normalized:
            field_issues[field] = normalized

    normalized: dict[str, Any] = {
        "schema_version": contracts.NORMALIZED_SCHEMA_VERSION,
        "id": source_project_id,
        "source": source,
        "external_id": source_project_id,
        "source_project_id": source_project_id,
        "title": title,
        "description": description,
        "url": url,
        "category": category,
        "source_category": source_category,
        "skills": skills,
        "source_skills": source_skills,
        "skills_meta": skills_meta,
        "skills_stats": skill_taxonomy.stats(skills_meta),
        "price_type": price["price_type"],
        "budget_min": price["budget_min"],
        "budget_max": price["budget_max"],
        "currency": price["currency"],
        "price_unit": price["price_unit"],
        "price_raw": price["price_raw"],
        "price_known": price["price_known"],
        "status": status,
        "posted_at": posted_at,
        "source_created_at": posted_at,
        "source_updated_at": source_updated_at,
        "collected_at": parsing.now_iso(),
        "proposal_count": proposal_count,
        "proposals_count": proposal_count,
        "age_days": age_days,
        "deadline": deadline,
        "duration": duration_text,
        "duration_days": duration_days,
        "experience_level": common.clean_text(raw.get("experience_level")) or None,
        "work_mode": common.clean_text(raw.get("work_mode")) or None,
        "employment_type": common.clean_text(raw.get("employment_type")) or None,
        "location": common.clean_text(raw.get("location")) or None,
        "team_size": team_size,
        "employer_rating": employer_rating,
        "employer_history": employer_history,
        "portfolio_required": portfolio_required,
        "long_term": long_term,
        "features": features,
        "published_text": raw.get("published_text", "") or "",
        "source_fields": raw.get("source_fields") if isinstance(raw.get("source_fields"), dict) else {},
        "raw_data": raw.get("raw_data") if isinstance(raw.get("raw_data"), dict) else {},
        "match_url_like": raw.get("match_url_like"),
    }

    # ------------------------------------------------------------------
    # Data completeness: distinguish what the site does not publish from an
    # extraction failure and from raw data that could not be interpreted.
    # ------------------------------------------------------------------
    public_fields = _as_set(raw.get("_public_fields")) or _as_set(_get(connector, "public_fields", None))
    always_fields = _as_set(raw.get("_always_public_fields")) or _as_set(_get(connector, "always_public_fields", None))

    provenance_map = {
        "title": "direct" if title else "unavailable",
        "description": "direct" if description else "unavailable",
        "url": "direct" if url else "unavailable",
        "category": category_provenance,
        "skills": (
            "direct" if any(m.get("source") == "tag" and m.get("is_known") for m in skills_meta)
            else ("inferred" if any(m.get("source") == "inferred" for m in skills_meta) else "unavailable")
        ),
        "price": price_provenance,
        "status": "direct" if status != "unknown" else "unavailable",
        "posted_at": "direct" if posted_at else "unavailable",
        "source_updated_at": "direct" if source_updated_at else "unavailable",
        "proposal_count": "direct" if proposal_count is not None else "unavailable",
        "deadline": "direct" if deadline else "unavailable",
        "duration": "direct" if (duration_text or duration_days is not None) else "unavailable",
        "experience_level": "direct" if normalized["experience_level"] else "unavailable",
        "work_mode": "direct" if normalized["work_mode"] else "unavailable",
        "employment_type": "direct" if normalized["employment_type"] else "unavailable",
        "location": "direct" if normalized["location"] else "unavailable",
        "team_size": "direct" if team_size is not None else "unavailable",
        "employer_rating": "direct" if employer_rating is not None else "unavailable",
        "employer_history": "direct" if employer_history else "unavailable",
        "portfolio_required": "direct" if portfolio_required is not None else "unavailable",
        "long_term": "direct" if long_term is not None else "unavailable",
    }
    # Price completeness uses the canonical price object, not raw budget_min.
    value_by_field = {
        "title": title, "description": description, "url": url,
        "category": category if category and category != "other" else None,
        "skills": skills, "price": price if price["price_known"] else None,
        "status": status if status != "unknown" else None,
        "posted_at": posted_at, "source_updated_at": source_updated_at,
        "proposal_count": proposal_count, "deadline": deadline,
        "duration": duration_text or duration_days,
        "experience_level": normalized["experience_level"],
        "work_mode": normalized["work_mode"],
        "employment_type": normalized["employment_type"],
        "location": normalized["location"],
        "team_size": team_size,
        "employer_rating": employer_rating,
        "employer_history": employer_history,
        "portfolio_required": portfolio_required,
        "long_term": long_term,
    }
    completeness_fields: dict[str, dict[str, Any]] = {}
    counts = {status: 0 for status in contracts.COMPLETENESS_STATUSES}
    detail_status, detail_required_fields, detail_meta = _detail_metadata(raw, connector)
    detail_unavailable_status = (
        detail_status
        if detail_status in ("detail_not_fetched", "detail_not_fetched_due_to_limit",
                             "extraction_failed", "unparseable")
        else ""
    )
    for field in contracts.COMPLETENESS_FIELDS:
        issue = field_issues.get(field)
        if issue:
            status_value = issue["status"]
            provenance = "unavailable"
            detail = issue.get("detail", "")
        elif _nonempty_logical(value_by_field.get(field)):
            status_value = "available"
            provenance = provenance_map.get(field, "direct")
            detail = ""
        else:
            provenance = "unavailable"
            detail = ""
            if detail_unavailable_status and field in detail_required_fields:
                # Detail data was never fetched (or the detail attempt failed);
                # it must not be reported as absent from the site.
                status_value = detail_unavailable_status
                if detail_unavailable_status == "extraction_failed":
                    detail = str(detail_meta.get("error") or "")[:300]
            elif always_fields and field in always_fields:
                status_value = "extraction_failed"
            else:
                # The source can publish this field, but this item genuinely
                # does not contain it -> not published for this item.
                status_value = "site_lacks_data"
        counts[status_value] = counts.get(status_value, 0) + 1
        completeness_fields[field] = {
            "status": status_value,
            "provenance": provenance,
            **({"detail": detail} if detail else {}),
        }

    normalized["provenance"] = provenance_map
    normalized["completeness"] = {
        "fields": completeness_fields,
        "counts": counts,
        "score": round(counts["available"] / max(1, len(contracts.COMPLETENESS_FIELDS)), 3),
    }
    normalized["field_issues"] = field_issues

    # Content fingerprint for change detection / raw lifecycle.
    normalized["content_hash"] = parsing.make_content_hash({
        "source": source,
        "external_id": source_project_id,
        "title": title,
        "description": description,
        "budget_min": normalized["budget_min"],
        "budget_max": normalized["budget_max"],
        "price_type": normalized["price_type"],
        "skills": source_skills,
        "proposal_count": proposal_count,
        "deadline": deadline,
        "status": status,
        "features": features,
    })
    return normalized


def render_price_legacy(item: dict[str, Any]) -> dict[str, Any]:
    """Convert canonical IRR prices to legacy Toman display columns.

    This is the only place where Rial -> Toman display conversion happens for
    persistence/API compatibility. The canonical IRR values remain untouched.
    """
    price_type = item.get("price_type") or "unknown"
    low_irr = item.get("budget_min")
    high_irr = item.get("budget_max")
    low_toman = int(low_irr) // 10 if isinstance(low_irr, (int, float)) else None
    high_toman = int(high_irr) // 10 if isinstance(high_irr, (int, float)) else None

    if price_type == "free":
        return {"budget_min": 0, "budget_max": 0, "budget_type": "fixed", "budget": "رایگان"}
    if price_type == "negotiable":
        return {"budget_min": None, "budget_max": None, "budget_type": "unknown", "budget": "بودجه توافقی"}
    if price_type == "auction":
        return {"budget_min": low_toman, "budget_max": high_toman, "budget_type": "unknown", "budget": "حراج"}
    if low_toman is None and high_toman is None:
        return {"budget_min": None, "budget_max": None, "budget_type": "unknown", "budget": "نامشخص"}
    if low_toman is not None and high_toman is not None and low_toman == high_toman:
        legacy_type = "fixed"
        reference = high_toman
    elif low_toman is not None and high_toman is not None:
        legacy_type = "range"
        reference = high_toman
    elif high_toman is not None:
        legacy_type = "max_only"
        reference = high_toman
    else:
        legacy_type = "min_only"
        reference = low_toman
    text = common.format_toman(reference)
    if price_type == "hourly":
        text = f"{text} در ساعت"
    return {"budget_min": low_toman, "budget_max": high_toman, "budget_type": legacy_type, "budget": text}


def serialize_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


__all__ = ["normalize_record", "render_price_legacy", "serialize_json"]
