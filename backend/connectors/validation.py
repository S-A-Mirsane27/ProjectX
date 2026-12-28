"""Validation of normalized opportunity records.

Validation is pure and never raises. It reports blocking errors (the record
must not be persisted as a valid opportunity) separately from warnings.
Raw values are preserved by the pipeline before validation so a rejected record
can always be reprocessed after a parser fix.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlparse

from . import contracts

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_DATETIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?(Z|[+-]\d{2}:\d{2})?$")


def _valid_date(value: Any, *, datetime_required: bool = False) -> bool:
    if not isinstance(value, str) or not value:
        return False
    if datetime_required:
        if not _ISO_DATETIME_RE.match(value):
            return False
    elif not (_ISO_DATE_RE.match(value) or _ISO_DATETIME_RE.match(value)):
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
        return True
    except ValueError:
        return False


def validate_record(item: dict[str, Any]) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(item, dict):
        return {"valid": False, "errors": ["record is not a dict"], "warnings": []}

    for key in contracts.REQUIRED_FIELDS:
        if not str(item.get(key) or "").strip():
            errors.append(f"missing required field: {key}")

    url = str(item.get("url") or "")
    if url:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            errors.append("url must be an absolute http(s) URL")

    # Price invariants (canonical currency is IRR).
    price_type = item.get("price_type")
    if price_type not in contracts.PRICE_TYPES:
        errors.append(f"invalid price_type: {price_type!r}")
    if item.get("currency") != "IRR":
        errors.append("canonical currency must be IRR")
    if item.get("price_unit") not in contracts.PRICE_UNITS:
        errors.append(f"invalid price_unit: {item.get('price_unit')!r}")
    low, high = item.get("budget_min"), item.get("budget_max")
    for label, value in (("budget_min", low), ("budget_max", high)):
        if value is not None and (not isinstance(value, int) or isinstance(value, bool) or value < 0):
            errors.append(f"{label} must be a non-negative integer IRR amount or null")
    if isinstance(low, int) and isinstance(high, int) and low > high:
        errors.append("budget_min exceeds budget_max")
    if price_type == "unknown" and (low is not None or high is not None):
        errors.append("unknown price must not carry numeric bounds")
    if price_type in ("fixed", "range", "hourly") and low is None and high is None:
        errors.append(f"price_type {price_type} requires at least one numeric bound")
    if price_type == "free" and (low not in (0, None) or high not in (0, None)):
        errors.append("free price must not carry a positive amount")
    if price_type == "hourly" and item.get("price_unit") not in ("hour", "unknown"):
        warnings.append("hourly price_unit is not 'hour'")

    if item.get("status") not in contracts.STATUS_VALUES:
        errors.append(f"invalid status: {item.get('status')!r}")

    for field in ("posted_at", "source_updated_at", "collected_at", "deadline"):
        value = item.get(field)
        if value in (None, ""):
            continue
        required_dt = field == "collected_at"
        if not _valid_date(value, datetime_required=required_dt):
            errors.append(f"{field} is not a valid ISO date/datetime: {value!r}")

    posted_at = item.get("posted_at")
    if _valid_date(posted_at):
        try:
            posted = datetime.fromisoformat(str(posted_at).replace("Z", "+00:00"))
            if posted.tzinfo is None:
                posted = posted.replace(tzinfo=timezone.utc)
            if posted > datetime.now(timezone.utc) + timedelta(days=2):
                warnings.append("posted_at is in the future")
        except ValueError:
            pass

    if not isinstance(item.get("skills"), list):
        errors.append("skills must be a list")
    if not isinstance(item.get("skills_meta"), list):
        errors.append("skills_meta must be a list")
    known_meta_required = (
        "canonical_skill_id", "canonical_name", "source_skill_name",
        "parent_technology", "detection_method", "confidence",
    )
    for meta in item.get("skills_meta") or []:
        if not isinstance(meta, dict):
            errors.append("skills_meta entry is not an object")
            continue
        for key in known_meta_required:
            if key not in meta:
                errors.append(f"skills_meta entry missing {key}")
                break
        if meta.get("source") == "inferred" and not meta.get("detection_method"):
            errors.append("inferred skill missing detection_method")
        if (meta.get("source") != "tag" and meta.get("is_known")
                and meta.get("evidence") and meta.get("evidence") not in (
                    str(item.get("title") or ""), str(item.get("description") or "")[:1500],
                ) and meta.get("method") not in ("source_tag_alias", "framework_implies_parent_technology")):
            warnings.append("skill evidence not found verbatim in source text")

    # Features contract.
    features = item.get("features")
    if not isinstance(features, list):
        errors.append("features must be a list")
    else:
        for feature in features:
            if not isinstance(feature, dict):
                errors.append("feature entry is not an object")
                continue
            missing = [k for k in ("name", "type", "source", "value", "extraction_method", "validity")
                       if k not in feature]
            if missing:
                errors.append(f"feature missing keys: {', '.join(missing)}")
            if feature.get("validity") not in contracts.FEATURE_VALIDITIES:
                errors.append(f"invalid feature validity: {feature.get('validity')!r}")

    # Provenance + completeness contract.
    provenance = item.get("provenance")
    if not isinstance(provenance, dict):
        errors.append("provenance must be an object")
    else:
        for field, value in provenance.items():
            if value not in contracts.PROVENANCE_VALUES:
                errors.append(f"invalid provenance for {field}: {value!r}")
    completeness = item.get("completeness")
    if not isinstance(completeness, dict) or not isinstance(completeness.get("fields"), dict):
        errors.append("completeness.fields must be an object")
    else:
        counts = {status: 0 for status in contracts.COMPLETENESS_STATUSES}
        canonical_fields: dict[str, str] = {}
        for field, entry in completeness["fields"].items():
            raw_status = (entry or {}).get("status")
            status_value = contracts.canonical_completeness_status(raw_status)
            if not status_value:
                errors.append(f"invalid completeness status for {field}: {raw_status!r}")
            else:
                canonical_fields[field] = status_value
                counts[status_value] += 1
            prov = (entry or {}).get("provenance")
            if prov not in contracts.PROVENANCE_VALUES:
                errors.append(f"invalid completeness provenance for {field}: {prov!r}")
        declared = completeness.get("counts") or {}
        if not isinstance(declared, dict):
            errors.append("completeness.counts must be an object")
            declared = {}
        # Accept canonical counts and legacy Phase 1 keys/aliases when reading
        # already-stored completeness metadata; new normalized records always
        # emit the canonical six statuses.
        legacy_by_canonical: dict[str, list[str]] = {}
        for legacy, canonical in contracts.COMPLETENESS_STATUS_ALIASES.items():
            legacy_by_canonical.setdefault(canonical, []).append(legacy)
        for status_value, count in counts.items():
            if status_value in declared:
                actual = declared[status_value]
            else:
                alias_key = next(
                    (key for key in legacy_by_canonical.get(status_value, []) if key in declared),
                    None,
                )
                actual = declared[alias_key] if alias_key is not None else 0
            if actual != count:
                errors.append(f"completeness counts mismatch for {status_value}")
        available = counts["available"]
        if available == 0 and not any(
            f in ("title", "url") and canonical_fields.get(f) == "available"
            for f in completeness["fields"]
        ):
            errors.append("completeness has no available fields")

    status = "valid" if not errors else "invalid"
    return {"valid": not errors, "status": status, "errors": errors, "warnings": warnings}
