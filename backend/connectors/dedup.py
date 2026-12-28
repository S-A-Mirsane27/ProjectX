"""Shared deduplication helpers used by persistence and Search.

Duplicates are linked, never hard-deleted:

1. Per-source identity (source + external_id / URL / URL pattern) is updated
   in place so repeated runs refresh the same opportunity row and preserve
   ``first_seen_at``.
2. Cross-source identical projects are detected with conservative evidence:
   a canonical URL match, or the same normalized title + leading description
   (the existing versioned content fingerprint). Title similarity alone or a
   source-local project id never merges two sources. Duplicate rows are kept
   and linked in ``opportunity_duplicate_links``.
3. The same evidence-based grouping and deterministic canonical selection are
   used by Search and facets, including legacy rows that have no stored
   fingerprint/link yet.
4. Differences between linked source rows are recorded as conflicts; one
   source's values are never copied over or silently used to overwrite another
   source's stored row.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from typing import Any

import categories
from . import contracts, parsing


def _field(row, name: str, default=None):
    """Read a field from either a dict or a sqlite3.Row without mutating it."""
    if row is None:
        return default
    if isinstance(row, Mapping):
        value = row.get(name, default)
    else:
        try:
            keys = row.keys()
            if name not in keys:
                return default
            value = row[name]
        except Exception:  # noqa: BLE001 - tolerate custom row-like objects
            try:
                value = row[name]
            except Exception:  # noqa: BLE001
                return default
    return default if value is None else value


def _json_value(raw: Any, expected_type):
    if isinstance(raw, expected_type):
        return raw
    if raw in (None, ""):
        return expected_type()
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return expected_type()
    return value if isinstance(value, expected_type) else expected_type()


def _as_int(value) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    try:
        text = str(value).strip()
        return int(text) if text else None
    except (TypeError, ValueError):
        return None


def _row_id(row) -> int:
    value = _as_int(_field(row, "id", 0))
    return value if value is not None else 0


def _source(row) -> str:
    return str(_field(row, "source", "") or "").strip()


def _normalized_title(row) -> str:
    return re.sub(r"\s+", " ", categories.normalize(_field(row, "title", ""))).strip()


def _normalized_description(row) -> str:
    return re.sub(
        r"\s+", " ", categories.normalize(_field(row, "description", ""))
    ).strip()


def content_fingerprint(item) -> str:
    text_hash = parsing.text_dedup_hash(
        _field(item, "title", ""), _field(item, "description", "")
    )
    return f"text:{text_hash}" if text_hash else ""


def url_fingerprint(item) -> str:
    url_key = parsing.canonical_url_key(_field(item, "url", ""))
    if not url_key:
        return ""
    return "url:" + hashlib.sha256(url_key.encode("utf-8")).hexdigest()


def fingerprint_for(item: dict[str, Any]) -> str:
    """Conservative fingerprint for cross-source duplicates ('' if unsafe).

    Kept byte-compatible with the existing stored values: text fingerprint
    when both title and leading description exist, otherwise URL key. Matching
    also checks URL evidence separately so a same-URL row is still recognized
    when its title/description differ.
    """
    return content_fingerprint(item) or url_fingerprint(item)


def identity_keys(source: str, raw_item: dict[str, Any]) -> list[str]:
    """Keys used to detect repeated items within one connector run."""
    keys: list[str] = []
    external_id = str(raw_item.get("source_project_id") or raw_item.get("external_id") or "").strip()
    if external_id:
        keys.append(f"{source}:id:{external_id}")
    for candidate in (raw_item.get("url"), raw_item.get("match_url_like")):
        key = parsing.canonical_url_key(candidate)
        if key:
            keys.append(f"{source}:url:{key}")
    if raw_item.get("match_url_like"):
        keys.append(f"{source}:like:{raw_item['match_url_like']}")
    return list(dict.fromkeys(keys))


def find_same_source_duplicate(conn, source: str, source_project_id: str, url: str,
                               match_url_like: str | None = None):
    row = conn.execute(
        "SELECT * FROM opportunities WHERE source=? AND "
        "(source_project_id=? OR url=? OR (? IS NOT NULL AND url LIKE ?)) "
        "ORDER BY (source_project_id=?) DESC, id LIMIT 1",
        (source, source_project_id, url, match_url_like, match_url_like, source_project_id),
    ).fetchone()
    if row is not None:
        return row
    # Legacy/connector URLs may differ only by scheme/www/trailing slash while
    # still identifying the same source project. Never use title similarity
    # for same-source identity.
    wanted_url = parsing.canonical_url_key(url)
    if not wanted_url and not source_project_id:
        return None
    for candidate in conn.execute(
        "SELECT * FROM opportunities WHERE source=? ORDER BY id", (source,)
    ):
        candidate_id = str(_field(candidate, "source_project_id", "") or "").strip()
        if source_project_id and candidate_id == source_project_id:
            return candidate
        if wanted_url and parsing.canonical_url_key(_field(candidate, "url", "")) == wanted_url:
            return candidate
    return None


def find_cross_source_duplicate(conn, source: str, fingerprint="", *, item=None):
    """Return the deterministic canonical row matching another source.

    Accepts either the stored fingerprint string for compatibility or a
    row/item mapping (``item=`` or as the third positional argument). Matching
    uses the same evidence rules as persistence/Search: canonical URL or
    conservative content fingerprint; never source-local ids or title similarity.
    """
    if (
        fingerprint is not None
        and not isinstance(fingerprint, (str, bytes))
        and (isinstance(fingerprint, Mapping) or hasattr(fingerprint, "keys"))
    ):
        item, fingerprint = fingerprint, ""
    fingerprint = str(fingerprint or "").strip()
    source = str(source or "").strip()
    if not fingerprint and item is None:
        return None
    matches = []
    for row in conn.execute(
        "SELECT * FROM opportunities WHERE source<>? ORDER BY id", (source,)
    ):
        if item is not None:
            if evidence_reason(row, item):
                matches.append(row)
            continue
        if not fingerprint:
            continue
        if (
            str(_field(row, "dedup_fingerprint", "") or "").strip() == fingerprint
            or fingerprint_for(row) == fingerprint
        ):
            matches.append(row)
    return canonical_for_rows(matches) if matches else None


def evidence_reason(left, right) -> str:
    """Return a deterministic reason when two rows are the same project.

    Valid evidence:
    - the same canonical source URL (scheme/www/trailing slash normalized), or
    - cross-source rows with the same conservative content fingerprint
      (normalized title + leading 240 normalized description characters).
    Similar titles without matching description, empty evidence, same-source
    title matches and source-local ids are never enough.
    """
    if left is None or right is None:
        return ""
    left_id, right_id = _row_id(left), _row_id(right)
    if left_id and right_id and left_id == right_id:
        return ""
    left_url = parsing.canonical_url_key(_field(left, "url", ""))
    right_url = parsing.canonical_url_key(_field(right, "url", ""))
    if left_url and right_url and left_url == right_url:
        return "same_canonical_url"
    left_source, right_source = _source(left), _source(right)
    if left_source and right_source and left_source != right_source:
        left_text = parsing.text_dedup_hash(
            _field(left, "title", ""), _field(left, "description", "")
        )
        right_text = parsing.text_dedup_hash(
            _field(right, "title", ""), _field(right, "description", "")
        )
        if left_text and right_text and left_text == right_text:
            return "same_content_fingerprint"
    return ""


def _skill_list(row) -> list[str]:
    raw = _field(row, "canonical_skills_json", "")
    skills = _json_value(raw, list)
    if not skills:
        skills = _json_value(_field(row, "skills", ""), list)
    return [str(skill).strip() for skill in skills if str(skill or "").strip()]


def _completeness_available(row) -> int:
    data = _json_value(_field(row, "completeness_json", ""), dict)
    fields = data.get("fields") if isinstance(data.get("fields"), dict) else {}
    if fields:
        count = 0
        for entry in fields.values():
            status = entry.get("status") if isinstance(entry, dict) else entry
            if contracts.canonical_completeness_status(status) == "available":
                count += 1
        return count
    score = data.get("score")
    try:
        return int(float(score or 0) * 100)
    except (TypeError, ValueError):
        return 0


def _has_price(row) -> int:
    price_type = str(_field(row, "price_type", "") or "").strip().lower()
    if price_type in contracts.PRICE_TYPES and price_type != "unknown":
        return 1
    if _as_int(_field(row, "price_min_irr")) is not None:
        return 1
    if _as_int(_field(row, "price_max_irr")) is not None:
        return 1
    if _as_int(_field(row, "budget_min")) is not None:
        return 1
    if _as_int(_field(row, "budget_max")) is not None:
        return 1
    budget = str(_field(row, "budget", "") or "").strip()
    return 1 if budget and budget not in ("نامشخص", "unknown") else 0


def canonical_rank(row) -> tuple:
    """Deterministic, query-independent canonical representative ranking.

    Prefer a validated canonical normalized row over legacy rows, then more
    complete/available fields, a known price, more skills, known proposals/age,
    a description, and finally the earliest stored row id. The final source/url
    strings only make unit-test rows without ids deterministic too.
    """
    normalized = 1 if (
        str(_field(row, "normalized_schema_version", "") or "").strip()
        and str(_field(row, "validation_status", "legacy") or "legacy").strip().lower()
        != "legacy"
    ) else 0
    skills = _skill_list(row)
    description = str(_field(row, "description", "") or "").strip()
    return (
        normalized,
        _completeness_available(row),
        _has_price(row),
        len(skills),
        1 if _field(row, "proposal_count") is not None else 0,
        1 if _field(row, "age_days") is not None else 0,
        1 if description else 0,
        -_row_id(row),
        _source(row),
        str(_field(row, "url", "") or ""),
    )


def canonical_for_rows(rows):
    rows = list(rows)
    if not rows:
        return None
    return max(rows, key=canonical_rank)


def _price_signature(row):
    raw_type = str(_field(row, "price_type", "") or "unknown").strip().lower()
    price_type = raw_type if raw_type in contracts.PRICE_TYPES else "unknown"
    price_min = _as_int(_field(row, "price_min_irr"))
    price_max = _as_int(_field(row, "price_max_irr"))
    currency = str(_field(row, "currency", "IRR") or "IRR").strip().upper()
    price_unit = str(_field(row, "price_unit", "unknown") or "unknown").strip().lower()
    if price_type != "unknown" or price_min is not None or price_max is not None:
        signature = ("canonical", price_type, price_min, price_max, currency, price_unit)
        value = {
            "price_type": price_type,
            "price_min_irr": price_min,
            "price_max_irr": price_max,
            "currency": currency,
            "price_unit": price_unit,
        }
        return "canonical", signature, value
    legacy_min = _as_int(_field(row, "budget_min"))
    legacy_max = _as_int(_field(row, "budget_max"))
    legacy_type = str(_field(row, "budget_type", "") or "").strip().lower()
    budget_text = str(_field(row, "budget", "") or "").strip()
    if legacy_min is not None or legacy_max is not None:
        signature = ("legacy_bounds", legacy_min, legacy_max, legacy_type)
        value = {
            "budget_min": legacy_min,
            "budget_max": legacy_max,
            "budget_type": legacy_type,
            "budget": budget_text[:200],
        }
        return "legacy_bounds", signature, value
    if budget_text and budget_text not in ("نامشخص", "unknown"):
        normalized = re.sub(r"\s+", " ", budget_text.casefold()).strip()
        return "legacy_text", ("legacy_text", normalized), {"budget": budget_text[:200]}
    return None, None, None


def _status_value(row) -> str:
    value = str(_field(row, "source_status", "") or "").strip().lower()
    if value in contracts.STATUS_VALUES and value != "unknown":
        return value
    return ""


def _comparable_fields(row) -> dict[str, tuple[str | None, Any, Any]]:
    fields: dict[str, tuple[str | None, Any, Any]] = {}
    title = _normalized_title(row)
    if title:
        fields["title"] = (None, title, str(_field(row, "title", "") or "")[:300])
    description = _normalized_description(row)
    if description:
        fields["description"] = (
            None, description,
            str(_field(row, "description", "") or "")[:300],
        )
    mode, signature, value = _price_signature(row)
    if signature is not None:
        fields["price"] = (mode, signature, value)
    status = _status_value(row)
    if status:
        fields["status"] = (None, status, status)
    proposals = _as_int(_field(row, "proposal_count"))
    if proposals is not None:
        fields["proposal_count"] = (None, proposals, proposals)
    skills = _skill_list(row)
    if skills:
        normalized = tuple(sorted({re.sub(r"\s+", " ", skill.casefold()).strip() for skill in skills}))
        fields["skills"] = (None, normalized, skills)
    category = str(_field(row, "canonical_category", "") or "").strip()
    if category:
        fields["category"] = (None, category, category)
    for field_name in (
        "deadline", "location", "work_mode", "employment_type", "experience_level",
    ):
        value = str(_field(row, field_name, "") or "").strip()
        if value:
            fields[field_name] = (
                None, re.sub(r"\s+", " ", value.casefold()), value[:300]
            )
    return fields


def compute_group_conflicts(rows) -> list[dict[str, Any]]:
    """Describe differing field values across linked source rows.

    Only differences where both sides provide a comparable value are reported;
    a missing/unknown value is not treated as a contradiction. Nothing here
    rewrites either source row.
    """
    rows = list(rows)
    if len(rows) < 2:
        return []
    per_field: dict[str, list[tuple[Any, str | None, Any, Any]]] = {}
    for row in rows:
        for field_name, (mode, signature, value) in _comparable_fields(row).items():
            per_field.setdefault(field_name, []).append((row, mode, signature, value))
    conflicts: list[dict[str, Any]] = []
    for field_name in sorted(per_field):
        entries = per_field[field_name]
        if len(entries) < 2:
            continue
        modes = {mode for _, mode, _, _ in entries}
        if len(modes) > 1:
            # Mixed canonical/legacy price representations are not directly
            # comparable, so do not fabricate a contradiction.
            continue
        distinct = []
        for _, _, signature, _ in entries:
            if signature not in distinct:
                distinct.append(signature)
        if len(distinct) <= 1:
            continue
        values = []
        for row, _, _, value in sorted(entries, key=lambda entry: _row_id(entry[0])):
            values.append({
                "record_id": _row_id(row),
                "source": _source(row),
                "value": value,
            })
        conflicts.append({"field": field_name, "values": values})
    return conflicts


def conflicts_between(left, right) -> list[dict[str, Any]]:
    return compute_group_conflicts([left, right])


def _key_sort(key) -> tuple:
    if isinstance(key, int):
        return (0, key, "")
    return (1, 0, str(key))


def build_groups(rows, links=(), *, sort_groups: bool = True) -> list[list[Any]]:
    """Group opportunity-like rows using shared evidence and explicit links.

    Rows from the same source are never merged through text similarity (only a
    canonical URL or an explicit recorded link can group them). Text matching
    only merges disjoint source sets, preventing transitive over-merging of
    distinct projects posted on one source with comparable titles. If one
    source has multiple distinct rows with the same content fingerprint, the
    bucket is ambiguous and no cross-source content merge is guessed.
    """
    rows = list(rows)
    if not rows:
        return []
    indexed = []
    by_key = {}
    for index, row in enumerate(rows):
        row_id = _row_id(row)
        key = row_id if row_id else ("idx", index)
        indexed.append((key, row))
        by_key[key] = row

    parent = {key: key for key, _ in indexed}
    component_sources = {}
    for key, row in indexed:
        source = _source(row)
        component_sources[key] = {source} if source else set()

    def find(key):
        root = key
        while parent[root] != root:
            root = parent[root]
        while parent[key] != root:
            nxt = parent[key]
            parent[key] = root
            key = nxt
        return root

    def union(left, right, *, carry_sources: bool) -> bool:
        root_left, root_right = find(left), find(right)
        if root_left == root_right:
            return False
        if carry_sources and component_sources[root_left] & component_sources[root_right]:
            return False
        parent[root_right] = root_left
        component_sources[root_left] |= component_sources.get(root_right, set())
        component_sources.pop(root_right, None)
        return True

    def resolve_key(value):
        if value in by_key:
            return value
        as_int = _as_int(value)
        if as_int in by_key:
            return as_int
        return None

    # 1. Explicit persisted duplicate links are trusted as recorded relations.
    for link in links or ():
        duplicate_id = _field(link, "duplicate_opportunity_id")
        if duplicate_id is None:
            duplicate_id = _field(link, "duplicate_id")
        primary_id = _field(link, "primary_opportunity_id")
        if primary_id is None:
            primary_id = _field(link, "primary_id")
        if duplicate_id is None or primary_id is None:
            if isinstance(link, Mapping):
                continue
            try:
                sequence = list(link)
                duplicate_id, primary_id = sequence[0], sequence[1]
            except (TypeError, ValueError, IndexError):
                continue
        duplicate_key = resolve_key(duplicate_id)
        primary_key = resolve_key(primary_id)
        if duplicate_key is not None and primary_key is not None:
            union(duplicate_key, primary_key, carry_sources=False)

    # 2. Same canonical URL is strong evidence and merged deterministically.
    url_buckets: dict[str, list] = {}
    for key, row in indexed:
        url_key = parsing.canonical_url_key(_field(row, "url", ""))
        if url_key:
            url_buckets.setdefault(url_key, []).append(key)
    for url_key in sorted(url_buckets):
        bucket = sorted(url_buckets[url_key], key=_key_sort)
        base = bucket[0]
        for other in bucket[1:]:
            union(base, other, carry_sources=False)

    # 3. Identical conservative content fingerprint across different sources.
    content_buckets: dict[str, list] = {}
    for key, row in indexed:
        text_hash = parsing.text_dedup_hash(
            _field(row, "title", ""), _field(row, "description", "")
        )
        if text_hash:
            content_buckets.setdefault(text_hash, []).append(key)
    for text_hash in sorted(content_buckets):
        bucket = sorted(content_buckets[text_hash], key=_key_sort)
        bucket_sources = [_source(by_key[key]) for key in bucket]
        if any(not source for source in bucket_sources):
            continue
        if len(set(bucket_sources)) != len(bucket_sources):
            # The same source has more than one distinct row with this
            # fingerprint; choosing one to link cross-source would be a guess.
            continue
        base = bucket[0]
        for other in bucket[1:]:
            union(base, other, carry_sources=True)

    grouped: dict[Any, list] = {}
    for key, row in indexed:
        grouped.setdefault(find(key), []).append(row)
    groups = []
    for members in grouped.values():
        members.sort(key=lambda row: _key_sort(_row_id(row) or 0))
        groups.append(members)
    if sort_groups:
        groups.sort(key=lambda group: (
            _row_id(canonical_for_rows(group)),
            tuple(sorted(_source(row) for row in group)),
        ))
    return groups


def record_duplicate_link(conn, duplicate_id: int, primary_id: int, *, source: str,
                          primary_source: str, reason: str, fingerprint: str,
                          conflicts: list | None = None) -> bool:
    """Persist a duplicate relation without deleting either source row.

    ``conflicts`` is accepted for compatibility with callers that compute
    differences; conflict details stay derived from the linked rows because
    the existing schema has no conflict column.
    """
    if not duplicate_id or not primary_id or duplicate_id == primary_id:
        return False
    cursor = conn.execute(
        """INSERT OR IGNORE INTO opportunity_duplicate_links
           (duplicate_opportunity_id, primary_opportunity_id, duplicate_source,
            primary_source, reason, fingerprint, created_at)
           VALUES(?,?,?,?,?,?,CURRENT_TIMESTAMP)""",
        (
            duplicate_id, primary_id, source, primary_source, reason, fingerprint,
        ),
    )
    return cursor.rowcount > 0


def _existing_reason(links, duplicate_id: int, primary_id: int) -> str:
    for link in links:
        if (_as_int(_field(link, "duplicate_opportunity_id")) == duplicate_id
                and _as_int(_field(link, "primary_opportunity_id")) == primary_id):
            reason = str(_field(link, "reason", "") or "").strip()
            if reason:
                return reason
    for link in links:
        if _as_int(_field(link, "duplicate_opportunity_id")) == duplicate_id:
            reason = str(_field(link, "reason", "") or "").strip()
            if reason:
                return reason
        if (_as_int(_field(link, "duplicate_opportunity_id")) == primary_id
                and _as_int(_field(link, "primary_opportunity_id")) == duplicate_id):
            reason = str(_field(link, "reason", "") or "").strip()
            if reason:
                return reason
    return ""


def reconcile_opportunity_links(conn, opportunity_id: int) -> dict[str, Any]:
    """Recompute one duplicate group's canonical target and links in place.

    Uses the same evidence grouping and deterministic canonical ranking as
    Search. Only ``opportunity_duplicate_links`` rows are reconciled; source
    opportunity/raw rows are never deleted or copied into one another. Reruns
    with unchanged evidence do not insert or churn links.
    """
    opportunity_id = _as_int(opportunity_id) or 0
    rows = conn.execute("SELECT * FROM opportunities").fetchall()
    links = conn.execute(
        "SELECT * FROM opportunity_duplicate_links ORDER BY id"
    ).fetchall()
    groups = build_groups(rows, links, sort_groups=False)
    group = next(
        (members for members in groups
         if any(_row_id(row) == opportunity_id for row in members)),
        [],
    )
    if not group:
        return {"canonical_id": opportunity_id, "duplicate_of": None,
                "group_size": 0, "conflicts": []}
    canonical = canonical_for_rows(group)
    canonical_id = _row_id(canonical)
    canonical_source = _source(canonical)
    desired: dict[int, dict[str, Any]] = {}
    for row in group:
        row_id = _row_id(row)
        if not row_id or row_id == canonical_id:
            continue
        reason = evidence_reason(canonical, row)
        if not reason:
            reason = _existing_reason(links, row_id, canonical_id) or "linked_duplicate"
        fingerprint = fingerprint_for(row) or fingerprint_for(canonical)
        if reason == "same_canonical_url":
            fingerprint = url_fingerprint(row) or fingerprint
        desired[row_id] = {
            "primary_id": canonical_id,
            "source": _source(row),
            "primary_source": canonical_source,
            "reason": reason,
            "fingerprint": fingerprint,
        }
    group_ids = [_row_id(row) for row in group if _row_id(row)]
    existing: list[Any] = []
    if group_ids:
        placeholders = ",".join("?" for _ in group_ids)
        existing = conn.execute(
            f"SELECT * FROM opportunity_duplicate_links "
            f"WHERE duplicate_opportunity_id IN ({placeholders}) "
            f"OR primary_opportunity_id IN ({placeholders}) ORDER BY id",
            (*group_ids, *group_ids),
        ).fetchall()
    kept: set[int] = set()
    for link in existing:
        duplicate_id = _as_int(_field(link, "duplicate_opportunity_id")) or 0
        spec = desired.get(duplicate_id)
        link_id = _as_int(_field(link, "id")) or 0
        if (spec is None
                or _as_int(_field(link, "primary_opportunity_id")) != spec["primary_id"]):
            if link_id:
                conn.execute(
                    "DELETE FROM opportunity_duplicate_links WHERE id=?", (link_id,)
                )
            continue
        kept.add(duplicate_id)
        current = (
            str(_field(link, "duplicate_source", "") or ""),
            str(_field(link, "primary_source", "") or ""),
            str(_field(link, "reason", "") or ""),
            str(_field(link, "fingerprint", "") or ""),
        )
        wanted = (
            spec["source"], spec["primary_source"], spec["reason"], spec["fingerprint"]
        )
        if current != wanted:
            conn.execute(
                """UPDATE opportunity_duplicate_links
                   SET duplicate_source=?, primary_source=?, reason=?, fingerprint=?
                   WHERE id=?""",
                (*wanted, link_id),
            )
    for duplicate_id, spec in desired.items():
        if duplicate_id in kept:
            continue
        record_duplicate_link(
            conn, duplicate_id, spec["primary_id"], source=spec["source"],
            primary_source=spec["primary_source"], reason=spec["reason"],
            fingerprint=spec["fingerprint"],
        )
    return {
        "canonical_id": canonical_id,
        "duplicate_of": canonical_id if canonical_id != opportunity_id else None,
        "group_size": len(group),
        "conflicts": compute_group_conflicts(group),
    }


def duplicate_summary(conn, source: str | None = None) -> dict[str, Any]:
    where = "WHERE duplicate_source=?" if source else ""
    params = (source,) if source else ()
    row = conn.execute(
        f"SELECT COUNT(*) AS total, COUNT(DISTINCT duplicate_opportunity_id) AS unique_rows "
        f"FROM opportunity_duplicate_links {where}", params,
    ).fetchone()
    return {"links": row["total"] if row else 0, "unique_duplicates": row["unique_rows"] if row else 0}


def normalize_for_storage(fingerprint: str) -> str:
    return json.dumps({"fingerprint": fingerprint}, ensure_ascii=False)
