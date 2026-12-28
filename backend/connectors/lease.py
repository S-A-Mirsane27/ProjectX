"""Durable per-source run leases and fenced database writes.

The SQLite lease table is the cross-process guard for connector runs. Every
lease mutation uses ``BEGIN IMMEDIATE`` so claiming, heartbeating, crash
recovery, finalization and release are serialized by SQLite itself. The
in-process guard in :mod:`connectors.pipeline` remains as a fast local check.

``FencedConnection`` wraps the connection used by a running connector and
checks ownership/expiry inside the same ``BEGIN IMMEDIATE`` transaction as
each write. An expired or replaced owner therefore cannot keep mutating the
database even if its network request finishes late.
"""

from __future__ import annotations

import json
import os
import socket
import sqlite3
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

DEFAULT_LEASE_TTL_SECONDS = 120.0
MIN_LEASE_TTL_SECONDS = 0.05
MAX_LEASE_TTL_SECONDS = 86400.0
RUN_STATUSES = ("running", "success", "warning", "failed", "timeout", "interrupted")
TERMINAL_RUN_STATUSES = ("success", "warning", "failed", "timeout", "interrupted")


class LeaseLostError(RuntimeError):
    """Raised when a run no longer owns a valid, unexpired lease."""


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def format_ts(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    # Microsecond precision is required for short leased/heartbeat windows;
    # truncating to whole seconds can make a fresh lease appear expired.
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def now_iso() -> str:
    return format_ts(utc_now())


def parse_ts(value: Any) -> datetime | None:
    """Parse SQLite CURRENT_TIMESTAMP, ISO-8601 and Z timestamps as UTC."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    text = str(value).strip()
    if not text:
        return None
    if text.endswith("Z") or text.endswith("z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d"):
            try:
                parsed = datetime.strptime(text, fmt)
                break
            except ValueError:
                continue
        else:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _env_float(name: str, default: float | None = None) -> float | None:
    raw = os.getenv(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def lease_ttl_seconds(value: float | None = None) -> float:
    ttl = float(value) if value is not None else _env_float(
        "PROJECTX_LEASE_TTL_SECONDS", DEFAULT_LEASE_TTL_SECONDS
    )
    if ttl is None:
        ttl = DEFAULT_LEASE_TTL_SECONDS
    return max(MIN_LEASE_TTL_SECONDS, min(MAX_LEASE_TTL_SECONDS, ttl))


def heartbeat_interval_seconds(ttl: float, value: float | None = None) -> float:
    if value is not None:
        return max(0.01, float(value))
    env_value = _env_float("PROJECTX_HEARTBEAT_INTERVAL_SECONDS")
    if env_value is not None:
        return max(0.01, env_value)
    return max(0.02, min(30.0, float(ttl) / 3.0))


def new_owner_id() -> str:
    configured = os.getenv("PROJECTX_WORKER_ID", "").strip()
    suffix = uuid.uuid4().hex[:12]
    if configured:
        return f"{configured}:{os.getpid()}:{suffix}"
    return f"{socket.gethostname()}:{os.getpid()}:{suffix}"


def _expired(expires_at: Any, now_dt: datetime) -> bool:
    parsed = parse_ts(expires_at)
    if parsed is None:
        return True
    return parsed <= now_dt


def _begin_immediate(conn) -> None:
    # Callers use short-lived control connections; never leave an implicit
    # deferred transaction open before taking SQLite's reserved write lock.
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")


def _started_at(row) -> Any:
    keys = row.keys() if hasattr(row, "keys") else ()
    if "started_at" in keys and row["started_at"]:
        return row["started_at"]
    if "created_at" in keys:
        return row["created_at"]
    return None


def _duration_ms(start_value: Any, end_dt: datetime) -> int | None:
    start_dt = parse_ts(start_value)
    if start_dt is None:
        return None
    return max(0, int((end_dt - start_dt).total_seconds() * 1000))


def _mark_interrupted_locked(conn, row, reason: str, now_dt: datetime) -> bool:
    """Mark one still-running agent_runs row interrupted; caller holds write tx."""
    keys = row.keys() if hasattr(row, "keys") else ()
    if "status" in keys and row["status"] != "running":
        return False
    now_text = format_ts(now_dt)
    duration = _duration_ms(_started_at(row), now_dt)
    note = f"اجرای قبلی پیش از پایان قطع شد ({reason})."
    previous = str(row["error_message"] or "") if "error_message" in keys else ""
    message = (previous + " | " + note) if previous else note
    cursor = conn.execute(
        """UPDATE agent_runs
              SET status='interrupted',
                  stop_reason=?,
                  finished_at=?,
                  duration_ms=COALESCE(?, duration_ms),
                  error_message=?
            WHERE id=? AND source=? AND status='running'""",
        (
            reason[:200],
            now_text,
            duration,
            message[:1000],
            int(row["id"]),
            row["source"],
        ),
    )
    return cursor.rowcount == 1


@dataclass
class LeaseGuard:
    source: str
    owner_id: str
    run_id: int
    ttl_seconds: float
    lost: bool = False
    lost_reason: str = ""
    stop_event: Any = field(default=None, repr=False)

    def mark_lost(self, reason: str = "lease_lost") -> None:
        self.lost = True
        if not self.lost_reason:
            self.lost_reason = reason


@dataclass
class FencedConnection:
    """Connection proxy that fences every write with the current DB lease.

    Reads are passed through unchanged. The first write of a transaction takes
    ``BEGIN IMMEDIATE`` and verifies that the lease row still belongs to this
    owner/run and has not expired. Because the reserved lock excludes lease
    recovery/claim until commit or rollback, the check and the write are atomic.
    """

    _conn: sqlite3.Connection
    source: str
    owner_id: str
    run_id: int
    guard: LeaseGuard | None = None
    _fenced: bool = field(default=False, init=False, repr=False)

    def __getattr__(self, name: str):
        return getattr(self._conn, name)

    @staticmethod
    def _is_read_statement(sql: Any) -> bool:
        text = str(sql or "")
        # Strip leading whitespace and SQL comments for the keyword check.
        while True:
            stripped = text.lstrip()
            if stripped.startswith("--"):
                newline = stripped.find("\n")
                text = "" if newline < 0 else stripped[newline + 1:]
                continue
            if stripped.startswith("/*"):
                end = stripped.find("*/")
                text = "" if end < 0 else stripped[end + 2:]
                continue
            text = stripped
            break
        first = text.split(None, 1)[0].upper() if text else ""
        return first in ("SELECT", "PRAGMA", "EXPLAIN")

    def _verify_locked(self) -> None:
        if self.guard is not None and self.guard.lost:
            raise LeaseLostError(self.guard.lost_reason or "lease_lost")
        row = self._conn.execute(
            "SELECT owner_id, run_id, expires_at FROM connector_run_leases WHERE source=?",
            (self.source,),
        ).fetchone()
        now_dt = utc_now()
        valid = bool(
            row is not None
            and row[0] == self.owner_id
            and int(row[1]) == int(self.run_id)
            and not _expired(row[2], now_dt)
        )
        if not valid:
            if self.guard is not None:
                self.guard.mark_lost("lease_expired_or_replaced")
            raise LeaseLostError("lease expired, released or owned by another run")

    def _begin_fenced(self) -> None:
        self._verify_locked()
        if self._conn.in_transaction:
            # The wrapper owns transactions on this connection. A pending
            # implicit transaction would prevent BEGIN IMMEDIATE from taking
            # the reserved lock, so discard it before checking the lease.
            self._conn.rollback()
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            self._verify_locked()
        except BaseException:
            self._conn.rollback()
            raise
        self._fenced = True

    def execute(self, sql, parameters=(), *args, **kwargs):
        if self._fenced or (self._is_read_statement(sql) and not self._fenced and not self._conn.in_transaction):
            return self._conn.execute(sql, parameters, *args, **kwargs)
        if not self._fenced:
            self._begin_fenced()
        return self._conn.execute(sql, parameters, *args, **kwargs)

    def executemany(self, sql, seq_of_parameters):
        if not self._fenced:
            self._begin_fenced()
        return self._conn.executemany(sql, seq_of_parameters)

    def executescript(self, sql_script):
        if not self._fenced:
            self._begin_fenced()
        return self._conn.executescript(sql_script)

    def commit(self) -> None:
        if self._fenced:
            try:
                self._verify_locked()
            except BaseException:
                self._conn.rollback()
                self._fenced = False
                raise
            self._conn.commit()
            self._fenced = False
            return
        self._conn.commit()

    def rollback(self) -> None:
        try:
            self._conn.rollback()
        finally:
            self._fenced = False

    def close(self) -> None:
        try:
            if self._conn.in_transaction:
                self._conn.rollback()
        finally:
            self._fenced = False
            self._conn.close()


def get_lease(conn, source: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM connector_run_leases WHERE source=?", (source,)
    ).fetchone()
    return dict(row) if row is not None else None


def list_leases(conn) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM connector_run_leases ORDER BY source").fetchall()
    return [dict(row) for row in rows]


def acquire_run(
    conn,
    source: str,
    *,
    trigger: str = "manual",
    parameters: dict[str, Any] | None = None,
    owner_id: str | None = None,
    ttl_seconds: float | None = None,
    worker_id: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Atomically recover stale state, create a running agent_runs row and lease.

    Returns ``{"acquired": False, "lease": ...}`` if an unexpired lease already
    exists. No agent_runs row is created in that case.
    """
    owner = owner_id or new_owner_id()
    ttl = lease_ttl_seconds(ttl_seconds)
    now_dt = now or utc_now()
    now_text = format_ts(now_dt)
    expires_text = format_ts(now_dt + timedelta(seconds=ttl))
    params_json = json.dumps(parameters or {}, ensure_ascii=False, sort_keys=True, default=str)
    _begin_immediate(conn)
    try:
        lease_row = conn.execute(
            "SELECT * FROM connector_run_leases WHERE source=?", (source,)
        ).fetchone()
        recovered: list[int] = []
        if lease_row is not None:
            if not _expired(lease_row["expires_at"], now_dt):
                conn.rollback()
                return {
                    "acquired": False,
                    "lease": dict(lease_row),
                    "owner_id": owner,
                    "run_id": None,
                    "recovered_run_ids": [],
                }
            old = conn.execute(
                "SELECT * FROM agent_runs WHERE id=? AND source=?",
                (int(lease_row["run_id"]), source),
            ).fetchone()
            if old is not None and _mark_interrupted_locked(conn, old, "lease_expired", now_dt):
                recovered.append(int(old["id"]))
            deleted = conn.execute(
                "DELETE FROM connector_run_leases WHERE source=? AND owner_id=? AND run_id=?",
                (source, lease_row["owner_id"], int(lease_row["run_id"])),
            )
            if deleted.rowcount != 1:
                conn.rollback()
                raise LeaseLostError("failed to recover expired lease atomically")

        # Any still-running row without an active lease is an orphan from a
        # crash before cleanup; resolve it before starting a new run.
        orphans = conn.execute(
            "SELECT * FROM agent_runs WHERE source=? AND status='running' ORDER BY id",
            (source,),
        ).fetchall()
        for orphan in orphans:
            if _mark_interrupted_locked(conn, orphan, "orphaned_run_recovered", now_dt):
                recovered.append(int(orphan["id"]))

        cursor = conn.execute(
            """INSERT INTO agent_runs(
                 source, status, items_found, items_new, items_updated, error_message,
                 created_at, started_at, heartbeat_at, trigger, parameters_json, worker_id,
                 stop_reason)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                source, "running", 0, 0, 0, "",
                now_text, now_text, now_text, str(trigger or "manual"),
                params_json, worker_id or owner, "",
            ),
        )
        run_id = int(cursor.lastrowid)
        conn.execute(
            """INSERT INTO connector_run_leases(
                 source, owner_id, run_id, acquired_at, heartbeat_at, expires_at)
               VALUES(?,?,?,?,?,?)
               ON CONFLICT(source) DO UPDATE SET
                 owner_id=excluded.owner_id,
                 run_id=excluded.run_id,
                 acquired_at=excluded.acquired_at,
                 heartbeat_at=excluded.heartbeat_at,
                 expires_at=excluded.expires_at""",
            (source, owner, run_id, now_text, now_text, expires_text),
        )
        conn.commit()
        return {
            "acquired": True,
            "lease": {
                "source": source, "owner_id": owner, "run_id": run_id,
                "acquired_at": now_text, "heartbeat_at": now_text,
                "expires_at": expires_text,
            },
            "owner_id": owner,
            "run_id": run_id,
            "recovered_run_ids": recovered,
            "ttl_seconds": ttl,
        }
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise


def recover_expired_leases(
    conn, source: str | None = None, *, now: datetime | None = None
) -> list[dict[str, Any]]:
    """Recover expired leases atomically; active leases are left untouched."""
    now_dt = now or utc_now()
    _begin_immediate(conn)
    try:
        if source is None:
            rows = conn.execute("SELECT * FROM connector_run_leases ORDER BY source").fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM connector_run_leases WHERE source=?", (source,)
            ).fetchall()
        recovered: list[dict[str, Any]] = []
        for lease_row in rows:
            if not _expired(lease_row["expires_at"], now_dt):
                continue
            run_id = int(lease_row["run_id"])
            run_row = conn.execute(
                "SELECT * FROM agent_runs WHERE id=? AND source=?",
                (run_id, lease_row["source"]),
            ).fetchone()
            marked = False
            if run_row is not None:
                marked = _mark_interrupted_locked(
                    conn, run_row, "lease_expired", now_dt
                )
            deleted = conn.execute(
                "DELETE FROM connector_run_leases WHERE source=? AND owner_id=? AND run_id=?",
                (lease_row["source"], lease_row["owner_id"], run_id),
            )
            if deleted.rowcount != 1:
                raise LeaseLostError("lease changed during recovery")
            recovered.append({
                "source": lease_row["source"],
                "run_id": run_id,
                "owner_id": lease_row["owner_id"],
                "marked_interrupted": marked,
            })
        conn.commit()
        return recovered
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise


def renew_lease(
    conn,
    source: str,
    owner_id: str,
    run_id: int,
    *,
    ttl_seconds: float | None = None,
    now: datetime | None = None,
) -> bool:
    """Extend a still-valid lease owned by ``(owner_id, run_id)``."""
    ttl = lease_ttl_seconds(ttl_seconds)
    now_dt = now or utc_now()
    now_text = format_ts(now_dt)
    expires_text = format_ts(now_dt + timedelta(seconds=ttl))
    _begin_immediate(conn)
    try:
        row = conn.execute(
            "SELECT owner_id, run_id, expires_at FROM connector_run_leases WHERE source=?",
            (source,),
        ).fetchone()
        if (
            row is None
            or row["owner_id"] != owner_id
            or int(row["run_id"]) != int(run_id)
            or _expired(row["expires_at"], now_dt)
        ):
            conn.rollback()
            return False
        run = conn.execute(
            "SELECT id FROM agent_runs WHERE id=? AND source=? AND status='running'",
            (int(run_id), source),
        ).fetchone()
        if run is None:
            conn.rollback()
            return False
        updated = conn.execute(
            """UPDATE connector_run_leases
                  SET heartbeat_at=?, expires_at=?
                WHERE source=? AND owner_id=? AND run_id=?""",
            (now_text, expires_text, source, owner_id, int(run_id)),
        )
        if updated.rowcount != 1:
            conn.rollback()
            return False
        conn.execute(
            "UPDATE agent_runs SET heartbeat_at=? WHERE id=? AND source=? AND status='running'",
            (now_text, int(run_id), source),
        )
        conn.commit()
        return True
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise


def renew_lease_for_run(
    source: str, owner_id: str, run_id: int, *, ttl_seconds: float | None = None
) -> bool:
    """Open a short-lived connection and renew one lease (heartbeat helper)."""
    import database

    conn = database.get_connection()
    try:
        return renew_lease(conn, source, owner_id, run_id, ttl_seconds=ttl_seconds)
    finally:
        conn.close()


def finalize_run(
    conn,
    source: str,
    owner_id: str,
    run_id: int,
    *,
    result: dict[str, Any],
    duration_ms: int | None = None,
    status: str | None = None,
    stop_reason: str | None = None,
    error: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Finalize a run and release its lease atomically, only for the valid owner.

    Raises :class:`LeaseLostError` without writing anything when the lease is
    missing, expired, owned by another run, or its run row is no longer running.
    """
    now_dt = now or utc_now()
    now_text = format_ts(now_dt)
    _begin_immediate(conn)
    try:
        lease_row = conn.execute(
            "SELECT owner_id, run_id, expires_at FROM connector_run_leases WHERE source=?",
            (source,),
        ).fetchone()
        if (
            lease_row is None
            or lease_row["owner_id"] != owner_id
            or int(lease_row["run_id"]) != int(run_id)
            or _expired(lease_row["expires_at"], now_dt)
        ):
            conn.rollback()
            raise LeaseLostError("cannot finalize: lease lost or expired")
        run_row = conn.execute(
            "SELECT * FROM agent_runs WHERE id=? AND source=?",
            (int(run_id), source),
        ).fetchone()
        if run_row is None or run_row["status"] != "running":
            conn.rollback()
            raise LeaseLostError("cannot finalize: run is no longer running")

        stats = dict(result.get("stats") or {})
        final_status = str(status or result.get("status") or "failed")
        if final_status not in TERMINAL_RUN_STATUSES:
            final_status = "failed"
        if not stop_reason:
            stop_reason = str(
                stats.get("stop_reason")
                or {
                    "success": "completed",
                    "warning": "warning",
                    "failed": "failed",
                    "timeout": "timeout",
                    "interrupted": "cancelled",
                }.get(final_status, final_status)
            )
        stop_reason = str(stop_reason or "")[:200]
        stats["stop_reason"] = stop_reason
        if error is None:
            error = str(result.get("error") or "")
        error = str(error or "")
        if final_status in ("failed", "timeout", "interrupted"):
            stats["last_error"] = stats.get("last_error") or error[:500]
        if duration_ms is None:
            duration_ms = _duration_ms(_started_at(run_row), now_dt)
        stats_json = json.dumps(stats, ensure_ascii=False, default=str)

        updated_run = conn.execute(
            """UPDATE agent_runs SET
                 status=?, items_found=?, items_new=?, items_updated=?, error_message=?,
                 items_failed=?, items_duplicate=?, items_skipped=?, pages_fetched=?,
                 run_stats_json=?, duration_ms=?, finished_at=?, heartbeat_at=?,
                 stop_reason=?
               WHERE id=? AND source=? AND status='running'""",
            (
                final_status,
                int(result.get("items_found", 0) or 0),
                int(result.get("items_new", 0) or 0),
                int(result.get("items_updated", 0) or 0),
                error[:1000],
                int(result.get("items_failed", 0) or 0),
                int(result.get("items_duplicate", 0) or 0),
                int(result.get("items_skipped", 0) or 0),
                int(stats.get("pages_fetched", 0) or 0),
                stats_json,
                int(duration_ms) if duration_ms is not None else None,
                now_text,
                now_text,
                stop_reason,
                int(run_id),
                source,
            ),
        )
        if updated_run.rowcount != 1:
            conn.rollback()
            raise LeaseLostError("cannot finalize: run update lost ownership")
        conn.execute(
            """UPDATE connector_sources
                  SET last_run_at=CURRENT_TIMESTAMP,
                      last_status=?,
                      last_error=?,
                      updated_at=CURRENT_TIMESTAMP
                WHERE source=?""",
            (final_status, error[:500], source),
        )
        deleted = conn.execute(
            "DELETE FROM connector_run_leases WHERE source=? AND owner_id=? AND run_id=?",
            (source, owner_id, int(run_id)),
        )
        if deleted.rowcount != 1:
            conn.rollback()
            raise LeaseLostError("cannot finalize: lease release lost ownership")
        conn.commit()
        return {
            "run_id": int(run_id),
            "status": final_status,
            "stop_reason": stop_reason,
            "duration_ms": duration_ms,
            "finished_at": now_text,
        }
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise


def release_lease(
    conn,
    source: str,
    owner_id: str,
    run_id: int,
    *,
    now: datetime | None = None,
) -> bool:
    """Release a still-valid, owned lease without touching the run row."""
    now_dt = now or utc_now()
    _begin_immediate(conn)
    try:
        row = conn.execute(
            "SELECT owner_id, run_id, expires_at FROM connector_run_leases WHERE source=?",
            (source,),
        ).fetchone()
        if (
            row is None
            or row["owner_id"] != owner_id
            or int(row["run_id"]) != int(run_id)
            or _expired(row["expires_at"], now_dt)
        ):
            conn.rollback()
            return False
        deleted = conn.execute(
            "DELETE FROM connector_run_leases WHERE source=? AND owner_id=? AND run_id=?",
            (source, owner_id, int(run_id)),
        )
        if deleted.rowcount != 1:
            conn.rollback()
            return False
        conn.commit()
        return True
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise
