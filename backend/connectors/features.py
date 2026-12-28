"""Site-specific feature contract, preservation and validation.

Each feature is a self-describing record:

    {name, type, source, value, extraction_method, validity}

Unknown/ambiguous site data may be kept in ``raw_data`` or as a feature with
validity ``unvalidated``/``invalid``/``uninterpretable``. Only ``valid``
features are safe for automatic display; callers must use
``displayable_features`` (or check ``validity == "valid"``).
"""

from __future__ import annotations

import json
from typing import Any, Iterable

from . import contracts, parsing

FEATURE_REQUIRED_KEYS = ("name", "type", "source", "value", "extraction_method", "validity")


def make_feature(name: str, value: Any, *, source: str, extraction_method: str,
                 ftype: str = "string", validity: str | None = None) -> dict[str, Any]:
    """Build a feature record without guessing missing values."""
    if validity is None:
        validity = "unavailable" if value is None else "valid"
    return {
        "name": str(name or "").strip(),
        "type": ftype if ftype in contracts.FEATURE_TYPES else "string",
        "source": str(source or "").strip(),
        "value": value,
        "extraction_method": str(extraction_method or "unknown").strip(),
        "validity": validity,
    }


def raw_feature(name: str, raw_value: Any, *, source: str, extraction_method: str,
                validity: str = "unvalidated", ftype: str = "string") -> dict[str, Any]:
    """Preserve a site-specific value that is not validated for display."""
    feature = make_feature(name, raw_value, source=source, extraction_method=extraction_method,
                           ftype=ftype, validity=validity)
    feature["raw_value"] = raw_value
    return feature


def _coerce(value: Any, ftype: str) -> tuple[bool, Any]:
    if ftype == "string":
        return (isinstance(value, str) and value.strip() != ""), str(value).strip() if value is not None else None
    if ftype == "integer":
        parsed = parsing.to_int_or_none(value)
        return parsed is not None, parsed
    if ftype == "float":
        parsed = parsing.to_float_or_none(value)
        return parsed is not None, parsed
    if ftype == "boolean":
        if isinstance(value, bool):
            return True, value
        norm = str(value or "").strip().casefold()
        if norm in ("true", "1", "yes", "بله", "دارد", "فعال"):
            return True, True
        if norm in ("false", "0", "no", "خیر", "ندارد", "غیرفعال"):
            return True, False
        return False, value
    if ftype == "date":
        iso = parsing.normalize_iso_date(value)
        return (bool(iso) and len(iso) == 10), iso
    if ftype == "datetime":
        iso = parsing.normalize_iso_date(value)
        return (bool(iso) and "T" in iso), iso
    if ftype == "url":
        text = str(value or "").strip()
        return text.startswith(("http://", "https://")), text
    if ftype == "enum":
        return (isinstance(value, str) and value.strip() != ""), str(value).strip() if value is not None else None
    if ftype == "json":
        try:
            json.dumps(value, ensure_ascii=False)
            return value is not None, value
        except (TypeError, ValueError):
            return False, value
    return False, value


def validate_feature(feature: dict[str, Any]) -> dict[str, Any]:
    """Return a validated copy of one feature record. Never raises."""
    if not isinstance(feature, dict):
        return make_feature("unknown", feature, source="unknown",
                            extraction_method="invalid_record", validity="invalid")
    item = dict(feature)
    item["name"] = str(item.get("name") or "").strip()
    item["type"] = item.get("type") if item.get("type") in contracts.FEATURE_TYPES else "string"
    item["source"] = str(item.get("source") or "").strip()
    item["extraction_method"] = str(item.get("extraction_method") or "unknown").strip()
    validity = item.get("validity")
    if validity not in contracts.FEATURE_VALIDITIES:
        validity = "unvalidated"
    if not item["name"]:
        validity = "invalid"
    item["validity"] = validity

    # Already-marked unavailable/invalid/uninterpretable records keep their raw
    # value for audit; validation never promotes them to displayable.
    if validity in ("invalid", "unavailable", "uninterpretable"):
        if validity in ("invalid", "uninterpretable") and "raw_value" not in item:
            item["raw_value"] = item.get("value")
        return {key: item[key] for key in FEATURE_REQUIRED_KEYS} | (
            {"raw_value": item["raw_value"]} if "raw_value" in item else {}
        )

    value = item.get("value")
    if value is None or (isinstance(value, str) and not value.strip()):
        item["validity"] = "unavailable"
        item["value"] = None
        return {key: item[key] for key in FEATURE_REQUIRED_KEYS}

    ok, coerced = _coerce(value, item["type"])
    if not ok:
        item["validity"] = "invalid"
        item.setdefault("raw_value", value)
    else:
        item["value"] = coerced
    return {key: item[key] for key in FEATURE_REQUIRED_KEYS} | (
        {"raw_value": item["raw_value"]} if "raw_value" in item else {}
    )


def validate_features(features: Iterable[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Validate a feature list, preserving order and every raw record."""
    out: list[dict[str, Any]] = []
    for feature in features or []:
        out.append(validate_feature(feature))
    return out


def displayable_features(features: Iterable[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Only validated features may be shown automatically."""
    return [f for f in validate_features(features) if f.get("validity") == "valid"]


def feature_map(features: Iterable[dict[str, Any]] | None, *, valid_only: bool = True) -> dict[str, Any]:
    mapped: dict[str, Any] = {}
    for feature in features or []:
        if valid_only and feature.get("validity") != "valid":
            continue
        name = feature.get("name")
        if name:
            mapped[name] = feature.get("value")
    return mapped
