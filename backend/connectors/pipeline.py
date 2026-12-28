"""Connector registry and staged pipeline.

Stages (enforced by :func:`process_items`):

    fetch -> raw storage -> source parser (in connector) -> normalizer
          -> skill enrichment (inside normalizer) -> feature extraction /
             validation -> deduplication -> persistence

Every connector's ``fetch_projects`` returns raw source-level items in source
units and an error/notes string. Everything after that is shared here.
Failures are isolated per source, per raw item and per detail page.
"""

from __future__ import annotations

import asyncio
import importlib
import sqlite3
import threading
import time
from typing import Any

from . import contracts, dedup, enrich, lease, normalizer, parsing, persistence, validation

# ---------------------------------------------------------------------------
# Source registry. ``implemented`` sources have a working public connector;
# the other discovered sources are recorded with their status and reason so
# the registry documents why they are not scraped.
# ---------------------------------------------------------------------------

SPECS: dict[str, dict[str, Any]] = {
    "ponisha": {
        "display_name": "پونیشا", "base_url": "https://ponisha.ir/search/projects",
        "module": "connector_ponisha", "implemented": True, "default_enabled": True,
        "status": "implemented", "default_max_pages": 15,
        "robots_policy": "robots.txt allows public listing/detail pages; ?page=N allowed.",
        "notes": "Legacy connector wrapped by the shared pipeline; JSON search payload with HTML fallback.",
        "public_fields": ["title", "description", "url", "skills", "price", "posted_at", "proposal_count", "deadline"],
        "always_public_fields": ["title", "url"],
    },
    "karlancer": {
        "display_name": "کارلنسر", "base_url": "https://www.karlancer.com/search",
        "module": "connector_karlancer", "implemented": True, "default_enabled": True,
        "status": "implemented", "default_max_pages": 5,
        "robots_policy": "robots.txt allows /search and ?page=N; ?q=* is disallowed and never used.",
        "notes": "Legacy connector wrapped by the shared pipeline; proposals are not public for this site.",
        "public_fields": ["title", "description", "url", "skills", "price"],
        "always_public_fields": ["title", "url"],
    },
    "parscoders": {
        "display_name": "پارس کدرز", "base_url": "https://parscoders.com/project",
        "module": "connector_parscoders", "implemented": True, "default_enabled": True,
        "status": "implemented", "default_max_pages": 1,
        "robots_policy": "robots.txt has Disallow: *?* -> only canonical /project is requested; pagination capped at 1 page.",
        "notes": "Legacy connector wrapped by the shared pipeline; list rows both .com and .de mirrors (only .com used).",
        "public_fields": ["title", "description", "url", "skills", "price", "proposal_count"],
        "always_public_fields": ["title", "url"],
    },
    "rgb": {
        "display_name": "RGB", "base_url": "https://rgb.ir/projects/",
        "module": "connector_rgb", "implemented": True, "default_enabled": True,
        "status": "implemented", "default_max_pages": 7,
        "robots_policy": "/projects/ and /projects/page/N/ allowed; /projects/?* disallowed -> path pagination only.",
        "notes": "Listing cards carry Toman budget attributes and skills; detail pages add full description. Relative «مهلت» is kept as a feature, not an invented deadline.",
        "public_fields": ["title", "description", "url", "category", "skills", "price", "proposal_count"],
        "always_public_fields": ["title", "url"],
    },
    "lancerify": {
        "display_name": "لنسریفای", "base_url": "https://lancerify.com/search-projects",
        "module": "connector_lancerify", "implemented": True, "default_enabled": True,
        "status": "implemented", "default_max_pages": 10,
        "robots_policy": "/search-projects and /project/* explicitly allowed; Identity/Dashboard disallowed and not used.",
        "notes": "Listing cards + detail pages (full description, Jalali deadline, experience level, contract type).",
        "public_fields": ["title", "description", "url", "category", "skills", "price", "status", "proposal_count", "deadline", "duration", "experience_level", "employment_type"],
        "always_public_fields": ["title", "url"],
    },
    "termit": {
        "display_name": "ترمیت", "base_url": "https://termit.ir/projects",
        "module": "connector_termit", "implemented": True, "default_enabled": True,
        "status": "implemented", "default_max_pages": 20,
        "robots_policy": "Public /projects pages allowed; api/dashboard/proposals disallowed and not used.",
        "notes": "Listing cards + detail pages with JobPosting JSON-LD. JSON-LD unitText=HOUR conflicts with visible project budget and is preserved only as an unvalidated feature.",
        "public_fields": ["title", "description", "url", "category", "skills", "price", "status", "posted_at", "proposal_count", "deadline", "experience_level", "employment_type", "work_mode"],
        "always_public_fields": ["title", "url"],
    },
    "karkon": {
        "display_name": "کار کن", "base_url": "https://karkon.me/projects",
        "module": "connector_karkon", "implemented": True, "default_enabled": True,
        "status": "implemented", "default_max_pages": 1,
        "robots_policy": "robots.txt Disallow: /*?* -> only canonical /projects and /projects/{slug}; no query pagination.",
        "notes": "Listing cards + detail pages. Relative «ثبت‌شده ... پیش» gives age_days only; no absolute posted date is fabricated.",
        "public_fields": ["title", "description", "url", "skills", "price", "proposal_count", "duration", "experience_level"],
        "always_public_fields": ["title", "url"],
    },
    "dorlancer": {
        "display_name": "دورلنسر", "base_url": "https://dorlancer.ir/project",
        "module": "connector_dorlancer", "implemented": True, "default_enabled": True,
        "status": "implemented", "default_max_pages": 1,
        "robots_policy": "dorlancer.ir and api.dorlancer.ir robots.txt allow public paths; public JSON API used without auth.",
        "notes": "Public API /api/projects/latest + /api/projects/{id}; budget fields are null on the public API so price stays unknown. API pagination parameters are ignored by the server, so one listing request is made.",
        "public_fields": ["title", "description", "url", "category", "skills", "price", "status", "posted_at", "source_updated_at", "proposal_count", "deadline", "duration", "work_mode", "location", "team_size", "long_term"],
        "always_public_fields": ["title", "url"],
    },
    # Discovered but not implemented (documented status; no fetch code).
    "parsfl": {
        "display_name": "ParsFL", "base_url": "https://parsfl.com/", "implemented": False,
        "status": "duplicate", "notes": "Redirects to Lancerify (same marketplace); covered by the lancerify connector.",
    },
    "freelanceprj": {
        "display_name": "Freelanceprj", "base_url": "https://freelanceprj.com/", "implemented": False,
        "status": "inactive", "notes": "Account/site suspended notice; no active public projects.",
    },
    "teamlancer": {
        "display_name": "Teamlancer", "base_url": "https://teamlancer.com/", "implemented": False,
        "status": "blocked", "notes": "Public site returns HTTP 503 (no available server) from this environment.",
    },
    "progetto": {
        "display_name": "Progetto", "base_url": "https://progetto.ir/", "implemented": False,
        "status": "blocked", "notes": "Landing/login only; /projects is 404 and protected flows use Cloudflare Turnstile. Not bypassed.",
    },
    "seemerce": {
        "display_name": "Seemerce", "base_url": "https://seemerce.com/", "implemented": False,
        "status": "conditional", "notes": "Public /projects pages currently show only freelancer cards; zero buyer project cards observed, so not implemented.",
    },
    "anjammidam": {
        "display_name": "Anjammidam", "base_url": "https://anjammidam.com/", "implemented": False,
        "status": "excluded", "notes": "Service/gig marketplace («انجام میدم») without buyer project listings.",
    },
    "telegram_channels": {
        "display_name": "کانال‌های تلگرام", "base_url": "https://t.me/", "implemented": False,
        "status": "blocked", "notes": "Public preview t.me/s/ timed out from this environment; no reliable public source sample.",
    },
}

