"""Standalone, opt-in asyncio scheduler for implemented connectors.

The scheduler uses only the Python standard library plus the local connector
pipeline/lease helpers. It has no FastAPI, Uvicorn, APScheduler, Celery, Redis
or other external service dependency.

Activation requires BOTH:

* explicit environment opt-in: ``PROJECTX_SCHEDULER_ENABLED=1`` (default off);
* a per-source schedule row with ``schedule_enabled=1`` (default off) for an
  implemented, enabled connector.

Only due schedules are selected. Runs are strictly sequential, each source is
claimed atomically before execution, and next_run_at is always derived from
the current completion time (never from an overdue timestamp), so restarting
the process cannot trigger a catch-up storm of missed intervals.
"""

from __future__ import annotations

import asyncio
import inspect
import os
import random
import time
from datetime import datetime, timedelta
from typing import Any, Callable, Mapping

from . import lease

SCHEDULER_ENABLED_ENV = "PROJECTX_SCHEDULER_ENABLED"
SCHEDULER_RUN_TIMEOUT_ENV = "PROJECTX_SCHEDULER_RUN_TIMEOUT_SECONDS"
SCHEDULER_POLL_INTERVAL_ENV = "PROJECTX_SCHEDULER_POLL_SECONDS"

DEFAULT_RUN_TIMEOUT_SECONDS = 900.0
DEFAULT_POLL_INTERVAL_SECONDS = 5.0
MIN_POLL_INTERVAL_SECONDS = 0.05

MAX_INTERVAL_SECONDS = 30 * 24 * 3600
MAX_JITTER_SECONDS = 24 * 3600
MAX_BACKOFF_SECONDS = 7 * 24 * 3600

TRUTHY = ("1", "true", "yes", "on")
RUN_PARAMETER_FIELDS = ("limit", "max_days", "max_pages", "detail_limit")
SCHEDULE_PUBLIC_FIELDS = (
    "source", "schedule_enabled", "interval_seconds", "next_run_at",
    "limit", "max_days", "max_pages", "detail_limit",
    "jitter_seconds", "backoff_base_seconds", "backoff_max_seconds",
    "consecutive_failures", "last_scheduled_at", "updated_at",
)


class ScheduleValidationError(ValueError):
    """Invalid schedule or run parameter value."""


def _env_mapping(env: Mapping[str, str] | None) -> Mapping[str, str]:
    return os.environ if env is None else env


def scheduler_enabled(env: Mapping[str, str] | None = None) -> bool:
    """Global scheduler opt-in from an explicit environment variable."""
    raw = _env_mapping(env).get(SCHEDULER_ENABLED_ENV, "")
    return str(raw).strip().lower() in TRUTHY


def _env_float(env: Mapping[str, str] | None, name: str, default: float) -> float:
    raw = _env_mapping(env).get(name, "")
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def run_timeout_seconds(value: float | None = None,
                        env: Mapping[str, str] | None = None) -> float:
    if value is None:
        value = _env_float(env, SCHEDULER_RUN_TIMEOUT_ENV, DEFAULT_RUN_TIMEOUT_SECONDS)
    value = float(value)
    if value <= 0:
        return DEFAULT_RUN_TIMEOUT_SECONDS
    return value


def poll_interval_seconds(value: float | None = None,
                          env: Mapping[str, str] | None = None) -> float:
    if value is None:
        value = _env_float(env, SCHEDULER_POLL_INTERVAL_ENV, DEFAULT_POLL_INTERVAL_SECONDS)
    return max(MIN_POLL_INTERVAL_SECONDS, float(value))


def _now(now: datetime | None = None) -> datetime:
    if now is None:
        return lease.utc_now()
    parsed = lease.parse_ts(now)
    if parsed is None:
        raise ValueError("now must be a valid datetime")
    return parsed


