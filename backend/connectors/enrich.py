"""Bounded, polite detail-page enrichment shared by listing-based connectors.

Every detail request is isolated: a failed detail page keeps the listing item,
records the failure as an extraction issue for detail-only fields, and never
aborts the run.

Detail metadata (``_detail``) is deterministic and stored with the raw item so
the raw store can tell whether a detail page was fetched, skipped due to the
run limit, or failed, and can identify projects eligible for a later backfill.
The full raw detail response is preserved separately under ``raw_data``.
"""

from __future__ import annotations

import asyncio
import inspect
import sys
from typing import Any, Awaitable, Callable

from . import _common as common, contracts, parsing

DETAIL_REQUIRED_FIELDS_DEFAULT: tuple[str, ...] = ()

_DETAIL_STATUS_ALIASES = dict(contracts.DETAIL_STATUS_ALIASES)


def canonical_detail_status(status: str | None) -> str:
    raw = str(status or "").strip()
    return contracts.canonical_detail_status(raw, default=raw)


def detail_parser_for(parse_detail) -> str:
    """Parser name/version recorded for a detail parser, if declared."""
    module = sys.modules.get(getattr(parse_detail, "__module__", ""))
    parser = getattr(module, "DETAIL_PARSER", "") if module is not None else ""
    return str(parser or getattr(parse_detail, "__name__", "") or "")


def _safe_detail_url(detail_url, item: dict[str, Any]) -> str:
    try:
        value = detail_url(item)
        return str(value or "").strip()
    except Exception:  # noqa: BLE001 - metadata must never break a run
        return ""


def mark_detail(
    item: dict[str, Any],
    status: str,
    *,
    url: str = "",
    required_fields: tuple[str, ...] = DETAIL_REQUIRED_FIELDS_DEFAULT,
    parser: str = "",
    error: str = "",
) -> None:
    """Attach deterministic detail state to a raw connector item."""
    status_value = canonical_detail_status(status)
    meta: dict[str, Any] = {
        "status": status_value,
        "url": str(url or ""),
        "required_fields": [str(f) for f in required_fields],
    }
    if parser:
        meta["parser"] = str(parser)
    if error:
        meta["error"] = str(error)[:300]
    item["_detail"] = meta


def reset_detail_issues(item: dict[str, Any], required_fields: tuple[str, ...] = ()) -> None:
    """Clear only transient detail-attempt failures before a retry.

    Raw payload/history rows are never mutated in storage; this prepares the
    in-memory retry copy so stale failure markers do not survive a successful
    later detail fetch.
    """
    issues = item.get("_issues")
    if isinstance(issues, dict):
        for field in list(issues):
            issue = issues.get(field)
            if not isinstance(issue, dict):
                continue
            detail = str(issue.get("detail") or "")
            is_detail_failure = (
                issue.get("source") == "detail_fetch"
                or detail.startswith("detail fetch failed")
                or detail.startswith("detail page could not be interpreted")
            )
            if is_detail_failure and (not required_fields or field in required_fields):
                issues.pop(field, None)
        if not issues:
            item.pop("_issues", None)
    source_fields = item.get("source_fields")
    if isinstance(source_fields, dict):
        source_fields.pop("detail_error", None)
    raw_data = item.get("raw_data")
    if isinstance(raw_data, dict):
        for key in ("detail_response_text", "detail_url", "detail_parser"):
            raw_data.pop(key, None)


def merge_detail(item: dict[str, Any], detail: dict[str, Any] | None) -> None:
    if not isinstance(detail, dict):
        return
    for key, value in detail.items():
        if key in ("source", "url", "source_project_id", "_detail"):
            continue
        if key == "description":
            if value and len(str(value)) > len(str(item.get("description") or "")):
                item["description"] = value
            continue
        if key == "skills":
            existing = list(item.get("skills") or [])
            merged = list(dict.fromkeys([*existing, *(value or [])]))
            item["skills"] = merged
            continue
        if key == "features":
            current = list(item.get("features") or [])
            positions = {
                f.get("name"): index
                for index, f in enumerate(current)
                if isinstance(f, dict) and f.get("name")
            }
            for feature in value or []:
                if not isinstance(feature, dict):
                    continue
                name = feature.get("name")
                if name in positions:
                    # The detail page is the authoritative/fresher source for
                    # the same feature (e.g. RGB «۳ روزه» -> «۳ روز مهلت»).
                    current[positions[name]] = feature
                else:
                    if name:
                        positions[name] = len(current)
                    current.append(feature)
            item["features"] = current
            continue
        if key in ("source_fields", "_issues", "raw_data"):
            if isinstance(value, dict):
                target = item.setdefault(key, {})
                for sub_key, sub_value in value.items():
                    if key == "raw_data":
                        target[f"detail_{sub_key}"] = sub_value
                    elif sub_key not in target or target[sub_key] in (None, "", [], {}):
                        target[sub_key] = sub_value
            continue
        if value is not None and value != "" and value != [] and value != {}:
            # Lists (e.g. source_skills) are unioned for robustness.
            if isinstance(value, list) and isinstance(item.get(key), list):
                item[key] = list(dict.fromkeys([*item[key], *value]))
            else:
                item[key] = value