CONNECTOR_KEYS = tuple(key for key, spec in SPECS.items() if spec.get("implemented"))

_fetch_cache: dict[str, Any] = {}
_detail_hooks_cache: dict[str, Any] = {}


def get_fetch(key: str):
    if key not in _fetch_cache:
        spec = SPECS.get(key)
        if not spec or not spec.get("implemented"):
            raise KeyError(key)
        module = importlib.import_module(f"{__package__}.{spec['module']}")
        _fetch_cache[key] = module.fetch_projects
    return _fetch_cache[key]


def _get_detail_hooks(key: str):
    """Return shared detail hooks for a connector, or None if unsupported.

    A connector opts in by exposing ``parse_detail`` (shared signature),
    ``DETAIL_LIMIT`` and optionally ``DETAIL_REQUIRED_FIELDS`` / ``detail_url``.
    """
    if key in _detail_hooks_cache:
        return _detail_hooks_cache[key]
    spec = SPECS.get(key)
    if not spec or not spec.get("implemented"):
        return None
    module = importlib.import_module(f"{__package__}.{spec['module']}")
    parse_detail = getattr(module, "parse_detail", None)
    if not callable(parse_detail) or not hasattr(module, "DETAIL_LIMIT"):
        return None
    hooks = {
        "parse_detail": parse_detail,
        "detail_url": getattr(module, "detail_url", None) or (lambda item: str(item.get("url") or "")),
        "required_fields": tuple(getattr(module, "DETAIL_REQUIRED_FIELDS", ()) or ()),
        "detail_limit": max(0, int(getattr(module, "DETAIL_LIMIT", 0) or 0)),
        "parser": str(getattr(module, "DETAIL_PARSER", "") or ""),
    }
    _detail_hooks_cache[key] = hooks
    return hooks


MAX_RUN_LIMIT = 1000
MAX_RUN_DAYS = 365


def _coerce_positive_int(name: str, value: Any, *, allow_zero: bool = False) -> int:
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{name} must be an integer")
    if isinstance(value, float) and not value.is_integer():
        raise ValueError(f"{name} must be an integer")
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be an integer") from None
    if parsed < (0 if allow_zero else 1):
        raise ValueError(f"{name} is out of range")
    return parsed


def validate_parameter_bounds(
    limit: Any = 250,
    max_days: Any = 21,
    max_pages: Any = None,
    detail_limit: Any = None,
) -> dict[str, int | None]:
    """Validate common manual/scheduler run parameter ranges."""
    normalized_limit = _coerce_positive_int("limit", limit)
    if normalized_limit > MAX_RUN_LIMIT:
        raise ValueError(f"limit must be <= {MAX_RUN_LIMIT}")
    normalized_days = _coerce_positive_int("max_days", max_days)
    if normalized_days > MAX_RUN_DAYS:
        raise ValueError(f"max_days must be <= {MAX_RUN_DAYS}")
    normalized_pages = None
    if max_pages is not None:
        normalized_pages = _coerce_positive_int("max_pages", max_pages)
    normalized_detail = None
    if detail_limit is not None:
        normalized_detail = _coerce_positive_int("detail_limit", detail_limit, allow_zero=True)
    return {
        "limit": normalized_limit,
        "max_days": normalized_days,
        "max_pages": normalized_pages,
        "detail_limit": normalized_detail,
    }


