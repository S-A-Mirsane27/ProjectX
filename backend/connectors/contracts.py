"""Shared connector contract constants.

The connector pipeline is deliberately staged:

    fetch -> raw storage -> source parser -> normalizer -> skill enrichment
          -> features -> validation -> deduplication -> persistence

Every connector emits raw items in source units (Toman amounts, source text,
raw payload). The shared normalizer produces the canonical representation and
persistence writes both canonical and legacy display columns.
"""

from __future__ import annotations

PRICE_TYPES = ("fixed", "range", "negotiable", "auction", "hourly", "free", "unknown")
PRICE_UNITS = ("project", "hour", "day", "month", "unknown")
CURRENCIES = ("IRR", "IRT")

STATUS_VALUES = ("open", "closed", "paused", "unknown")
PROVENANCE_VALUES = ("direct", "extracted", "inferred", "unavailable")
# Canonical completeness statuses (Phase 2). ``available`` means the field was
# successfully extracted from public source data. Detail-dependent fields that
# are absent must distinguish "not fetched yet" from "site genuinely omits it".
COMPLETENESS_STATUSES = (
    "available",
    "site_lacks_data",
    "detail_not_fetched",
    "detail_not_fetched_due_to_limit",
    "extraction_failed",
    "unparseable",
)
# Earlier versions stored these names; accepted for backward compatibility
# when validating rows/raw payloads produced by older parsers.
LEGACY_COMPLETENESS_STATUSES = (
    "present",
    "extraction_failure",
    "uninterpretable",
)
ALL_COMPLETENESS_STATUSES = COMPLETENESS_STATUSES + LEGACY_COMPLETENESS_STATUSES

DETAIL_STATUSES = (
    "available",
    "detail_not_fetched",
    "detail_not_fetched_due_to_limit",
    "extraction_failed",
    "unparseable",
)

# Pending detail states identify opportunities eligible for detail backfill.
DETAIL_PENDING_STATUSES = (
    "detail_not_fetched",
    "detail_not_fetched_due_to_limit",
    "extraction_failed",
)

# Earlier contract names map to the Phase 2 canonical names when reading raw
# items or stored completeness metadata produced by older code.
COMPLETENESS_STATUS_ALIASES = {
    "present": "available",
    "extraction_failure": "extraction_failed",
    "uninterpretable": "unparseable",
}

DETAIL_STATUS_ALIASES = {
    "present": "available",
    "fetched": "available",
    "extraction_failure": "extraction_failed",
    "failed": "extraction_failed",
    "error": "extraction_failed",
    "uninterpretable": "unparseable",
}


def canonical_completeness_status(value: object, *, default: str = "") -> str:
    """Map a legacy/canonical status to its Phase 2 canonical name."""
    text = str(value or "").strip()
    text = COMPLETENESS_STATUS_ALIASES.get(text, text)
    return text if text in COMPLETENESS_STATUSES else default


def canonical_detail_status(value: object, *, default: str = "") -> str:
    """Map a detail metadata status to its canonical Phase 2 name."""
    text = str(value or "").strip()
    text = DETAIL_STATUS_ALIASES.get(text, text)
    return text if text in DETAIL_STATUSES else default


def legacy_detail_status(raw_item: dict) -> str:
    """Infer detail state for pre-Phase-2 raw items that lack ``_detail``.

    Phase 1 connectors recorded successful detail parses in
    ``source_fields.detail_parser`` / ``detail_url`` and failures in
    ``source_fields.detail_error`` or detail-fetch ``_issues``. An empty result
    means there is no evidence either way; a detail-capable connector can treat
    that as "not fetched yet" without ever assuming the site lacks the data.
    """
    raw = raw_item if isinstance(raw_item, dict) else {}
    source_fields = raw.get("source_fields") if isinstance(raw.get("source_fields"), dict) else {}
    raw_data = raw.get("raw_data") if isinstance(raw.get("raw_data"), dict) else {}
    issues = raw.get("_issues") if isinstance(raw.get("_issues"), dict) else {}
    if source_fields.get("detail_error") or raw_data.get("detail_error"):
        return "extraction_failed"
    for issue in issues.values():
        if not isinstance(issue, dict):
            continue
        detail = str(issue.get("detail") or "")
        if issue.get("source") == "detail_fetch" or detail.startswith("detail fetch failed"):
            return "extraction_failed"
        if detail.startswith("detail page could not be interpreted"):
            return "unparseable"
    if source_fields.get("detail_parser") or raw_data.get("detail_parser"):
        return "available"
    if (source_fields.get("detail_url") or raw_data.get("detail_url")
            or raw_data.get("detail_response_text") is not None):
        return "extraction_failed"
    return ""


def canonicalize_completeness(completeness: dict) -> dict:
    """Return a canonical copy of stored completeness metadata.

    Legacy Phase 1 statuses (``present``, ``extraction_failure``,
    ``uninterpretable``) and their counts are mapped to the Phase 2 taxonomy
    without modifying the underlying stored JSON.
    """
    if not isinstance(completeness, dict) or not isinstance(completeness.get("fields"), dict):
        return completeness
    fields: dict[str, dict] = {}
    counts = {status: 0 for status in COMPLETENESS_STATUSES}
    for field, entry in completeness["fields"].items():
        item = dict(entry) if isinstance(entry, dict) else {"status": entry}
        status = canonical_completeness_status(item.get("status"))
        if status:
            item["status"] = status
            counts[status] += 1
        fields[field] = item
    total = len(fields) or 1
    return {
        "fields": fields,
        "counts": counts,
        "score": round(counts["available"] / total, 3),
    }

FEATURE_TYPES = (
    "string", "integer", "float", "boolean", "date", "datetime",
    "enum", "json", "url",
)
FEATURE_VALIDITIES = ("valid", "unvalidated", "invalid", "unavailable", "uninterpretable")

# Standard normalized fields (the first block is required for every item).
REQUIRED_FIELDS = (
    "source", "external_id", "title", "url",
)
STANDARD_FIELDS = (
    "id", "source", "external_id", "source_project_id", "title", "description",
    "url", "category", "source_category", "skills", "source_skills",
    "price_type", "budget_min", "budget_max", "currency", "price_unit", "price_raw",
    "status", "posted_at", "source_updated_at", "collected_at",
    "proposal_count", "proposals_count", "deadline", "duration", "duration_days",
    "experience_level", "work_mode", "employment_type", "location", "team_size",
    "employer_rating", "employer_history", "portfolio_required", "long_term",
)
OPTIONAL_FIELDS = (
    "proposal_count", "proposals_count", "deadline", "duration", "duration_days",
    "experience_level", "work_mode", "employment_type", "location", "team_size",
    "employer_rating", "employer_history", "portfolio_required", "long_term",
)
# Fields tracked in the completeness report. IDs/URLs/source metadata are
# always expected; the rest are the user-facing optional information fields.
COMPLETENESS_FIELDS = (
    "title", "description", "url", "category", "skills", "price", "status",
    "posted_at", "source_updated_at", "proposal_count", "deadline", "duration",
    "experience_level", "work_mode", "employment_type", "location", "team_size",
    "employer_rating", "employer_history", "portfolio_required", "long_term",
)

# Mapping between completeness report keys and normalized item keys.
COMPLETENESS_ITEM_KEYS = {
    "price": "price_known",
    "proposal_count": "proposal_count",
    "posted_at": "posted_at",
}

RAW_PARSER_CONTRACT = "raw_connector_item_v1"
NORMALIZED_SCHEMA_VERSION = "normalized_opportunity_v1"