def _as_int(name: str, value: Any, *, minimum: int = 0,
            maximum: int | None = None) -> int:
    if isinstance(value, bool) or value is None:
        raise ScheduleValidationError(f"{name} must be an integer")
    if isinstance(value, float) and not value.is_integer():
        raise ScheduleValidationError(f"{name} must be an integer")
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        raise ScheduleValidationError(f"{name} must be an integer") from None
    if parsed < minimum:
        raise ScheduleValidationError(f"{name} must be >= {minimum}")
    if maximum is not None and parsed > maximum:
        raise ScheduleValidationError(f"{name} must be <= {maximum}")
    return parsed


def _normalize_optional_ts(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str) and not value.strip():
        return None
    parsed = lease.parse_ts(value)
    if parsed is None:
        raise ScheduleValidationError("next_run_at must be a valid ISO-8601 time")
    return lease.format_ts(parsed)


def _begin_immediate(conn) -> None:
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")


def _ensure_registry(conn) -> None:
    # Lazy import keeps module import light; pipeline seeds every implemented
    # connector's default-off schedule row.
    from . import pipeline

    pipeline.ensure_sources(conn)


def get_schedule(conn, source: str) -> dict[str, Any] | None:
    row = conn.execute(
        """SELECT cs.*, s.display_name, s.enabled AS source_enabled,
                  s.status AS source_status
             FROM connector_schedules cs
             LEFT JOIN connector_sources s ON s.source=cs.source
            WHERE cs.source=?""",
        (source,),
    ).fetchone()
    return dict(row) if row is not None else None


def _decorate_schedule(
    row: Mapping[str, Any],
    *,
    now: datetime | None = None,
    scheduler_on: bool | None = None,
) -> dict[str, Any]:
    from . import pipeline

    now_dt = _now(now)
    item = dict(row)
    spec = pipeline.SPECS.get(item["source"]) or {}
    item["implemented"] = bool(spec.get("implemented"))
    item["source_enabled"] = bool(item.get("source_enabled"))
    item["scheduler_enabled"] = (
        scheduler_enabled() if scheduler_on is None else bool(scheduler_on)
    )
    item["schedule_enabled"] = bool(item.get("schedule_enabled"))
    item["enabled"] = item["schedule_enabled"]
    item["runnable"] = bool(
        item["implemented"] and item["source_enabled"] and item["schedule_enabled"]
    )
    next_dt = lease.parse_ts(item.get("next_run_at"))
    item["due"] = bool(
        item["runnable"] and (next_dt is None or next_dt <= now_dt)
    )
    item["parameters"] = {
        "limit": item.get("limit"),
        "max_days": item.get("max_days"),
        "max_pages": item.get("max_pages"),
        "detail_limit": item.get("detail_limit"),
    }
    if item["implemented"]:
        try:
            effective = pipeline.normalize_run_parameters(
                item["source"],
                limit=item.get("limit"),
                max_days=item.get("max_days"),
                max_pages=item.get("max_pages"),
                detail_limit=item.get("detail_limit"),
            )
            if effective.get("max_pages") is None:
                effective["max_pages"] = max(
                    1, int(spec.get("default_max_pages") or 1)
                )
            item["effective_parameters"] = effective
        except Exception:  # noqa: BLE001 - display existing bad config without crashing
            item["effective_parameters"] = item["parameters"]
    else:
        item["effective_parameters"] = item["parameters"]
    return item


def list_schedules(
    conn, *, now: datetime | None = None, env: Mapping[str, str] | None = None
) -> list[dict[str, Any]]:
    _ensure_registry(conn)
    rows = conn.execute(
        """SELECT cs.*, s.display_name, s.enabled AS source_enabled,
                  s.status AS source_status
             FROM connector_schedules cs
             LEFT JOIN connector_sources s ON s.source=cs.source
            ORDER BY cs.source"""
    ).fetchall()
    scheduler_on = scheduler_enabled(env)
    return [
        _decorate_schedule(dict(row), now=now, scheduler_on=scheduler_on)
        for row in rows
    ]


def _validate_run_settings(source: str, merged: dict[str, Any]) -> dict[str, int | None]:
    from . import pipeline

    try:
        return pipeline.normalize_run_parameters(
            source,
            limit=merged.get("limit"),
            max_days=merged.get("max_days"),
            max_pages=merged.get("max_pages"),
            detail_limit=merged.get("detail_limit"),
        )
    except ValueError as exc:
        raise ScheduleValidationError(str(exc)) from None


def update_schedule(conn, source: str, **updates: Any) -> dict[str, Any]:
    """Validate and atomically update one source's schedule settings.

    Supported fields: schedule_enabled (or enabled), interval_seconds, limit,
    max_days, max_pages, detail_limit, jitter_seconds, backoff_base_seconds,
    backoff_max_seconds, next_run_at. Run parameters are clamped to the
    connector's real caps by ``pipeline.normalize_run_parameters``.
    """
    from . import pipeline

    if source not in pipeline.CONNECTOR_KEYS:
        raise KeyError(source)
    _ensure_registry(conn)
    _begin_immediate(conn)
    try:
        row = conn.execute(
            "SELECT * FROM connector_schedules WHERE source=?", (source,)
        ).fetchone()
        if row is None:
            conn.rollback()
            raise KeyError(source)
        current = dict(row)
        merged = dict(current)

        enabled_changed = False
        new_enabled = bool(current["schedule_enabled"])
        if "enabled" in updates and "schedule_enabled" not in updates:
            updates["schedule_enabled"] = updates["enabled"]
        if "schedule_enabled" in updates:
            raw_enabled = updates["schedule_enabled"]
            if not isinstance(raw_enabled, bool):
                if isinstance(raw_enabled, int) and raw_enabled in (0, 1):
                    raw_enabled = bool(raw_enabled)
                else:
                    conn.rollback()
                    raise ScheduleValidationError("schedule_enabled must be boolean")
            enabled_changed = raw_enabled != new_enabled
            new_enabled = raw_enabled

        if "interval_seconds" in updates:
            merged["interval_seconds"] = _as_int(
                "interval_seconds", updates["interval_seconds"],
                minimum=1, maximum=MAX_INTERVAL_SECONDS,
            )
        for name in ("jitter_seconds", "backoff_base_seconds", "backoff_max_seconds"):
            if name in updates:
                maximum = MAX_JITTER_SECONDS if name == "jitter_seconds" else MAX_BACKOFF_SECONDS
                merged[name] = _as_int(name, updates[name], minimum=0, maximum=maximum)
        if "consecutive_failures" in updates:
            merged["consecutive_failures"] = _as_int(
                "consecutive_failures", updates["consecutive_failures"],
                minimum=0, maximum=1_000_000,
            )

        for name in RUN_PARAMETER_FIELDS:
            if name in updates:
                merged[name] = updates[name]
        merged.update(_validate_run_settings(source, merged))

        explicit_next = "next_run_at" in updates
        next_run_at: str | None
        if explicit_next:
            try:
                next_run_at = _normalize_optional_ts(updates["next_run_at"])
            except ScheduleValidationError:
                conn.rollback()
                raise
        else:
            next_run_at = current.get("next_run_at")
            if new_enabled and not current["schedule_enabled"]:
                # Enabling a schedule makes it due for the next scheduler
                # cycle. After that run, next_run_at is completion + interval.
                next_run_at = lease.now_iso()
            elif not new_enabled:
                next_run_at = None

        updated_at = lease.now_iso()
        conn.execute(
            """UPDATE connector_schedules SET
                 schedule_enabled=?, interval_seconds=?, next_run_at=?,
                 "limit"=?, max_days=?, max_pages=?, detail_limit=?,
                 jitter_seconds=?, backoff_base_seconds=?, backoff_max_seconds=?,
                 consecutive_failures=?, updated_at=?
               WHERE source=?""",
            (
                1 if new_enabled else 0,
                int(merged["interval_seconds"]),
                next_run_at,
                int(merged["limit"]),
                int(merged["max_days"]),
                merged["max_pages"],
                merged["detail_limit"],
                int(merged["jitter_seconds"]),
                int(merged["backoff_base_seconds"]),
                int(merged["backoff_max_seconds"]),
                int(merged["consecutive_failures"]),
                updated_at,
                source,
            ),
        )
        conn.commit()
        return _decorate_schedule(get_schedule(conn, source))
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise


def set_schedule_enabled(conn, source: str, enabled: bool, **updates: Any) -> dict[str, Any]:
    return update_schedule(conn, source, schedule_enabled=bool(enabled), **updates)


def schedule_is_due(row: Mapping[str, Any] | None, now: datetime | None = None) -> bool:
    if not row or not row.get("schedule_enabled"):
        return False
    now_dt = _now(now)
    next_dt = lease.parse_ts(row.get("next_run_at"))
    return next_dt is None or next_dt <= now_dt


def select_due_sources(
    conn, *, now: datetime | None = None, env: Mapping[str, str] | None = None
) -> list[dict[str, Any]]:
    from . import pipeline

    now_dt = _now(now)
    scheduler_on = scheduler_enabled(env)
    _ensure_registry(conn)
    rows = conn.execute(
        """SELECT cs.*, s.display_name, s.enabled AS source_enabled,
                  s.status AS source_status
             FROM connector_schedules cs
             JOIN connector_sources s ON s.source=cs.source
            WHERE cs.schedule_enabled=1 AND s.enabled=1
            ORDER BY CASE WHEN cs.next_run_at IS NULL THEN 0 ELSE 1 END,
                     cs.next_run_at, cs.source"""
    ).fetchall()
    due: list[dict[str, Any]] = []
    implemented = set(pipeline.CONNECTOR_KEYS)
    for row in rows:
        item = dict(row)
        if item["source"] not in implemented:
            continue
        if not schedule_is_due(item, now_dt):
            continue
        due.append(_decorate_schedule(item, now=now_dt, scheduler_on=scheduler_on))
    return due


def _runnable_locked(conn, source: str, now_dt: datetime) -> dict[str, Any] | None:
    from . import pipeline

    if source not in pipeline.CONNECTOR_KEYS:
        return None
    row = conn.execute(
        """SELECT cs.*, s.display_name, s.enabled AS source_enabled,
                  s.status AS source_status
             FROM connector_schedules cs
             JOIN connector_sources s ON s.source=cs.source
            WHERE cs.source=? AND cs.schedule_enabled=1 AND s.enabled=1""",
        (source,),
    ).fetchone()
    if row is None:
        return None
    item = dict(row)
    if not schedule_is_due(item, now_dt):
        return None
    return item


def claim_due_schedule(conn, source: str, *, now: datetime | None = None) -> dict[str, Any] | None:
    """Atomically claim one due source for this scheduler process.

    The claim advances next_run_at provisionally so a second scheduler loop
    cannot pick the same source while the run is in flight. The completion
    result replaces it with the real interval/backoff/jitter schedule. If the
    process crashes mid-run, the provisional interval prevents tight retry
    loops until the lease expires/recovery handles the interrupted run.
    """
    now_dt = _now(now)
    now_text = lease.format_ts(now_dt)
    _begin_immediate(conn)
    try:
        row = _runnable_locked(conn, source, now_dt)
        if row is None:
            conn.rollback()
            return None
        interval = max(1, int(row["interval_seconds"]))
        provisional = lease.format_ts(now_dt + timedelta(seconds=interval))
        conn.execute(
            """UPDATE connector_schedules
                  SET last_scheduled_at=?, next_run_at=?, updated_at=?
                WHERE source=? AND schedule_enabled=1""",
            (now_text, provisional, now_text, source),
        )
        conn.commit()
        row["claimed_at"] = now_text
        row["previous_next_run_at"] = row.get("next_run_at")
        row["next_run_at"] = provisional
        return row
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise


def _jitter_delay(rng: Any, jitter_seconds: int) -> float:
    if jitter_seconds <= 0:
        return 0.0
    if hasattr(rng, "uniform"):
        value = float(rng.uniform(0, jitter_seconds))
    elif hasattr(rng, "random"):
        value = float(rng.random()) * float(jitter_seconds)
    elif callable(rng):
        # Injectable deterministic source: a fraction in [0, 1].
        value = float(rng()) * float(jitter_seconds)
    else:
        return 0.0
    return max(0.0, min(float(jitter_seconds), value))


def compute_next_run_at(schedule: Mapping[str, Any], result: Mapping[str, Any], *,
                        now: datetime | None = None, rng: Any = None) -> tuple[str | None, int, float]:
    """Compute bounded next_run_at, consecutive failures and delay seconds.

    Success resets failures and waits ``interval_seconds``. Any non-success
    (error/timeout/interrupted/warning) increments failures and applies
    bounded exponential backoff starting from ``backoff_base_seconds`` and
    capped at ``backoff_max_seconds``. Jitter adds a non-negative bounded
    offset in ``[0, jitter_seconds]``. A lease-blocked skip does not count as
    a failure and retries after a bounded short delay.
    """
    now_dt = _now(now)
    rng = rng or random
    interval = max(1, int(schedule.get("interval_seconds") or 1))
    failures = int(schedule.get("consecutive_failures") or 0)
    jitter_seconds = max(0, int(schedule.get("jitter_seconds") or 0))
    backoff_base = max(0, int(schedule.get("backoff_base_seconds") or 0))
    backoff_max = max(0, int(schedule.get("backoff_max_seconds") or 0))
    status = str(result.get("status") or "failed")

    if status == "skipped" and result.get("blocked"):
        delay = float(interval)
        if backoff_base > 0:
            delay = min(delay, float(backoff_base))
        delay = max(1.0, delay)
        jitter = _jitter_delay(rng, jitter_seconds)
        next_at = lease.format_ts(now_dt + timedelta(seconds=delay + jitter))
        return next_at, failures, delay + jitter

    if status == "success":
        failures = 0
        delay = float(interval)
    else:
        failures += 1
        exponent = min(max(0, failures - 1), 20)
        if backoff_base > 0:
            raw_delay = float(backoff_base) * (2 ** exponent)
            delay = min(float(backoff_max), raw_delay) if backoff_max > 0 else 0.0
        else:
            delay = 0.0
        if backoff_max > 0:
            delay = min(delay, float(backoff_max))
    jitter = _jitter_delay(rng, jitter_seconds)
    total = max(0.0, delay + jitter)
    next_at = lease.format_ts(now_dt + timedelta(seconds=total))
    return next_at, failures, total


def apply_run_result(conn, source: str, result: Mapping[str, Any], *,
                     now: datetime | None = None, rng: Any = None) -> dict[str, Any] | None:
    """Atomically persist the completion outcome onto the schedule row."""
    now_dt = _now(now)
    _begin_immediate(conn)
    try:
        row = conn.execute(
            "SELECT * FROM connector_schedules WHERE source=?", (source,)
        ).fetchone()
        if row is None:
            conn.rollback()
            return None
        schedule = dict(row)
        if not schedule["schedule_enabled"]:
            conn.execute(
                """UPDATE connector_schedules
                      SET next_run_at=NULL, updated_at=?
                    WHERE source=?""",
                (lease.format_ts(now_dt), source),
            )
            conn.commit()
            return get_schedule(conn, source)
        next_at, failures, _delay = compute_next_run_at(
            schedule, result, now=now_dt, rng=rng,
        )
        conn.execute(
            """UPDATE connector_schedules
                  SET consecutive_failures=?, next_run_at=?, updated_at=?
                WHERE source=?""",
            (failures, next_at, lease.format_ts(now_dt), source),
        )
        conn.commit()
        return get_schedule(conn, source)
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise


def next_due_delay(conn, *, now: datetime | None = None,
                   poll_interval: float | None = None) -> float:
    """Seconds until the next runnable schedule (or the bounded idle poll)."""
    from . import pipeline

    now_dt = _now(now)
    poll = poll_interval_seconds(poll_interval)
    rows = conn.execute(
        """SELECT cs.source, cs.next_run_at
             FROM connector_schedules cs
             JOIN connector_sources s ON s.source=cs.source
            WHERE cs.schedule_enabled=1 AND s.enabled=1"""
    ).fetchall()
    delays: list[float] = []
    for row in rows:
        if row["source"] not in pipeline.CONNECTOR_KEYS:
            continue
        next_dt = lease.parse_ts(row["next_run_at"])
        if next_dt is None:
            delays.append(0.0)
        else:
            delays.append(max(0.0, (next_dt - now_dt).total_seconds()))
    if not delays:
        return poll
    return min(poll, min(delays))


def scheduler_status(conn, *, now: datetime | None = None,
                     env: Mapping[str, str] | None = None) -> dict[str, Any]:
    now_dt = _now(now)
    schedules = list_schedules(conn, now=now_dt, env=env)
    next_values = [
        item["next_run_at"] for item in schedules
        if item["runnable"] and item.get("next_run_at")
    ]
    global_enabled = scheduler_enabled(env)
    return {
        "enabled": global_enabled,
        "global_enabled": global_enabled,
        "env_var": SCHEDULER_ENABLED_ENV,
        "server_time": lease.format_ts(now_dt),
        "next_run_at": min(next_values) if next_values else None,
        "poll_interval_seconds": poll_interval_seconds(env=env),
        "run_timeout_seconds": run_timeout_seconds(env=env),
        "sources": schedules,
    }


def _result_timeout(source: str, timeout: float) -> dict[str, Any]:
    message = f"اجرای منبع «{source}» از مهلت مجاز ({timeout} ثانیه) فراتر رفت."
    return {
        "source": source, "status": "timeout", "items_found": 0, "items_new": 0,
        "items_updated": 0, "items_failed": 0, "items_duplicate": 0,
        "items_skipped": 0, "error": message,
        "stats": {"stop_reason": "timeout", "last_error": message[:500]},
    }


def _result_failure(source: str, exc: BaseException) -> dict[str, Any]:
    message = f"خطای اجرای منبع: {type(exc).__name__}: {exc}"
    return {
        "source": source, "status": "failed", "items_found": 0, "items_new": 0,
        "items_updated": 0, "items_failed": 0, "items_duplicate": 0,
        "items_skipped": 0, "error": message,
        "stats": {"stop_reason": "source_error", "last_error": message[:500]},
    }


def _supports_kwarg(func: Callable[..., Any], name: str) -> bool:
    try:
        sig = inspect.signature(func)
    except (TypeError, ValueError):
        return False
    return any(
        p.kind == inspect.Parameter.VAR_KEYWORD or p.name == name
        for p in sig.parameters.values()
    )


def _filter_kwargs(func: Callable[..., Any], kwargs: dict[str, Any]) -> dict[str, Any]:
    try:
        sig = inspect.signature(func)
    except (TypeError, ValueError):
        return dict(kwargs)
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()):
        return dict(kwargs)
    accepted = {
        p.name for p in sig.parameters.values()
        if p.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
    }
    return {key: value for key, value in kwargs.items() if key in accepted}