def normalize_run_parameters(
    source: str,
    *,
    limit: Any = 250,
    max_days: Any = 21,
    max_pages: Any = None,
    detail_limit: Any = None,
) -> dict[str, int | None]:
    """Validate parameters and enforce each connector's real caps.

    ``max_pages=None`` means the connector registry default; explicit values
    above the connector cap are clamped so fixed limits (for example
    ParsCoders' single canonical page) can never be bypassed. Likewise detail
    backfill caps and connectors without detail hooks are respected.
    """
    bounds = validate_parameter_bounds(
        limit=limit, max_days=max_days, max_pages=max_pages, detail_limit=detail_limit
    )
    spec = SPECS.get(source) or {}
    pages_cap = max(1, int(spec.get("default_max_pages") or 1))
    pages_value = bounds["max_pages"]
    if pages_value is not None:
        bounds["max_pages"] = min(pages_value, pages_cap)
    hooks = _get_detail_hooks(source)
    if hooks is None or bounds["detail_limit"] is None:
        bounds["detail_limit"] = None
    else:
        bounds["detail_limit"] = min(bounds["detail_limit"], int(hooks["detail_limit"]))
    return bounds


def CONNECTORS() -> dict[str, Any]:
    return {key: get_fetch(key) for key in CONNECTOR_KEYS}


def ensure_sources(conn) -> None:
    """Seed/refresh the connector registry; never overwrites the enabled flag."""
    import json

    for key, spec in SPECS.items():
        conn.execute(
            """INSERT INTO connector_sources
                 (source, display_name, base_url, enabled, status, robots_policy, notes,
                  public_fields_json, updated_at)
               VALUES(?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP)
               ON CONFLICT(source) DO UPDATE SET
                 display_name=excluded.display_name, base_url=excluded.base_url,
                 status=excluded.status, robots_policy=excluded.robots_policy,
                 notes=excluded.notes, public_fields_json=excluded.public_fields_json,
                 updated_at=CURRENT_TIMESTAMP""",
            (
                key, spec.get("display_name", key), spec.get("base_url", ""),
                1 if spec.get("default_enabled") else 0, spec.get("status", "unverified"),
                spec.get("robots_policy", ""), spec.get("notes", ""),
                json.dumps(spec.get("public_fields", []), ensure_ascii=False),
            ),
        )
        # Scheduler rows are additive and opt-in: schedule_enabled defaults to 0.
        # The table exists after migration v5; older-schema tests may call this
        # helper before v5 is present, so a missing table is tolerated. Only
        # implemented connectors can have schedules.
        if spec.get("implemented"):
            try:
                conn.execute(
                    "INSERT OR IGNORE INTO connector_schedules(source) VALUES(?)",
                    (key,),
                )
            except sqlite3.OperationalError:
                pass
    conn.commit()


def set_enabled(conn, source: str, enabled: bool) -> bool:
    spec = SPECS.get(source)
    if not spec or not spec.get("implemented"):
        return False
    ensure_sources(conn)
    conn.execute(
        "UPDATE connector_sources SET enabled=?, updated_at=CURRENT_TIMESTAMP WHERE source=?",
        (1 if enabled else 0, source),
    )
    conn.commit()
    return True


def enabled_sources(conn) -> list[str]:
    ensure_sources(conn)
    rows = conn.execute(
        "SELECT source FROM connector_sources WHERE enabled=1 ORDER BY source"
    ).fetchall()
    return [row[0] for row in rows if row[0] in CONNECTOR_KEYS]


def list_sources(conn) -> list[dict[str, Any]]:
    import json

    ensure_sources(conn)
    rows = conn.execute("SELECT * FROM connector_sources ORDER BY source").fetchall()
    out = []
    for row in rows:
        item = dict(row)
        try:
            item["public_fields"] = json.loads(item.pop("public_fields_json", "[]") or "[]")
        except ValueError:
            item["public_fields"] = []
        item["implemented"] = bool(SPECS.get(item["source"], {}).get("implemented"))
        try:
            item["opportunities"] = conn.execute(
                "SELECT COUNT(*) FROM opportunities WHERE source=?", (item["source"],)
            ).fetchone()[0]
        except Exception:  # noqa: BLE001 - metadata table may be queried before v3 exists only in tests
            item["opportunities"] = 0
        out.append(item)
    return out


# ---------------------------------------------------------------------------
# Staged processing
# ---------------------------------------------------------------------------

def _new_stats() -> dict[str, int]:
    return {
        "raw_saved": 0, "normalized": 0, "validation_failed": 0,
        "duplicates_in_run": 0, "cross_source_duplicates": 0,
        "new": 0, "updated": 0, "seen": 0, "failed": 0,
    }


