"""Per-source health monitoring derived from runs, raw data, leases, schedules.

Health is intentionally not just the latest ``agent_runs.status``. It combines
source enablement, latest run outcome/error/stop reason, real data arrival
time, recent duration/throughput/fetch errors, success/error rates in a
configurable window, active/expired lease state and the next scheduled run.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from typing import Any

from connectors import lease, pipeline

HEALTH_STATUSES = ("healthy", "warning", "blocked", "slow", "stale", "disabled")
ERROR_STATUSES = ("failed", "timeout", "interrupted")
COMPLETED_STATUSES = ("success", "warning", "failed", "timeout", "interrupted")
# Connector stop reasons that describe a normal finish (page/item/age limit)
# rather than a degraded crawl. They must not turn a successful run into a
# warning.
NORMAL_STOP_REASONS = frozenset({
    "", "completed", "success", "last_page", "max_pages_reached",
    "limit_reached", "no_more_items", "no_new_items", "empty_page",
    "all_items_older_than_max_days",
})

DEFAULT_WINDOW_HOURS = 24.0
DEFAULT_STALE_HOURS = 24.0
DEFAULT_SLOW_MS = 60_000.0
DEFAULT_RECENT_RUN_LIMIT = 5000
DEFAULT_DATA_SCAN_LIMIT = 5000


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def window_hours() -> float:
    return max(0.01, _env_float("PROJECTX_MONITOR_WINDOW_HOURS", DEFAULT_WINDOW_HOURS))


def stale_hours() -> float:
    return max(0.01, _env_float("PROJECTX_MONITOR_STALE_HOURS", DEFAULT_STALE_HOURS))


def slow_ms() -> float:
    return max(0.0, _env_float("PROJECTX_MONITOR_SLOW_MS", DEFAULT_SLOW_MS))


def _now(value: datetime | None = None) -> datetime:
    if value is None:
        return lease.utc_now()
    parsed = lease.parse_ts(value)
    if parsed is None:
        raise ValueError("now must be a valid datetime")
    return parsed


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _parse_json(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def serialize_run(row) -> dict[str, Any]:
    """Return a run row with decoded stats/parameters and resolved stop reason."""
    item = dict(row)
    stats = _parse_json(item.get("run_stats_json"))
    parameters = _parse_json(item.get("parameters_json"))
    item["stats"] = stats
    item["parameters"] = parameters
    item["stop_reason"] = str(
        item.get("stop_reason") or stats.get("stop_reason") or ""
    )
    item["fetch_errors"] = _int(stats.get("fetch_errors"), 0)
    item["started_at"] = item.get("started_at") or item.get("created_at")
    return item


def _run_time(row: dict[str, Any]) -> datetime | None:
    return (
        lease.parse_ts(row.get("finished_at"))
        or lease.parse_ts(row.get("started_at"))
        or lease.parse_ts(row.get("created_at"))
    )


def _last_data_received_at(conn, source: str) -> datetime | None:
    latest: datetime | None = None
    raw_rows = conn.execute(
        """SELECT fetched_at, collected_at FROM raw_opportunities
            WHERE source=? ORDER BY id DESC LIMIT ?""",
        (source, DEFAULT_DATA_SCAN_LIMIT),
    ).fetchall()
    for row in raw_rows:
        for key in ("fetched_at", "collected_at"):
            parsed = lease.parse_ts(row[key])
            if parsed is not None and (latest is None or parsed > latest):
                latest = parsed
    opp_rows = conn.execute(
        """SELECT last_seen_at, updated_at, first_seen_at FROM opportunities
            WHERE source=? ORDER BY id DESC LIMIT ?""",
        (source, DEFAULT_DATA_SCAN_LIMIT),
    ).fetchall()
    for row in opp_rows:
        for key in ("last_seen_at", "updated_at", "first_seen_at"):
            parsed = lease.parse_ts(row[key])
            if parsed is not None and (latest is None or parsed > latest):
                latest = parsed
    return latest


def _lease_info(conn, source: str, now_dt: datetime) -> tuple[dict[str, Any], bool]:
    row = lease.get_lease(conn, source)
    if row is None:
        return {
            "active": False, "expired": False, "source": source,
            "owner_id": None, "run_id": None, "acquired_at": None,
            "heartbeat_at": None, "expires_at": None,
        }, False
    expires = lease.parse_ts(row.get("expires_at"))
    expired = expires is None or expires <= now_dt
    info = {
        "active": not expired,
        "expired": expired,
        "source": row.get("source"),
        "owner_id": row.get("owner_id"),
        "run_id": row.get("run_id"),
        "acquired_at": row.get("acquired_at"),
        "heartbeat_at": row.get("heartbeat_at"),
        "expires_at": row.get("expires_at"),
    }
    return info, not expired


def _blocked_stop_reason(value: str) -> bool:
    reason = str(value or "").strip().lower()
    if not reason:
        return False
    if reason in {
        "robots_disallowed", "robots_blocked", "blocked", "site_blocked",
        "access_blocked", "source_blocked", "captcha_blocked",
    }:
        return True
    if "concurrent_run_blocked" in reason:
        return False
    return "robots" in reason or "blocked" in reason


def _health_for_row(conn, source_row, now_dt: datetime) -> dict[str, Any]:
    source = source_row["source"]
    spec = pipeline.SPECS.get(source) or {}
    implemented = bool(spec.get("implemented"))
    source_enabled = bool(source_row["enabled"])

    run_rows = conn.execute(
        """SELECT * FROM agent_runs WHERE source=? ORDER BY id DESC LIMIT ?""",
        (source, DEFAULT_RECENT_RUN_LIMIT),
    ).fetchall()
    runs = [serialize_run(row) for row in run_rows]
    last_run = runs[0] if runs else None
    last_success = next(
        (run for run in runs if run.get("status") == "success"), None
    )
    last_terminal = next(
        (run for run in runs if run.get("status") in COMPLETED_STATUSES), None
    )

    cutoff = now_dt - timedelta(hours=window_hours())
    window = []
    for run in runs:
        if run.get("status") not in COMPLETED_STATUSES:
            continue
        stamp = _run_time(run)
        if stamp is not None and stamp >= cutoff:
            window.append(run)
    total_runs = len(window)
    success_count = sum(run.get("status") == "success" for run in window)
    warning_count = sum(run.get("status") == "warning" for run in window)
    error_count = sum(run.get("status") in ERROR_STATUSES for run in window)
    success_rate = round(success_count / total_runs, 3) if total_runs else 0.0
    error_rate = round(error_count / total_runs, 3) if total_runs else 0.0
    warning_rate = round(warning_count / total_runs, 3) if total_runs else 0.0

    durations = [
        _int(run.get("duration_ms")) for run in window
        if run.get("duration_ms") is not None
    ]
    last_duration = (
        _int(last_terminal.get("duration_ms"))
        if last_terminal is not None and last_terminal.get("duration_ms") is not None
        else None
    )
    average_duration = (
        round(sum(durations) / len(durations), 1) if durations else None
    )
    max_duration = max(durations) if durations else None

    pages_total = sum(_int(run.get("pages_fetched")) for run in window)
    items_total = sum(_int(run.get("items_found")) for run in window)
    fetch_errors_total = sum(_int(run.get("fetch_errors")) for run in window)
    latest_pages = _int((last_terminal or last_run or {}).get("pages_fetched"))
    latest_items = _int((last_terminal or last_run or {}).get("items_found"))
    latest_fetch_errors = _int((last_terminal or last_run or {}).get("fetch_errors"))

    lease_info, lease_active = _lease_info(conn, source, now_dt)
    active_run_row = conn.execute(
        """SELECT * FROM agent_runs WHERE source=? AND status='running'
            ORDER BY id DESC LIMIT 1""",
        (source,),
    ).fetchone()
    active_run = serialize_run(active_run_row) if active_run_row is not None else None
    if active_run is None and lease_info.get("run_id") is not None:
        row = conn.execute(
            "SELECT * FROM agent_runs WHERE id=? AND source=?",
            (int(lease_info["run_id"]), source),
        ).fetchone()
        if row is not None and row["status"] == "running":
            active_run = serialize_run(row)

    schedule_row = conn.execute(
        "SELECT * FROM connector_schedules WHERE source=?", (source,)
    ).fetchone()
    if schedule_row is not None:
        schedule = pipeline_schedule_dict(schedule_row)
    else:
        schedule = {
            "source": source, "schedule_enabled": False, "interval_seconds": None,
            "next_run_at": None, "limit": None, "max_days": None,
            "max_pages": None, "detail_limit": None,
        }
    schedule_enabled = bool(schedule.get("schedule_enabled"))

    data_dt = _last_data_received_at(conn, source)
    data_age_seconds = (
        max(0, int((now_dt - data_dt).total_seconds())) if data_dt is not None else None
    )
    stale_threshold_seconds = stale_hours() * 3600.0
    slow_threshold_ms = slow_ms()

    last_status = str((last_terminal or last_run or {}).get("status") or "")
    last_stop_reason = str(
        (last_terminal or last_run or {}).get("stop_reason")
        or ((last_terminal or last_run or {}).get("stats") or {}).get("stop_reason")
        or ""
    )
    last_error = str(
        (last_terminal or last_run or {}).get("error_message")
        or ((last_terminal or last_run or {}).get("stats") or {}).get("last_error")
        or source_row["last_error"]
        or ""
    )
    last_run_at = (
        (last_terminal or last_run or {}).get("finished_at")
        or (last_terminal or last_run or {}).get("started_at")
        or (last_terminal or last_run or {}).get("created_at")
    )
    last_success_at = (
        (last_success or {}).get("finished_at")
        or (last_success or {}).get("started_at")
        or (last_success or {}).get("created_at")
    )

    reasons: list[str] = []
    health = "healthy"
    if not implemented:
        health = "disabled"
        reasons.append("not_implemented")
    elif not source_enabled:
        health = "disabled"
        reasons.append("source_disabled")
    else:
        if lease_info["expired"]:
            reasons.append("lease_expired")
        if active_run is not None or lease_active:
            reasons.append("run_in_progress")
        blocked = _blocked_stop_reason(last_stop_reason)
        if str(source_row["status"] or "").strip().lower() == "blocked":
            blocked = True
            reasons.append("source_status_blocked")
        elif blocked:
            reasons.append(f"blocked:{last_stop_reason}")

        stale = bool(
            data_dt is not None and data_age_seconds is not None
            and data_age_seconds > stale_threshold_seconds
        )
        if stale:
            reasons.append("stale_data")

        slow = bool(
            (last_duration is not None and last_duration > slow_threshold_ms)
            or (average_duration is not None and average_duration > slow_threshold_ms)
        )
        if slow:
            reasons.append("slow_run")

        warning = False
        if last_run is None:
            warning = True
            reasons.append("no_runs_yet")
        if last_status in ERROR_STATUSES:
            warning = True
            reasons.append(f"last_run_{last_status}")
        elif last_status == "warning":
            warning = True
            reasons.append("last_run_warning")
        if last_stop_reason and last_stop_reason not in NORMAL_STOP_REASONS:
            warning = True
            reasons.append(f"stop_reason:{last_stop_reason}")
        if lease_info["expired"]:
            warning = True
        if error_count > 0:
            warning = True
            reasons.append("recent_errors")
        elif warning_count > 0:
            warning = True
            reasons.append("recent_warnings")
        if _int(schedule.get("consecutive_failures")) > 0:
            warning = True
            reasons.append("consecutive_failures")
        if data_dt is None and last_run is not None and last_status in ERROR_STATUSES:
            reasons.append("no_data_received")

        if blocked:
            health = "blocked"
        elif stale:
            health = "stale"
        elif slow:
            health = "slow"
        elif warning:
            health = "warning"
        else:
            health = "healthy"

    # Stable, unique reasons while preserving discovery order.
    reasons = list(dict.fromkeys(reasons))
    response = {
        "source": source,
        "display_name": source_row["display_name"] or source,
        "health": health,
        "status": health,
        "derived_status": health,
        "health_reasons": reasons,
        "reasons": reasons,
        "implemented": implemented,
        "enabled": source_enabled,
        "source_status": source_row["status"],
        "source_last_run_at": source_row["last_run_at"],
        "source_last_status": source_row["last_status"],
        "source_last_error": source_row["last_error"],
        "last_run": last_run,
        "last_run_at": last_run_at,
        "last_run_id": (last_run or {}).get("id"),
        "last_status": last_status,
        "last_error": last_error,
        "last_stop_reason": last_stop_reason,
        "last_success_at": last_success_at,
        "last_success_run_id": (last_success or {}).get("id"),
        "last_data_received_at": lease.format_ts(data_dt) if data_dt else None,
        "last_data_age_seconds": data_age_seconds,
        "duration_ms": last_duration,
        "recent_duration_ms": {
            "last": last_duration,
            "average": average_duration,
            "max": max_duration,
            "samples": len(durations),
        },
        "pages_fetched": latest_pages,
        "items_found": latest_items,
        "fetch_errors": latest_fetch_errors,
        "recent_stats": {
            "window_hours": window_hours(),
            "runs": total_runs,
            "success": success_count,
            "warning": warning_count,
            "errors": error_count,
            "success_rate": success_rate,
            "error_rate": error_rate,
            "warning_rate": warning_rate,
            "pages_fetched": pages_total,
            "items_found": items_total,
            "fetch_errors": fetch_errors_total,
        },
        "success_rate": success_rate,
        "error_rate": error_rate,
        "lease": lease_info,
        "lease_active": lease_active,
        "active_run": active_run,
        "schedule_enabled": schedule_enabled,
        "schedule": schedule,
        "next_run_at": schedule.get("next_run_at"),
    }
    return response


def pipeline_schedule_dict(row) -> dict[str, Any]:
    item = dict(row)
    item["schedule_enabled"] = bool(item.get("schedule_enabled"))
    return item


def get_source_health(conn, source: str, *, now: datetime | None = None) -> dict[str, Any] | None:
    if source not in pipeline.CONNECTOR_KEYS:
        return None
    pipeline.ensure_sources(conn)
    row = conn.execute(
        "SELECT * FROM connector_sources WHERE source=?", (source,)
    ).fetchone()
    if row is None:
        return None
    return _health_for_row(conn, row, _now(now))


def all_source_health(conn, *, now: datetime | None = None) -> list[dict[str, Any]]:
    pipeline.ensure_sources(conn)
    now_dt = _now(now)
    placeholders = ",".join("?" for _ in pipeline.CONNECTOR_KEYS)
    rows = conn.execute(
        f"SELECT * FROM connector_sources WHERE source IN ({placeholders}) ORDER BY source",
        tuple(pipeline.CONNECTOR_KEYS),
    ).fetchall()
    return [_health_for_row(conn, row, now_dt) for row in rows]


def monitoring_summary(conn, *, now: datetime | None = None) -> dict[str, Any]:
    from connectors import scheduler as scheduler_module

    now_dt = _now(now)
    sources = all_source_health(conn, now=now_dt)
    counts = {name: 0 for name in HEALTH_STATUSES}
    for item in sources:
        counts[item["health"]] = counts.get(item["health"], 0) + 1
    running = sum(1 for item in sources if item["lease"]["active"])
    expired = sum(1 for item in sources if item["lease"]["expired"])
    runnable_schedules = [
        item for item in sources if item["enabled"] and item["implemented"]
    ]
    next_values = [
        item["next_run_at"] for item in runnable_schedules
        if item.get("next_run_at") and item.get("schedule_enabled")
    ]
    return {
        "generated_at": lease.format_ts(now_dt),
        "scheduler_enabled": scheduler_module.scheduler_enabled(),
        "counts": counts,
        "total": len(sources),
        "enabled": sum(1 for item in sources if item["enabled"] and item["implemented"]),
        "active_leases": running,
        "expired_leases": expired,
        "next_run_at": min(next_values) if next_values else None,
        "sources": sources,
    }


def source_run_history(
    conn,
    source: str,
    *,
    page: int = 1,
    per_page: int = 20,
    limit: int | None = None,
    offset: int | None = None,
    status: str | None = None,
    trigger: str | None = None,
) -> dict[str, Any] | None:
    """Paginated run history for one source (newest first)."""
    if source not in pipeline.CONNECTOR_KEYS:
        return None
    pipeline.ensure_sources(conn)
    if _int(per_page, 20) < 1:
        raise ValueError("per_page must be >= 1")
    per_page = max(1, min(100, _int(per_page, 20)))
    if limit is not None:
        if _int(limit, 20) < 1:
            raise ValueError("limit must be >= 1")
        per_page = max(1, min(100, _int(limit, 20)))
        page = max(1, (_int(offset, 0) // per_page) + 1)
        offset_value = max(0, _int(offset, 0))
    else:
        page = max(1, _int(page, 1))
        offset_value = (page - 1) * per_page
    where = ["source=?"]
    params: list[Any] = [source]
    if status:
        where.append("status=?")
        params.append(str(status))
    if trigger:
        where.append("trigger=?")
        params.append(str(trigger))
    clause = " AND ".join(where)
    total = conn.execute(
        f"SELECT COUNT(*) FROM agent_runs WHERE {clause}", tuple(params)
    ).fetchone()[0]
    rows = conn.execute(
        f"""SELECT * FROM agent_runs WHERE {clause}
            ORDER BY id DESC LIMIT ? OFFSET ?""",
        (*params, per_page, offset_value),
    ).fetchall()
    pages = max(1, (int(total) + per_page - 1) // per_page)
    return {
        "source": source,
        "page": page,
        "per_page": per_page,
        "limit": per_page,
        "offset": offset_value,
        "pages": pages,
        "total": int(total),
        "has_more": offset_value + len(rows) < int(total),
        "runs": [serialize_run(row) for row in rows],
    }