async def enrich_items(
    items: list[dict[str, Any]],
    *,
    client,
    detail_url: Callable[[dict[str, Any]], str],
    parse_detail: Callable[[str, dict[str, Any], str], dict[str, Any] | None],
    max_items: int = 60,
    concurrency: int = 3,
    delay: float = 0.25,
    detail_required_fields: tuple[str, ...] = DETAIL_REQUIRED_FIELDS_DEFAULT,
) -> tuple[list[str], dict[str, int]]:
    notes: list[str] = []
    stats = {
        "detail_fetched": 0, "detail_failed": 0, "detail_unparseable": 0,
        "detail_skipped": 0,
    }
    parser_name = detail_parser_for(parse_detail)
    required_fields = tuple(detail_required_fields or ())
    for item in items:
        reset_detail_issues(item, required_fields)
    targets = items[:max(0, max_items)]
    skipped = items[max(0, max_items):]
    stats["detail_skipped"] = len(skipped)
    # Items beyond the run limit are pending specifically because of the limit;
    # their detail-only fields must not be reported as "site_lacks_data".
    for item in skipped:
        mark_detail(
            item, "detail_not_fetched_due_to_limit",
            url=_safe_detail_url(detail_url, item),
            required_fields=required_fields,
        )
    if not targets:
        return notes, stats

    # A connector normally passes the same FetchSession used for the listing
    # (shared robots cache, host pacing and stats). A raw client is wrapped so
    # detail requests still get robots/retry/rate-limit protection.
    async with common.fetch_session(client, delay=delay) as session:
        semaphore = asyncio.Semaphore(max(1, concurrency))

        async def one(item: dict[str, Any]) -> None:
            async with semaphore:
                url = _safe_detail_url(detail_url, item)
                if not url:
                    stats["detail_skipped"] += 1
                    mark_detail(
                        item, "detail_not_fetched", url="",
                        required_fields=required_fields,
                        error="detail URL is unavailable",
                    )
                    return
                raw_data = item.get("raw_data")
                if not isinstance(raw_data, dict):
                    raw_data = {}
                    item["raw_data"] = raw_data
                response_text: str | None = None
                # Only set this once the detail parser is actually invoked.
                # Fetch failures/robots blocks happen before parsing and must
                # not claim a parser version ran.
                executed_parser = ""
                try:
                    response = await session.get(url)
                    status_code = int(getattr(response, "status_code", 0) or 0)
                    # Preserve the raw received payload even if parsing fails,
                    # so a later parser fix can reprocess it deterministically.
                    if isinstance(getattr(response, "text", None), str):
                        response_text = response.text
                        raw_data["detail_url"] = url
                        raw_data["detail_response_text"] = response_text
                    if status_code != 200:
                        raise RuntimeError(f"HTTP {status_code}")
                    executed_parser = parser_name
                    parsed = parse_detail(response.text, item, url)
                    if inspect.isawaitable(parsed):
                        parsed = await parsed
                    if isinstance(parsed, dict):
                        executed_parser = (
                            str((parsed.get("raw_data") or {}).get("parser") or "")
                            if isinstance(parsed.get("raw_data"), dict) else ""
                        ) or str((parsed.get("source_fields") or {}).get("detail_parser") or "") or parser_name
                    if not isinstance(parsed, dict):
                        # The HTML/API response was fetched and preserved, but
                        # the parser could not interpret it into usable data.
                        stats["detail_unparseable"] += 1
                        if executed_parser:
                            raw_data["detail_parser"] = executed_parser
                        mark_detail(
                            item, "unparseable", url=url,
                            required_fields=required_fields, parser=executed_parser,
                            error="detail parser returned no usable data",
                        )
                        issues = item.setdefault("_issues", {})
                        for field in required_fields:
                            issues.setdefault(field, {
                                "status": "unparseable",
                                "source": "detail_fetch",
                                "detail": "detail page could not be interpreted",
                            })
                        return
                    merge_detail(item, parsed)
                    if executed_parser:
                        raw_data["detail_parser"] = executed_parser
                    mark_detail(
                        item, "available", url=url,
                        required_fields=required_fields, parser=executed_parser,
                    )
                    stats["detail_fetched"] += 1
                except Exception as exc:  # noqa: BLE001 - isolate every detail page
                    stats["detail_failed"] += 1
                    error_text = f"{type(exc).__name__}: {exc}"
                    if executed_parser:
                        raw_data["detail_parser"] = executed_parser
                    mark_detail(
                        item, "extraction_failed", url=url,
                        required_fields=required_fields, parser=executed_parser,
                        error=error_text,
                    )
                    raw_data["detail_url"] = url
                    if response_text is not None:
                        raw_data["detail_response_text"] = response_text
                    issues = item.setdefault("_issues", {})
                    for field in required_fields:
                        issues.setdefault(field, {
                            "status": "extraction_failed",
                            "source": "detail_fetch",
                            "detail": f"detail fetch failed: {type(exc).__name__}",
                        })
                    item.setdefault("source_fields", {})["detail_error"] = error_text[:200]

        await asyncio.gather(*(one(item) for item in targets))
        for stat, value in session.stats.items():
            stats.setdefault(stat, value)
        stats["stop_reason"] = session.stats.get("stop_reason", stats.get("stop_reason", ""))
    if stats["detail_failed"] or stats["detail_unparseable"]:
        affected = stats["detail_failed"] + stats["detail_unparseable"]
        notes.append(f"جزئیات {affected} پروژه دریافت/تفسیر نشد؛ فیلدهای لیست حفظ شد.")
    return notes, stats