def process_item(conn, key: str, raw_item: dict[str, Any], *, seen: set[str] | None = None,
                 stats: dict[str, int] | None = None, store_raw: bool = True,
                 existing_raw_id: int | None = None, errors: list[str] | None = None) -> str:
    """Run one raw item through raw storage → normalize → validate → dedup → persist."""
    stats = stats if stats is not None else _new_stats()
    errors = errors if errors is not None else []
    spec = SPECS.get(key, {})
    hooks = _get_detail_hooks(key)
    detail_required_fields = hooks["required_fields"] if hooks else ()
    if hooks:
        spec = {**spec, "DETAIL_REQUIRED_FIELDS": detail_required_fields}
    raw_id = existing_raw_id
    if store_raw:
        raw_id = persistence.store_raw_item(
            conn, key, raw_item, parse_status="raw",
            detail_required_fields=detail_required_fields,
        )
        # Raw data is committed first so it survives any later failure and can
        # always be reprocessed after a parser fix.
        conn.commit()
        stats["raw_saved"] += 1
    try:
        if not store_raw and raw_id is not None:
            # Fill parser/detail metadata on rows stored by older code without
            # touching their raw_json payload.
            persistence.sync_raw_metadata(
                conn, raw_id, raw_item, detail_required_fields=detail_required_fields,
            )
        identity_keys = dedup.identity_keys(key, raw_item)
        if seen is not None and any(k in seen for k in identity_keys):
            stats["duplicates_in_run"] += 1
            if raw_id is not None:
                persistence.mark_raw(conn, raw_id, parse_status="duplicate_in_run")
            conn.commit()
            return "duplicate"
        if seen is not None:
            seen.update(identity_keys)

        normalized = normalizer.normalize_record(key, raw_item, connector=spec)
        stats["normalized"] += 1
        result = validation.validate_record(normalized)
        if not result["valid"]:
            stats["validation_failed"] += 1
            if len(errors) < 8:
                errors.append("validation: " + "; ".join(result["errors"][:3]))
            if raw_id is not None:
                persistence.mark_raw(conn, raw_id, parse_status="validation_failed",
                                     error="; ".join(result["errors"])[:500], normalized=normalized)
            conn.commit()
            return "invalid"

        persisted = persistence.persist_opportunity(
            conn, key, normalized, raw_item, validation=result, raw_item_id=raw_id
        )
        outcome = persisted["outcome"]
        stats[outcome] = stats.get(outcome, 0) + 1
        if persisted.get("duplicate_of"):
            stats["cross_source_duplicates"] += 1
        if raw_id is not None:
            persistence.mark_raw(conn, raw_id, parse_status="normalized", normalized=normalized,
                                 opportunity_id=persisted["opportunity_id"])
        conn.commit()
        return outcome
    except lease.LeaseLostError:
        conn.rollback()
        raise
    except Exception as exc:  # noqa: BLE001 - isolate one bad item
        conn.rollback()
        stats["failed"] = stats.get("failed", 0) + 1
        if len(errors) < 8:
            errors.append(f"item error: {type(exc).__name__}: {exc}")
        if raw_id is not None:
            try:
                persistence.mark_raw(conn, raw_id, parse_status="error",
                                     error=f"{type(exc).__name__}: {exc}")
                conn.commit()
            except lease.LeaseLostError:
                conn.rollback()
                raise
            except Exception:  # noqa: BLE001
                conn.rollback()
        return "failed"


async def backfill_pending_details(conn, key: str, *, budget: int, client=None,
                                   delay: float | None = None) -> tuple[dict[str, int], str]:
    """Fetch details for the latest stored raw items of one source whose
    detail state is still pending (not fetched, limited, or failed).

    Each backfilled item is stored as a new immutable raw row linked to the
    same existing opportunity, so raw history is preserved and no duplicate
    opportunity is created. One item/detail failure is isolated from the rest.
    """
    import json

    out = {
        "detail_backfill_candidates": 0,
        "detail_backfill_attempted": 0,
        "detail_backfill_fetched": 0,
        "detail_backfill_failed": 0,
        "detail_backfill_unparseable": 0,
        "detail_backfill_persisted": 0,
        "detail_backfill_errors": 0,
    }
    hooks = _get_detail_hooks(key)
    if budget <= 0 or not hooks:
        return out, ""
    rows = conn.execute(
        """SELECT r.id, r.raw_json, r.detail_status
             FROM raw_opportunities r
             JOIN opportunities o ON o.raw_item_id = r.id
            WHERE r.source=? AND o.source=?
              AND (r.detail_status IN (?,?,?) OR r.detail_status='')
            ORDER BY r.id ASC""",
        (
            key, key, *contracts.DETAIL_PENDING_STATUSES,
        ),
    ).fetchall()
    items: list[dict[str, Any]] = []
    metadata_synced = False
    max_items = max(0, int(budget))
    for row in rows:
        if len(items) >= max_items:
            break
        try:
            raw_item = json.loads(row["raw_json"])
        except (TypeError, ValueError):
            continue
        if not isinstance(raw_item, dict):
            continue
        status = contracts.canonical_detail_status(row["detail_status"], default="")
        if not status:
            # Pre-Phase-2 rows without metadata columns: infer from legacy
            # detail markers; no marker evidence means detail was never fetched
            # for a connector that has detail hooks.
            status = contracts.canonical_detail_status(
                contracts.legacy_detail_status(raw_item) or "detail_not_fetched",
                default="",
            )
            try:
                persistence.sync_raw_metadata(
                    conn, row["id"], raw_item,
                    detail_required_fields=hooks["required_fields"],
                )
                metadata_synced = True
            except lease.LeaseLostError:
                conn.rollback()
                raise
            except Exception:  # noqa: BLE001 - metadata sync must not block backfill
                conn.rollback()
        if status not in contracts.DETAIL_PENDING_STATUSES:
            continue
        items.append(raw_item)
    if metadata_synced:
        conn.commit()
    out["detail_backfill_candidates"] = len(items)
    if not items:
        return out, ""

    if delay is None:
        detail_delay = 0.25
    else:
        detail_delay = min(0.4, float(delay) / 2) if float(delay) > 0 else 0.0
    notes, detail_stats = await enrich.enrich_items(
        items,
        client=client,
        detail_url=hooks["detail_url"],
        parse_detail=hooks["parse_detail"],
        max_items=len(items),
        concurrency=3,
        delay=detail_delay,
        detail_required_fields=hooks["required_fields"],
    )
    out["detail_backfill_attempted"] = len(items)
    out["detail_backfill_fetched"] = int(detail_stats.get("detail_fetched", 0) or 0)
    out["detail_backfill_failed"] = int(detail_stats.get("detail_failed", 0) or 0)
    out["detail_backfill_unparseable"] = int(detail_stats.get("detail_unparseable", 0) or 0)

    proc_stats = _new_stats()
    proc_errors: list[str] = []
    for item in items:
        try:
            process_item(conn, key, item, stats=proc_stats, errors=proc_errors)
        except lease.LeaseLostError:
            conn.rollback()
            raise
        except Exception as exc:  # noqa: BLE001 - isolate one backfilled item
            conn.rollback()
            proc_stats["failed"] = proc_stats.get("failed", 0) + 1
            proc_errors.append(f"detail backfill item error: {type(exc).__name__}: {exc}")
        conn.commit()
    out["detail_backfill_persisted"] = sum(
        int(proc_stats.get(name, 0) or 0) for name in ("new", "updated", "seen")
    )
    out["detail_backfill_errors"] = (
        int(proc_stats.get("failed", 0) or 0)
        + int(proc_stats.get("validation_failed", 0) or 0)
    )
    error_parts = [*notes, *proc_errors[:2]]
    return out, "; ".join(dict.fromkeys(x for x in error_parts if x))


def process_items(conn, key: str, items: list[dict[str, Any]], fetch_error: str = "",
                  fetch_stats: dict[str, Any] | None = None) -> dict[str, Any]:
    stats = _new_stats()
    for stat, value in (fetch_stats or {}).items():
        if isinstance(value, (int, float)) or stat in ("stop_reason", "last_error"):
            stats[stat] = value
    seen: set[str] = set()
    errors: list[str] = []
    for raw_item in items or []:
        if not isinstance(raw_item, dict):
            stats["failed"] += 1
            continue
        try:
            process_item(conn, key, raw_item, seen=seen, stats=stats, errors=errors)
        except lease.LeaseLostError:
            conn.rollback()
            raise
        except Exception as exc:  # noqa: BLE001 - last-resort isolation
            conn.rollback()
            stats["failed"] = stats.get("failed", 0) + 1
            errors.append(f"item error: {type(exc).__name__}: {exc}")
        conn.commit()

    error_parts = [x for x in [fetch_error, *errors[:4]] if x]
    if stats["validation_failed"] and len(errors) > 4:
        error_parts.append(f"{stats['validation_failed']} رکورد نامعتبر")
    error = "; ".join(dict.fromkeys(error_parts))
    status = "success" if not fetch_error and not stats["failed"] and not stats["validation_failed"] else "warning"
    if items is None:
        items = []
    new = stats.get("new", 0)
    updated = stats.get("updated", 0) + stats.get("seen", 0)
    failed = stats.get("failed", 0) + stats.get("validation_failed", 0)
    skipped = stats.get("duplicates_in_run", 0)
    return {
        "result": {
            "source": key, "status": status, "items_found": len(items),
            "items_new": new, "items_updated": updated, "items_failed": failed,
            "items_duplicate": stats.get("cross_source_duplicates", 0),
            "items_skipped": skipped, "error": error, "stats": stats,
            "fetch_error": fetch_error,
        },
        "stats": stats,
    }


def record_run(conn, key: str, result: dict[str, Any], *, started: float,
               trigger: str = "manual") -> int:
    import json

    stats = result.get("stats") or {}
    duration_ms = int((time.monotonic() - started) * 1000)
    # Make sure the source registry row exists even when a caller processes
    # items directly without an earlier run (never overrides the enabled flag).
    ensure_sources(conn)
    cursor = conn.execute(
        """INSERT INTO agent_runs(
             source, status, items_found, items_new, items_updated, error_message,
             items_failed, items_duplicate, items_skipped, pages_fetched, run_stats_json,
             duration_ms, finished_at, trigger)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP,?)""",
        (
            key, result.get("status", "warning"), result.get("items_found", 0),
            result.get("items_new", 0), result.get("items_updated", 0),
            str(result.get("error") or "")[:1000],
            result.get("items_failed", 0), result.get("items_duplicate", 0),
            result.get("items_skipped", 0), int(stats.get("pages_fetched", 0) or 0),
            json.dumps(stats, ensure_ascii=False, default=str), duration_ms, trigger,
        ),
    )
    persistence.update_source_status(
        conn, key,
        status=result.get("status", "warning"),
        error=str(result.get("error") or "")[:500],
    )
    conn.commit()
    return int(cursor.lastrowid)


async def fetch_source(key: str, *, limit: int = 250, max_days: int = 21,
                       max_pages: int | None = None, demo: bool = False,
                       client=None, delay: float | None = None, **kwargs):
    """Fetch raw items for one implemented source, isolating any failure."""
    spec = SPECS.get(key)
    if not spec or not spec.get("implemented"):
        raise KeyError(key)
    if demo and key == "ponisha":
        module = importlib.import_module(f"{__package__}.connector_ponisha")
        return module.get_demo_projects(), "", {}
    pages = spec.get("default_max_pages") if max_pages is None else max_pages
    fetch = get_fetch(key)
    call_kwargs: dict[str, Any] = {"limit": limit, "max_days": max_days, "max_pages": pages}
    if client is not None:
        call_kwargs["client"] = client
    if delay is not None:
        call_kwargs["delay"] = delay
    call_kwargs.update(kwargs)
    try:
        items, error = await fetch(**call_kwargs)
    except Exception as exc:  # noqa: BLE001 - one connector must not stop others
        message = f"خطای اجرای کانکتور: {type(exc).__name__}: {exc}"
        return [], message, {
            "stop_reason": "connector_error",
            "last_error": message[:500],
            "fetch_errors": 1,
            "http_requests": 0,
            "pages_fetched": 0,
        }
    items = items if items is not None else []
    stats = dict(getattr(items, "stats", {}) or {})
    if error and not stats.get("stop_reason"):
        stats["stop_reason"] = "fetch_error"
    if error and not stats.get("last_error"):
        stats["last_error"] = str(error)[:500]
    return items, str(error or ""), stats


# Process-wide in-flight source guard. A source can only be collected once at
# a time; a second concurrent attempt is rejected immediately instead of
# issuing duplicate requests or waiting indefinitely.
_ACTIVE_SOURCE_RUNS: set[str] = set()
_ACTIVE_SOURCE_RUNS_LOCK = threading.Lock()


def active_source_runs() -> set[str]:
    with _ACTIVE_SOURCE_RUNS_LOCK:
        return set(_ACTIVE_SOURCE_RUNS)


def _claim_source_run(key: str) -> bool:
    with _ACTIVE_SOURCE_RUNS_LOCK:
        if key in _ACTIVE_SOURCE_RUNS:
            return False
        _ACTIVE_SOURCE_RUNS.add(key)
        return True


def _release_source_run(key: str) -> None:
    with _ACTIVE_SOURCE_RUNS_LOCK:
        _ACTIVE_SOURCE_RUNS.discard(key)


def _skipped_result(key: str, message: str, stop_reason: str = "concurrent_run_blocked") -> dict[str, Any]:
    return {
        "source": key, "status": "skipped", "blocked": True,
        "items_found": 0, "items_new": 0, "items_updated": 0,
        "items_failed": 0, "items_duplicate": 0, "items_skipped": 0,
        "error": message,
        "stats": {"stop_reason": stop_reason, "error": message},
        "run_id": None,
    }


def _failure_result(key: str, status: str, message: str, stop_reason: str) -> dict[str, Any]:
    return {
        "source": key, "status": status, "items_found": 0, "items_new": 0,
        "items_updated": 0, "items_failed": 0, "items_duplicate": 0,
        "items_skipped": 0, "error": message,
        "stats": {
            "stop_reason": stop_reason,
            "last_error": message[:500],
            "fetch_errors": 1,
        },
    }


async def _heartbeat_loop(guard: lease.LeaseGuard, interval: float, ttl: float) -> None:
    """Renew a valid run lease periodically while the owner is alive."""
    while True:
        try:
            await asyncio.sleep(interval)
        except asyncio.CancelledError:
            return
        if guard.lost:
            return
        stop_event = guard.stop_event
        if stop_event is not None and stop_event.is_set():
            return
        try:
            renewed = await asyncio.to_thread(
                lease.renew_lease_for_run,
                guard.source, guard.owner_id, guard.run_id, ttl_seconds=ttl,
            )
        except asyncio.CancelledError:
            return
        except Exception:  # noqa: BLE001 - expiry fencing still protects every write
            continue
        if not renewed:
            guard.mark_lost("lease_renew_failed")
            return


async def _stop_heartbeat(task: asyncio.Task | None) -> None:
    if task is None:
        return
    if not task.done():
        task.cancel()
    try:
        await task
    except (asyncio.CancelledError, Exception):  # noqa: BLE001
        pass


