"""Persistence layer for the connector pipeline.

Writes raw items first, then the canonical normalized opportunity. Existing
rows are updated in place per source; cross-source duplicates are linked in
``opportunity_duplicate_links`` and never deleted. Legacy Toman budget columns
are derived from canonical IRR values only at this display-compatibility
boundary.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from . import contracts, dedup, normalizer, parsing


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


INSERT_COLUMNS = (
    "source, source_project_id, title, description, url, skills, budget, budget_min, "
    "budget_max, budget_type, proposal_count, proposal_count_updated_at, age_days, "
    "content_hash, raw_data_json, source_fields_json, source_last_published_text, "
    "source_updated_at, source_created_at, deadline, project_type, skills_meta_json, "
    "canonical_category, source_category, price_type, currency, price_unit, price_raw, "
    "price_min_irr, price_max_irr, canonical_skills_json, source_skills_json, "
    "features_json, provenance_json, completeness_json, field_issues_json, "
    "validation_status, normalized_schema_version, dedup_fingerprint, source_status, "
    "posted_at, collected_at, duration_days, experience_level, work_mode, "
    "employment_type, location, team_size, employer_rating, employer_history_json, "
    "portfolio_required, long_term, raw_item_id"
)


def _raw_external_id(raw_item: dict[str, Any]) -> str:
    return str(
        raw_item.get("source_project_id") or raw_item.get("external_id") or raw_item.get("id") or ""
    ).strip()


def _raw_metadata(raw_item: dict[str, Any], *,
                  detail_required_fields: tuple[str, ...] = ()) -> tuple[str, str | None, str]:
    """Extract deterministic parser/detail metadata from a raw connector item.

    Raw rows created before Phase 2 lack ``_detail``. Their legacy detail
    markers are inferred so provenance columns and backfill eligibility stay
    consistent without rewriting the stored payload.

    ``detail_parser_version`` only records a parser version that actually ran.
    Pending/skipped details and fetch failures before parsing store ``None``.
    """
    raw_data = raw_item.get("raw_data") if isinstance(raw_item.get("raw_data"), dict) else {}
    detail = raw_item.get("_detail") if isinstance(raw_item.get("_detail"), dict) else {}
    source_fields = (
        raw_item.get("source_fields") if isinstance(raw_item.get("source_fields"), dict) else {}
    )
    parser_version = str(
        raw_data.get("parser") or raw_item.get("parser_version") or ""
    ).strip()[:200]
    explicit_status = detail.get("status") or raw_item.get("_detail_status")
    if explicit_status:
        detail_status = contracts.canonical_detail_status(explicit_status, default="")
    else:
        inferred = contracts.legacy_detail_status(raw_item)
        if inferred:
            detail_status = contracts.canonical_detail_status(inferred, default="")
        elif detail_required_fields:
            detail_status = "detail_not_fetched"
        else:
            detail_status = ""
    detail_parser = ""
    if detail_status in ("available", "unparseable"):
        detail_parser = str(
            detail.get("parser")
            or raw_data.get("detail_parser")
            or source_fields.get("detail_parser")
            or ""
        ).strip()[:200]
    elif detail_status == "extraction_failed":
        # A failed detail fetch may fail before any parser is invoked. Only
        # parser provenance emitted by an actual parser run counts; the
        # old ``_detail.parser`` field could contain an expected version.
        detail_parser = str(
            raw_data.get("detail_parser")
            or source_fields.get("detail_parser")
            or ""
        ).strip()[:200]
    detail_parser_version = detail_parser or None
    return parser_version, detail_parser_version, detail_status


def _detail_attempted(raw_item: dict[str, Any], detail_status: str) -> bool:
    return detail_status in ("available", "unparseable", "extraction_failed")


def store_raw_item(conn, source: str, raw_item: dict[str, Any], *, parse_status: str = "raw",
                   error: str = "", detail_required_fields: tuple[str, ...] = ()) -> int:
    """Insert (or refresh last_seen of) one raw connector item; return its id.

    Raw payloads are immutable once stored: conflicts refresh lifecycle fields
    only. Parser/fetch metadata is recorded alongside the raw JSON.
    """
    raw_json = _json(raw_item)
    raw_hash = hashlib.sha256(raw_json.encode("utf-8")).hexdigest()
    external_id = _raw_external_id(raw_item)
    url = parsing.clean_url(raw_item.get("url"))
    raw_key = hashlib.sha256(
        f"{source}|{external_id}|{url}|{raw_hash}".encode("utf-8")
    ).hexdigest()
    parser_version, detail_parser_version, detail_status = _raw_metadata(
        raw_item, detail_required_fields=detail_required_fields,
    )
    fetched_at = parsing.now_iso()
    detail_fetched_at = fetched_at if _detail_attempted(raw_item, detail_status) else None
    row = conn.execute(
        """INSERT INTO raw_opportunities(source, external_id, url, raw_key, raw_hash, raw_json,
               parse_status, error, collected_at, last_seen_at, parser_version,
               detail_parser_version, detail_status, fetched_at, detail_fetched_at)
           VALUES(?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP,?,?,?,?,?)
           ON CONFLICT(raw_key) DO UPDATE SET last_seen_at=CURRENT_TIMESTAMP, error=excluded.error
           RETURNING id""",
        (
            source, external_id, url, raw_key, raw_hash, raw_json, parse_status,
            str(error or "")[:500], parser_version, detail_parser_version,
            detail_status, fetched_at, detail_fetched_at,
        ),
    ).fetchone()
    return int(row[0])


def sync_raw_metadata(conn, raw_item_id: int, raw_item: dict[str, Any], *,
                      detail_required_fields: tuple[str, ...] = ()) -> None:
    """Backfill missing parser/detail metadata on an existing raw row.

    Never rewrites raw_json; only fills empty metadata columns (for example
    when reprocessing a row created by an earlier version).
    """
    parser_version, detail_parser_version, detail_status = _raw_metadata(
        raw_item, detail_required_fields=detail_required_fields,
    )
    detail_attempted = _detail_attempted(raw_item, detail_status)
    conn.execute(
        """UPDATE raw_opportunities SET
             parser_version=CASE WHEN parser_version='' AND ?<>'' THEN ? ELSE parser_version END,
             detail_parser_version=?,
             detail_status=CASE WHEN detail_status='' AND ?<>'' THEN ? ELSE detail_status END,
             fetched_at=COALESCE(fetched_at, collected_at),
             detail_fetched_at=CASE WHEN ? THEN
                 COALESCE(detail_fetched_at, fetched_at, collected_at)
               ELSE detail_fetched_at END
           WHERE id=?""",
        (
            parser_version, parser_version,
            detail_parser_version,
            detail_status, detail_status,
            1 if detail_attempted else 0,
            raw_item_id,
        ),
    )


def mark_raw(conn, raw_item_id: int, *, parse_status: str, error: str = "",
             normalized: dict[str, Any] | None = None,
             opportunity_id: int | None = None) -> None:
    conn.execute(
        """UPDATE raw_opportunities
           SET parse_status=?, error=?, processed_at=CURRENT_TIMESTAMP,
               normalized_json=COALESCE(?, normalized_json),
               opportunity_id=COALESCE(?, opportunity_id)
           WHERE id=?""",
        (parse_status, str(error or "")[:500],
         _json(normalized) if normalized is not None else None,
         opportunity_id, raw_item_id),
    )


def _legacy_budget(norm: dict[str, Any]) -> dict[str, Any]:
    """Legacy Toman columns (presentation compatibility) from canonical IRR."""
    return normalizer.render_price_legacy(norm)


def persist_opportunity(conn, source: str, norm: dict[str, Any], raw_item: dict[str, Any], *,
                        validation: dict[str, Any], raw_item_id: int | None = None) -> dict[str, Any]:
    """Insert or update one validated normalized record.

    Same-source identity updates only that source's own row. Cross-source
    duplicates are linked through the shared evidence rules and deterministic
    canonical selection without deleting or copying over another source's
    row. Returns ``outcome``, ``opportunity_id``, ``duplicate_of``,
    ``canonical_id``, ``group_size`` and derived ``conflicts``.
    """
    source = str(source or norm.get("source") or "").strip()
    source_project_id = str(norm.get("external_id") or norm.get("url") or "").strip()
    url = parsing.clean_url(norm.get("url"))
    match_like = raw_item.get("match_url_like")
    legacy_budget = _legacy_budget(norm)
    skills_meta = norm.get("skills_meta") or []
    skills = norm.get("skills") or []
    source_skills = norm.get("source_skills") or []
    features = norm.get("features") or []
    provenance = norm.get("provenance") or {}
    completeness = norm.get("completeness") or {}
    field_issues = norm.get("field_issues") or {}
    content_hash = norm.get("content_hash") or hashlib.sha256(
        _json({"source": source, "external_id": source_project_id, "title": norm.get("title")}).encode("utf-8")
    ).hexdigest()
    fingerprint = dedup.fingerprint_for(norm)
    raw_data_json = _json(raw_item.get("raw_data") or {})
    source_fields_json = _json(raw_item.get("source_fields") or {})
    published_text = norm.get("published_text") or ""
    old = dedup.find_same_source_duplicate(conn, source, source_project_id, url, match_like)

    def b(value):
        return None if value is None else (1 if value else 0)

    employer_history = norm.get("employer_history")
    if not employer_history:
        employer_history = {} if old is None else None

    def coalesce(new, old_value):
        return new if new is not None else old_value

    if old:
        conn.execute(
            """UPDATE opportunities SET
                 title=?, description=?, url=?, skills=?, budget=?, budget_min=?, budget_max=?,
                 budget_type=?, proposal_count=?,
                 proposal_count_updated_at=CASE WHEN ? THEN CURRENT_TIMESTAMP ELSE proposal_count_updated_at END,
                 age_days=?, content_hash=?, raw_data_json=?, source_fields_json=?,
                 source_last_published_text=?, source_updated_at=?, source_created_at=?, deadline=?,
                 project_type=?, skills_meta_json=?,
                 canonical_category=?, source_category=?, price_type=?, currency=?, price_unit=?,
                 price_raw=?, price_min_irr=?, price_max_irr=?, canonical_skills_json=?,
                 source_skills_json=?, features_json=?, provenance_json=?, completeness_json=?,
                 field_issues_json=?, validation_status=?, normalized_schema_version=?,
                 dedup_fingerprint=?, source_status=?, posted_at=?, collected_at=?,
                 duration_days=?, experience_level=?, work_mode=?, employment_type=?, location=?,
                 team_size=?, employer_rating=?, employer_history_json=?, portfolio_required=?,
                 long_term=?, raw_item_id=?, last_seen_at=CURRENT_TIMESTAMP,
                 updated_at=CASE WHEN ? THEN CURRENT_TIMESTAMP ELSE updated_at END
               WHERE id=?""",
            (
                norm.get("title") or old["title"],
                norm.get("description") or old["description"],
                url or old["url"],
                _json(skills if skills else json.loads(old["skills"] or "[]")),
                legacy_budget["budget"] if legacy_budget["budget"] != "نامشخص" else old["budget"],
                coalesce(legacy_budget["budget_min"], old["budget_min"]),
                coalesce(legacy_budget["budget_max"], old["budget_max"]),
                legacy_budget["budget_type"] if legacy_budget["budget_type"] != "unknown" else old["budget_type"],
                coalesce(norm.get("proposal_count"), old["proposal_count"]),
                1 if norm.get("proposal_count") is not None else 0,
                coalesce(norm.get("age_days"), old["age_days"]),
                content_hash, raw_data_json, source_fields_json, published_text,
                norm.get("source_updated_at") or old["source_updated_at"] or "",
                norm.get("posted_at") or old["source_created_at"],
                norm.get("deadline") or old["deadline"],
                raw_item.get("project_type") or old["project_type"],
                _json(skills_meta),
                norm.get("category") or old["canonical_category"],
                norm.get("source_category") or old["source_category"],
                norm.get("price_type") or "unknown",
                norm.get("currency") or "IRR",
                norm.get("price_unit") or "unknown",
                norm.get("price_raw") or "",
                coalesce(norm.get("budget_min"), old["price_min_irr"]),
                coalesce(norm.get("budget_max"), old["price_max_irr"]),
                _json(skills), _json(source_skills), _json(features), _json(provenance),
                _json(completeness), _json(field_issues), validation.get("status") or "invalid",
                norm.get("schema_version"), fingerprint, norm.get("status") or "unknown",
                norm.get("posted_at") or old["posted_at"], norm.get("collected_at"),
                coalesce(norm.get("duration_days"), old["duration_days"]),
                norm.get("experience_level") or old["experience_level"],
                norm.get("work_mode") or old["work_mode"],
                norm.get("employment_type") or old["employment_type"],
                norm.get("location") or old["location"],
                coalesce(norm.get("team_size"), old["team_size"]),
                coalesce(norm.get("employer_rating"), old["employer_rating"]),
                _json(employer_history if employer_history is not None else json.loads(old["employer_history_json"] or "{}")),
                coalesce(b(norm.get("portfolio_required")),
                         old["portfolio_required"] if old["portfolio_required"] is None else bool(old["portfolio_required"])),
                coalesce(b(norm.get("long_term")),
                         old["long_term"] if old["long_term"] is None else bool(old["long_term"])),
                raw_item_id if raw_item_id is not None else old["raw_item_id"],
                1 if old["content_hash"] != content_hash else 0,
                old["id"],
            ),
        )
        opportunity_id = old["id"]
        outcome = "updated" if old["content_hash"] != content_hash else "seen"
    else:
        insert_columns = [column.strip() for column in INSERT_COLUMNS.split(",")]
        values_sql = ", ".join(
            "CASE WHEN ? THEN CURRENT_TIMESTAMP END" if column == "proposal_count_updated_at" else "?"
            for column in insert_columns
        )
        insert_values = [
            source, source_project_id,
            norm.get("title") or "", norm.get("description") or "", url,
            _json(skills), legacy_budget["budget"], legacy_budget["budget_min"],
            legacy_budget["budget_max"], legacy_budget["budget_type"],
            norm.get("proposal_count"),
            1 if norm.get("proposal_count") is not None else 0,
            norm.get("age_days"), content_hash, raw_data_json, source_fields_json,
            published_text, norm.get("source_updated_at") or "",
            norm.get("posted_at"), norm.get("deadline"),
            raw_item.get("project_type"), _json(skills_meta),
            norm.get("category"), norm.get("source_category"),
            norm.get("price_type") or "unknown", norm.get("currency") or "IRR",
            norm.get("price_unit") or "unknown", norm.get("price_raw") or "",
            norm.get("budget_min"), norm.get("budget_max"),
            _json(skills), _json(source_skills), _json(features), _json(provenance),
            _json(completeness), _json(field_issues),
            validation.get("status") or "invalid", norm.get("schema_version"),
            fingerprint, norm.get("status") or "unknown",
            norm.get("posted_at"), norm.get("collected_at"),
            norm.get("duration_days"), norm.get("experience_level"),
            norm.get("work_mode"), norm.get("employment_type"), norm.get("location"),
            norm.get("team_size"), norm.get("employer_rating"),
            _json(norm.get("employer_history") or {}),
            b(norm.get("portfolio_required")), b(norm.get("long_term")),
            raw_item_id,
        ]
        if len(insert_values) != len(insert_columns):
            raise RuntimeError("persistence insert column/value mismatch")
        cursor = conn.execute(
            f"INSERT INTO opportunities({INSERT_COLUMNS}) VALUES({values_sql})",
            tuple(insert_values),
        )
        opportunity_id = cursor.lastrowid
        outcome = "new"

    reconciled = dedup.reconcile_opportunity_links(conn, opportunity_id)
    return {
        "outcome": outcome,
        "opportunity_id": opportunity_id,
        "duplicate_of": reconciled["duplicate_of"],
        "canonical_id": reconciled["canonical_id"],
        "group_size": reconciled["group_size"],
        "conflicts": reconciled["conflicts"],
    }


def update_source_status(conn, source: str, *, status: str | None = None,
                         error: str | None = None) -> None:
    conn.execute(
        """UPDATE connector_sources
           SET last_run_at=CURRENT_TIMESTAMP,
               last_status=COALESCE(?, last_status),
               last_error=COALESCE(?, last_error),
               updated_at=CURRENT_TIMESTAMP
           WHERE source=?""",
        (status, error, source),
    )