class ConnectorScheduler:
    """Sequential opt-in connector scheduler.

    ``runner``, ``now``, ``sleep`` and ``rng`` are optional injection points
    for offline tests/embedding. By default the scheduler calls
    :func:`connectors.pipeline.run_source` with ``trigger="scheduler"`` and an
    enforced per-run timeout.
    """

    def __init__(
        self,
        *,
        runner: Callable[..., Any] | None = None,
        now: Callable[[], datetime] | None = None,
        sleep: Callable[[float], Any] | None = None,
        rng: Any = None,
        env: Mapping[str, str] | None = None,
        poll_interval: float | None = None,
        run_timeout: float | None = None,
        stop_event: asyncio.Event | None = None,
    ) -> None:
        self.runner = runner
        self._now_fn = now
        self._sleep_fn = sleep
        self.rng = rng or random
        self.env = env
        self.poll_interval = poll_interval
        self.run_timeout = run_timeout
        self._stop_event = stop_event or asyncio.Event()
        self._active_cycle_task: asyncio.Task | None = None
        self._controlled_cancel = False

    def _current_time(self) -> datetime:
        if self._now_fn is None:
            return lease.utc_now()
        return _now(self._now_fn())

    def _configured(self) -> bool:
        return scheduler_enabled(self.env)

    def _effective_timeout(self) -> float:
        return run_timeout_seconds(self.run_timeout, self.env)

    def _effective_poll(self) -> float:
        return poll_interval_seconds(self.poll_interval, self.env)

    def _new_db(self):
        import database

        database.init_db()
        return database.get_connection()

    async def _invoke_default_runner(self, source: str, params: dict[str, Any]) -> dict[str, Any]:
        from . import pipeline

        target = pipeline.run_source
        timeout = self._effective_timeout()
        timeout_supported = _supports_kwarg(target, "timeout")
        kwargs: dict[str, Any] = {
            "limit": int(params["limit"]),
            "max_days": int(params["max_days"]),
            "trigger": "scheduler",
        }
        if params.get("max_pages") is not None:
            kwargs["max_pages"] = int(params["max_pages"])
        if params.get("detail_limit") is not None:
            kwargs["detail_limit"] = int(params["detail_limit"])
        if timeout_supported:
            kwargs["timeout"] = timeout
            call = target(source, **_filter_kwargs(target, kwargs))
            try:
                return await call
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - isolate scheduler source failures
                return _result_failure(source, exc)
        kwargs = _filter_kwargs(target, kwargs)
        try:
            return await asyncio.wait_for(target(source, **kwargs), timeout=timeout)
        except asyncio.TimeoutError:
            return _result_timeout(source, timeout)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            return _result_failure(source, exc)

    async def _invoke_custom_runner(self, source: str, params: dict[str, Any]) -> dict[str, Any]:
        timeout = self._effective_timeout()
        kwargs: dict[str, Any] = {
            "limit": int(params["limit"]),
            "max_days": int(params["max_days"]),
            "max_pages": params.get("max_pages"),
            "detail_limit": params.get("detail_limit"),
            "trigger": "scheduler",
            "timeout": timeout,
        }
        call_kwargs = _filter_kwargs(self.runner, kwargs)
        try:
            return await asyncio.wait_for(
                self.runner(source, **call_kwargs), timeout=timeout
            )
        except asyncio.TimeoutError:
            return _result_timeout(source, timeout)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            return _result_failure(source, exc)

    async def _run_one(self, source: str, params: dict[str, Any]) -> dict[str, Any]:
        if self.runner is None:
            result = await self._invoke_default_runner(source, params)
        else:
            result = await self._invoke_custom_runner(source, params)
        if not isinstance(result, dict):
            result = _result_failure(source, TypeError("runner returned a non-dict result"))
        result.setdefault("source", source)
        return result

    async def run_cycle(self) -> dict[str, Any]:
        """Run at most one due execution per runnable source, sequentially."""
        enabled = self._configured()
        now_dt = self._current_time()
        if not enabled:
            return {
                "enabled": False, "ran": [], "results": [], "count": 0,
                "recovered": [], "server_time": lease.format_ts(now_dt),
            }
        conn = self._new_db()
        try:
            _ensure_registry(conn)
            recovered = lease.recover_expired_leases(conn)
            due = select_due_sources(conn, now=now_dt, env=self.env)
        finally:
            conn.close()

        ran: list[dict[str, Any]] = []
        for item in due:
            if self._stop_event.is_set():
                break
            source = item["source"]
            conn = self._new_db()
            try:
                claimed = claim_due_schedule(conn, source, now=self._current_time())
            finally:
                conn.close()
            if claimed is None:
                continue
            result = await self._run_one(source, claimed)
            conn = self._new_db()
            try:
                updated = apply_run_result(
                    conn, source, result,
                    now=self._current_time(), rng=self.rng,
                )
            finally:
                conn.close()
            entry = {
                "source": source,
                "status": result.get("status"),
                "run_id": result.get("run_id"),
                "result": result,
                "next_run_at": (updated or {}).get("next_run_at"),
                "consecutive_failures": (updated or {}).get("consecutive_failures"),
                "last_scheduled_at": (updated or {}).get("last_scheduled_at"),
            }
            ran.append(entry)
        return {
            "enabled": True,
            "ran": ran,
            "results": [entry["result"] for entry in ran],
            "count": len(ran),
            "recovered": recovered,
            "server_time": lease.format_ts(now_dt),
        }

    async def _wait_or_stop(self, delay: float) -> None:
        delay = max(0.0, float(delay))
        if self._stop_event.is_set():
            return
        if self._sleep_fn is not None:
            outcome = self._sleep_fn(delay)
            if inspect.isawaitable(outcome):
                await outcome
            return
        if delay <= 0:
            await asyncio.sleep(0)
            return
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=delay)
        except asyncio.TimeoutError:
            pass

    def request_shutdown(self, *, cancel_active: bool = False) -> None:
        self._stop_event.set()
        if cancel_active:
            self._controlled_cancel = True
            task = self._active_cycle_task
            if task is not None and not task.done():
                task.cancel()

    async def shutdown(self, *, cancel_active: bool = True, wait_timeout: float = 5.0) -> bool:
        """Stop scheduling; optionally cancel the in-flight run and wait for it.

        ``pipeline.run_source`` handles cancellation by finalizing the run as
        ``interrupted`` and releasing its lease before the task exits.
        """
        self.request_shutdown(cancel_active=cancel_active)
        task = self._active_cycle_task
        if task is None or task.done():
            return True
        done, _ = await asyncio.wait({task}, timeout=wait_timeout)
        return bool(done)

    async def run_forever(self, *, max_cycles: int | None = None) -> dict[str, Any]:
        """Run cycles until shutdown, cancellation, or ``max_cycles``."""
        summary: dict[str, Any] = {
            "enabled": self._configured(), "cycles": 0, "ran": [],
            "stopped": False, "last_cycle": None,
        }
        self._controlled_cancel = False
        while not self._stop_event.is_set():
            if max_cycles is not None and summary["cycles"] >= int(max_cycles):
                break
            self._controlled_cancel = False
            cycle_task = asyncio.create_task(self.run_cycle())
            self._active_cycle_task = cycle_task
            try:
                cycle = await cycle_task
            except asyncio.CancelledError:
                if self._controlled_cancel and self._stop_event.is_set():
                    break
                self._stop_event.set()
                raise
            finally:
                self._active_cycle_task = None
            summary["cycles"] += 1
            summary["last_cycle"] = cycle
            summary["ran"].extend(cycle.get("ran", []))
            summary["enabled"] = bool(cycle.get("enabled"))
            if self._stop_event.is_set():
                break
            if max_cycles is not None and summary["cycles"] >= int(max_cycles):
                break
            if cycle.get("enabled"):
                conn = self._new_db()
                try:
                    delay = next_due_delay(
                        conn, now=self._current_time(),
                        poll_interval=self._effective_poll(),
                    )
                finally:
                    conn.close()
            else:
                delay = self._effective_poll()
            await self._wait_or_stop(delay)
        summary["stopped"] = True
        return summary


async def run_scheduler_once(**kwargs: Any) -> dict[str, Any]:
    scheduler = ConnectorScheduler(**kwargs)
    return await scheduler.run_cycle()


def run_forever(*, max_cycles: int | None = None, **kwargs: Any) -> dict[str, Any]:
    return asyncio.run(
        ConnectorScheduler(**kwargs).run_forever(max_cycles=max_cycles)
    )