async def run_source(key: str, *, limit: int = 250, max_days: int = 21,
                     max_pages: int | None = None, demo: bool = False,
                     trigger: str = "manual", client=None,
                     timeout: float | None = None,
                     lease_ttl_seconds: float | None = None,
                     heartbeat_interval_seconds: float | None = None,
                     **kwargs) -> dict[str, Any]:
    """Fetch + process one source under a durable SQLite lease.

    The in-process guard rejects a simultaneous local attempt immediately; the
    database lease serializes attempts across connections/processes. Every
    database write made by the run is fenced by the lease (owner + run id +
    expiry). A cancelled/timed-out/stale run is finalized as interrupted,
    timeout or failed and its lease is released atomically only by its owner.
    """
    import database

    timeout_value: float | None = None
    if timeout is not None:
        timeout_value = float(timeout)
        if timeout_value <= 0:
            raise ValueError("timeout must be > 0")
    params = normalize_run_parameters(
        key, limit=limit, max_days=max_days, max_pages=max_pages,
        detail_limit=kwargs.get("detail_limit"),
    )
    limit = int(params["limit"])
    max_days = int(params["max_days"])
    max_pages = params["max_pages"]
    if "detail_limit" in kwargs:
        if params["detail_limit"] is None:
            kwargs.pop("detail_limit", None)
        else:
            kwargs["detail_limit"] = params["detail_limit"]

    if not _claim_source_run(key):
        message = f"اجرای منبع «{key}» از قبل در حال انجام است؛ اجرای هم‌زمان مسدود شد."
        return _skipped_result(key, message)

    owner_id: str | None = None
    run_id: int | None = None
    raw_conn = None
    wrapped = None
    hb_task: asyncio.Task | None = None
    guard: lease.LeaseGuard | None = None
    stop_event = asyncio.Event()
    started = time.monotonic()
    try:
        # Standalone callers (CLI/tests) may not have gone through app startup.
        # init_db is idempotent and only applies pending additive migrations.
        database.init_db()
        raw_conn = database.get_connection()
        try:
            ensure_sources(raw_conn)
            acquisition = lease.acquire_run(
                raw_conn, key, trigger=trigger,
                parameters={
                    "limit": limit, "max_days": max_days,
                    "max_pages": max_pages,
                    "detail_limit": params["detail_limit"],
                    "demo": bool(demo),
                    "timeout": timeout_value,
                },
                ttl_seconds=lease_ttl_seconds,
            )
        except BaseException:
            raw_conn.close()
            raw_conn = None
            raise

        if not acquisition.get("acquired"):
            raw_conn.close()
            raw_conn = None
            message = (
                f"اجرای منبع «{key}» از قبل در حال انجام است؛ "
                "اجرای هم‌زمان مسدود شد (lease فعال است)."
            )
            return _skipped_result(key, message)

        owner_id = str(acquisition["owner_id"])
        run_id = int(acquisition["run_id"])
        ttl = float(acquisition["ttl_seconds"])
        guard = lease.LeaseGuard(key, owner_id, run_id, ttl, stop_event=stop_event)
        wrapped = lease.FencedConnection(raw_conn, key, owner_id, run_id, guard)
        raw_conn = None  # the fenced wrapper now owns and closes the connection
        hb_interval = lease.heartbeat_interval_seconds(ttl, heartbeat_interval_seconds)
        hb_task = asyncio.create_task(_heartbeat_loop(guard, hb_interval, ttl))

        result: dict[str, Any]
        cancelled = False
        try:
            async def _work() -> dict[str, Any]:
                # Backfill details that were pending at the start of this run.
                # Attempts count against this run's detail budget.
                detail_kwargs = dict(kwargs)
                backfill_stats: dict[str, int] = {}
                backfill_error = ""
                hooks = _get_detail_hooks(key)
                detail_budget: int | None = None
                if hooks is not None:
                    requested_limit = detail_kwargs.get("detail_limit")
                    if requested_limit is not None:
                        try:
                            detail_budget = max(0, int(requested_limit))
                        except (TypeError, ValueError):
                            detail_budget = None
                    else:
                        detail_budget = hooks["detail_limit"]
                if detail_budget is not None:
                    try:
                        backfill_stats, backfill_error = await backfill_pending_details(
                            wrapped, key, budget=detail_budget, client=client,
                            delay=kwargs.get("delay"),
                        )
                    except lease.LeaseLostError:
                        wrapped.rollback()
                        raise
                    except Exception as exc:  # noqa: BLE001 - backfill must not block fetch
                        backfill_error = f"detail backfill error: {type(exc).__name__}: {exc}"
                    used = int(backfill_stats.get("detail_backfill_attempted", 0) or 0)
                    detail_kwargs["detail_limit"] = max(0, detail_budget - used)
                items, fetch_error, fetch_stats = await fetch_source(
                    key, limit=limit, max_days=max_days, max_pages=max_pages,
                    demo=demo, client=client, **detail_kwargs,
                )
                if backfill_stats:
                    merged_stats = dict(fetch_stats or {})
                    merged_stats.update(backfill_stats)
                    fetch_stats = merged_stats
                if backfill_error:
                    fetch_error = "; ".join(x for x in (backfill_error, fetch_error) if x)
                processed = process_items(wrapped, key, items, fetch_error, fetch_stats)
                return processed["result"]

            if timeout_value is not None:
                result = await asyncio.wait_for(_work(), timeout=timeout_value)
            else:
                result = await _work()
            if result.get("status") not in ("success", "warning"):
                result["status"] = "warning"
        except asyncio.TimeoutError:
            message = f"اجرای منبع «{key}» از مهلت مجاز ({timeout_value} ثانیه) فراتر رفت."
            result = _failure_result(key, "timeout", message, "timeout")
        except asyncio.CancelledError:
            message = f"اجرای منبع «{key}» پیش از پایان لغو شد."
            result = _failure_result(key, "interrupted", message, "cancelled")
            cancelled = True
        except lease.LeaseLostError as exc:
            guard.mark_lost(str(exc) or "lease_lost")
            message = f"اجرای منبع «{key}» مالکیت lease را از دست داد: {exc}"
            result = _failure_result(key, "failed", message, "lease_lost")
        except Exception as exc:  # noqa: BLE001 - isolate source entirely
            message = f"خطای اجرای منبع: {type(exc).__name__}: {exc}"
            result = _failure_result(key, "failed", message, "source_error")

        await _stop_heartbeat(hb_task)
        hb_task = None
        if wrapped is not None:
            try:
                wrapped.close()
            except Exception:  # noqa: BLE001
                pass
            wrapped = None

        if guard.lost:
            if result.get("status") in ("success", "warning"):
                message = f"اجرای منبع «{key}» مالکیت lease را از دست داد."
                result["status"] = "failed"
                result["error"] = message
                result["stats"]["stop_reason"] = "lease_lost"
                result["stats"]["last_error"] = message[:500]
            result["run_id"] = run_id
        else:
            try:
                fin_conn = database.get_connection()
                try:
                    final = lease.finalize_run(
                        fin_conn, key, owner_id, run_id, result=result,
                        duration_ms=int((time.monotonic() - started) * 1000),
                        status=str(result.get("status") or "failed"),
                        stop_reason=str((result.get("stats") or {}).get("stop_reason") or ""),
                        error=str(result.get("error") or ""),
                    )
                finally:
                    fin_conn.close()
                result["run_id"] = run_id
                result["status"] = final["status"]
                result["stats"]["stop_reason"] = final["stop_reason"]
            except lease.LeaseLostError as exc:
                guard.mark_lost("lease_lost_before_finalize")
                message = f"نهایی‌سازی اجرای منبع «{key}» ناموفق بود؛ lease از دست رفت: {exc}"
                result["status"] = "failed"
                result["error"] = (
                    f"{result.get('error')} | {message}" if result.get("error") else message
                )
                result["stats"]["stop_reason"] = "lease_lost"
                result["stats"]["last_error"] = message[:500]
                result["run_id"] = run_id
            except Exception as exc:  # noqa: BLE001 - never report unfinalized run as success
                message = f"خطای نهایی‌سازی اجرا: {type(exc).__name__}: {exc}"
                result["status"] = "failed"
                result["error"] = (
                    f"{result.get('error')} | {message}" if result.get("error") else message
                )
                result["stats"]["stop_reason"] = "finalize_error"
                result["stats"]["last_error"] = message[:500]
                result["run_id"] = run_id

        if cancelled:
            raise asyncio.CancelledError()
        return result
    finally:
        if hb_task is not None and not hb_task.done():
            hb_task.cancel()
        if wrapped is not None:
            try:
                wrapped.close()
            except Exception:  # noqa: BLE001
                pass
        elif raw_conn is not None:
            try:
                raw_conn.close()
            except Exception:  # noqa: BLE001
                pass
        _release_source_run(key)


async def run_collectors(source: str = "all", *, demo: bool = False, limit: int = 250,
                         max_days: int = 21, trigger: str = "api",
                         max_pages: int | None = None, **kwargs) -> dict[str, Any]:
    """Run selected sources sequentially (API + CLI). Failures stay isolated."""
    import database

    validate_parameter_bounds(
        limit=limit, max_days=max_days, max_pages=max_pages,
        detail_limit=kwargs.get("detail_limit"),
    )
    database.init_db()
    conn = database.get_connection()
    try:
        ensure_sources(conn)
        enabled = enabled_sources(conn)
        if source == "all":
            selected = [key for key in enabled if key in CONNECTOR_KEYS]
        else:
            if source not in CONNECTOR_KEYS:
                raise KeyError(source)
            if source not in enabled:
                raise PermissionError(f"source disabled: {source}")
            selected = [source]
    finally:
        conn.close()

    overall = []
    for key in selected:
        started = time.monotonic()
        try:
            result = await run_source(
                key, limit=limit, max_days=max_days, demo=demo, trigger=trigger,
                max_pages=max_pages, **kwargs
            )
        except Exception as exc:  # noqa: BLE001 - isolate source entirely
            message = f"خطای اجرای منبع: {type(exc).__name__}: {exc}"
            result = {
                "source": key, "status": "failed", "items_found": 0, "items_new": 0,
                "items_updated": 0, "items_failed": 0, "items_duplicate": 0,
                "items_skipped": 0, "error": message,
                "stats": {
                    "stop_reason": "source_error",
                    "last_error": message[:500],
                    "fetch_errors": 1,
                },
            }
            try:
                conn = database.get_connection()
                try:
                    ensure_sources(conn)
                    result["run_id"] = record_run(conn, key, result, started=started, trigger=trigger)
                finally:
                    conn.close()
            except Exception:  # noqa: BLE001
                pass
        overall.append(result)
    return {
        "results": overall,
        "items_found": sum(x.get("items_found", 0) for x in overall),
        "items_new": sum(x.get("items_new", 0) for x in overall),
    }


def reprocess_raw(conn, source: str | None = None, limit: int = 500) -> dict[str, Any]:
    """Re-run normalization/validation/persistence from stored raw items.

    No network request is made. This is how parser fixes are applied to
    previously collected raw payloads without losing data.
    """
    ensure_sources(conn)
    if source:
        rows = conn.execute(
            "SELECT * FROM raw_opportunities WHERE source=? ORDER BY id DESC LIMIT ?",
            (source, limit),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM raw_opportunities ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    total = _new_stats()
    # Process the selected rows oldest -> newest so the latest stored raw
    # version is the final opportunity state when multiple versions exist.
    for row in reversed(rows):
        if row["source"] not in CONNECTOR_KEYS:
            continue
        import json
        try:
            raw_item = json.loads(row["raw_json"])
        except ValueError:
            total["failed"] += 1
            continue
        try:
            process_item(conn, row["source"], raw_item, stats=total, store_raw=False,
                         existing_raw_id=row["id"])
        except Exception:  # noqa: BLE001
            conn.rollback()
            total["failed"] += 1
        conn.commit()
    return total


# Backwards-compatible single item store used by older helper callers.
def store_single_item(conn, key: str, item: dict[str, Any]) -> str:
    processed = process_items(conn, key, [item])
    result = processed["result"]
    if result["items_new"]:
        return "new"
    if result["items_updated"]:
        return "updated"
    if result["items_skipped"]:
        return "duplicate"
    return "skipped"
