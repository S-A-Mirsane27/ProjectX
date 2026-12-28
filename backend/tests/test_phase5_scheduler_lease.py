"""Offline Phase 5 tests: durable leases, run lifecycle, scheduler monitoring.

Every test uses a temporary SQLite file via ``database.DB_PATH``; the real
``backend/projectx.db`` is never opened or modified. All connector fetch
functions are replaced with local fakes, so no network request is made.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

_TMP_ROOT = Path(tempfile.mkdtemp(prefix="projectx_phase5_import_"))
os.environ.setdefault("PROJECTX_DB_PATH", str(_TMP_ROOT / "import_placeholder.db"))

import database  # noqa: E402
import main  # noqa: E402
import monitoring  # noqa: E402
import security  # noqa: E402
from connectors import cli, lease, pipeline, scheduler  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


@contextlib.contextmanager
def _env_vars(**values):
    """Temporarily set/remove specific environment variables."""
    old = {key: os.environ.get(key) for key in values}
    try:
        for key, value in values.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = str(value)
        yield
    finally:
        for key, value in old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


class _TempDBTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="projectx_phase5_"))
        self.db_path = self.tmp / "test.db"
        self.patcher = mock.patch.object(database, "DB_PATH", self.db_path)
        self.patcher.start()
        database.init_db()
        conn = database.get_connection()
        try:
            pipeline.ensure_sources(conn)
        finally:
            conn.close()

    def tearDown(self):
        try:
            pipeline._ACTIVE_SOURCE_RUNS.clear()
        except Exception:
            pass
        self.patcher.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _open(self):
        return database.get_connection()

    # -- shared SQL helpers ------------------------------------------------

    def _insert_run(self, source, status, *, finished_at, duration_ms=5000,
                    pages_fetched=1, items_found=0, stop_reason="", error="",
                    trigger="manual", stats=None, parameters=None):
        if stats is None:
            stats = {"pages_fetched": pages_fetched}
        started_at = finished_at - timedelta(milliseconds=max(0, duration_ms or 0))
        conn = self._open()
        try:
            cur = conn.execute(
                """INSERT INTO agent_runs(
                     source, status, items_found, items_new, items_updated, error_message,
                     created_at, items_failed, items_duplicate, items_skipped, pages_fetched,
                     run_stats_json, duration_ms, finished_at, trigger,
                     started_at, heartbeat_at, stop_reason, parameters_json, worker_id)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    source, status, items_found, 0, 0, error,
                    lease.format_ts(started_at), 0, 0, 0, pages_fetched,
                    json.dumps(stats, ensure_ascii=False), duration_ms,
                    lease.format_ts(finished_at), trigger, lease.format_ts(started_at),
                    lease.format_ts(finished_at), stop_reason,
                    json.dumps(parameters or {}, ensure_ascii=False), "test-worker",
                ),
            )
            conn.commit()
            return cur.lastrowid
        finally:
            conn.close()

    def _insert_opportunity(self, conn, source, received_at, suffix):
        ts = lease.format_ts(received_at)
        conn.execute(
            """INSERT INTO opportunities(
                 source, source_project_id, title, url, content_hash,
                 first_seen_at, last_seen_at, updated_at)
               VALUES(?,?,?,?,?,?,?,?)""",
            (
                source, f"{source}-{suffix}", f"title {suffix}",
                f"https://example.test/{source}/{suffix}",
                f"hash-{source}-{suffix}", ts, ts, ts,
            ),
        )

    def _insert_raw(self, conn, source, received_at, suffix):
        ts = lease.format_ts(received_at)
        conn.execute(
            """INSERT INTO raw_opportunities(
                 source, external_id, url, raw_key, raw_hash, raw_json,
                 parse_status, collected_at, fetched_at, detail_status)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (
                source, str(suffix), f"https://example.test/{source}/{suffix}",
                f"rawkey-{source}-{suffix}", f"rawhash-{source}-{suffix}",
                "{}", "raw", ts, ts, "",
            ),
        )


class _LeaseTest(_TempDBTestCase):
    def test_acquire_blocks_second_connection_and_releases(self):
        t0 = datetime(2026, 12, 27, 10, 0, 0, tzinfo=timezone.utc)
        conn1 = self._open()
        conn2 = self._open()
        try:
            first = lease.acquire_run(
                conn1, "rgb", trigger="manual", parameters={"limit": 5},
                owner_id="owner-a", ttl_seconds=10, now=t0,
            )
            self.assertTrue(first["acquired"])
            run_id = first["run_id"]
            row = conn1.execute("SELECT * FROM agent_runs WHERE id=?", (run_id,)).fetchone()
            self.assertEqual(row["status"], "running")
            self.assertEqual(row["source"], "rgb")
            self.assertEqual(row["trigger"], "manual")
            self.assertEqual(json.loads(row["parameters_json"]), {"limit": 5})
            self.assertEqual(row["worker_id"], "owner-a")
            self.assertEqual(row["started_at"], lease.format_ts(t0))
            self.assertEqual(row["heartbeat_at"], lease.format_ts(t0))
            self.assertEqual(row["stop_reason"], "")
            stored = lease.get_lease(conn1, "rgb")
            self.assertEqual(stored["owner_id"], "owner-a")
            self.assertEqual(stored["run_id"], run_id)
            self.assertEqual(stored["acquired_at"], lease.format_ts(t0))
            self.assertEqual(stored["heartbeat_at"], lease.format_ts(t0))
            self.assertEqual(
                stored["expires_at"], lease.format_ts(t0 + timedelta(seconds=10))
            )

            # A second connection (or process) cannot acquire the same source.
            second = lease.acquire_run(
                conn2, "rgb", owner_id="owner-b", ttl_seconds=10, now=t0,
            )
            self.assertFalse(second["acquired"])
            self.assertIsNone(second["run_id"])
            self.assertEqual(second["lease"]["owner_id"], "owner-a")
            count = conn2.execute("SELECT COUNT(*) FROM agent_runs").fetchone()[0]
            self.assertEqual(count, 1)
            self.assertEqual(lease.get_lease(conn2, "rgb")["run_id"], run_id)
        finally:
            conn1.close()
            conn2.close()

    def test_independent_sources_have_independent_leases(self):
        t0 = datetime(2026, 12, 27, 10, 0, 0, tzinfo=timezone.utc)
        conn = self._open()
        try:
            a = lease.acquire_run(conn, "rgb", owner_id="a", ttl_seconds=10, now=t0)
            b = lease.acquire_run(conn, "ponisha", owner_id="b", ttl_seconds=10, now=t0)
            self.assertTrue(a["acquired"])
            self.assertTrue(b["acquired"])
            self.assertNotEqual(a["run_id"], b["run_id"])
            self.assertEqual(lease.get_lease(conn, "rgb")["owner_id"], "a")
            self.assertEqual(lease.get_lease(conn, "ponisha")["owner_id"], "b")
            # Renewing/releasing one source does not touch the other.
            self.assertTrue(lease.renew_lease(
                conn, "rgb", "a", a["run_id"], ttl_seconds=30,
                now=t0 + timedelta(seconds=5),
            ))
            self.assertTrue(lease.release_lease(
                conn, "rgb", "a", a["run_id"], now=t0 + timedelta(seconds=6),
            ))
            self.assertIsNone(lease.get_lease(conn, "rgb"))
            other = lease.get_lease(conn, "ponisha")
            self.assertIsNotNone(other)
            self.assertEqual(other["owner_id"], "b")
            self.assertEqual(other["run_id"], b["run_id"])
        finally:
            conn.close()

    def test_acquire_recovers_expired_lease_and_orphan_runs(self):
        t0 = datetime(2026, 12, 27, 10, 0, 0, tzinfo=timezone.utc)
        conn = self._open()
        try:
            first = lease.acquire_run(
                conn, "rgb", owner_id="old", ttl_seconds=10, now=t0,
            )
            old_id = first["run_id"]
            # Still active one second before expiry: rejected, nothing written.
            active = lease.acquire_run(
                conn, "rgb", owner_id="blocked", ttl_seconds=10,
                now=t0 + timedelta(seconds=9),
            )
            self.assertFalse(active["acquired"])
            # After expiry the lease is recovered atomically and old run interrupted.
            recovered_at = t0 + timedelta(seconds=11)
            second = lease.acquire_run(
                conn, "rgb", owner_id="new", ttl_seconds=10, now=recovered_at,
            )
            self.assertTrue(second["acquired"])
            self.assertEqual(second["recovered_run_ids"], [old_id])
            old_row = conn.execute(
                "SELECT * FROM agent_runs WHERE id=?", (old_id,)
            ).fetchone()
            self.assertEqual(old_row["status"], "interrupted")
            self.assertEqual(old_row["stop_reason"], "lease_expired")
            self.assertEqual(old_row["finished_at"], lease.format_ts(recovered_at))
            self.assertEqual(old_row["duration_ms"], 11000)
            self.assertIn("lease_expired", old_row["error_message"])
            # The orphan running row without a lease is resolved before a new run.
            conn.execute(
                """INSERT INTO agent_runs(source, status, created_at, started_at)
                   VALUES(?,?,?,?)""",
                ("ponisha", "running", lease.format_ts(t0), lease.format_ts(t0)),
            )
            orphan_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.commit()
            orphan_acquire = lease.acquire_run(
                conn, "ponisha", owner_id="new-p", ttl_seconds=10,
                now=t0 + timedelta(seconds=2),
            )
            self.assertTrue(orphan_acquire["acquired"])
            self.assertIn(orphan_id, orphan_acquire["recovered_run_ids"])
            orphan = conn.execute(
                "SELECT * FROM agent_runs WHERE id=?", (orphan_id,)
            ).fetchone()
            self.assertEqual(orphan["status"], "interrupted")
            self.assertEqual(orphan["stop_reason"], "orphaned_run_recovered")
            self.assertEqual(orphan["duration_ms"], 2000)
            lease_after = lease.get_lease(conn, "ponisha")
            self.assertEqual(lease_after["owner_id"], "new-p")
            self.assertEqual(lease_after["run_id"], orphan_acquire["run_id"])
        finally:
            conn.close()

    def test_recover_expired_leases_leaves_active_lease(self):
        t0 = datetime(2026, 12, 27, 10, 0, 0, tzinfo=timezone.utc)
        conn = self._open()
        try:
            active = lease.acquire_run(
                conn, "rgb", owner_id="active-owner", ttl_seconds=100, now=t0,
            )
            expired = lease.acquire_run(
                conn, "ponisha", owner_id="expired-owner", ttl_seconds=5, now=t0,
            )
            before = lease.recover_expired_leases(conn, now=t0 + timedelta(seconds=4))
            self.assertEqual(before, [])
            recovered = lease.recover_expired_leases(
                conn, now=t0 + timedelta(seconds=6)
            )
            self.assertEqual(len(recovered), 1)
            self.assertEqual(recovered[0]["source"], "ponisha")
            self.assertEqual(recovered[0]["run_id"], expired["run_id"])
            self.assertTrue(recovered[0]["marked_interrupted"])
            self.assertIsNotNone(lease.get_lease(conn, "rgb"))
            self.assertEqual(
                lease.get_lease(conn, "rgb")["run_id"], active["run_id"]
            )
            self.assertIsNone(lease.get_lease(conn, "ponisha"))
            action = conn.execute(
                "SELECT status, stop_reason, finished_at FROM agent_runs WHERE id=?",
                (expired["run_id"],),
            ).fetchone()
            self.assertEqual(action["status"], "interrupted")
            self.assertEqual(action["stop_reason"], "lease_expired")
            self.assertEqual(action["finished_at"], lease.format_ts(t0 + timedelta(seconds=6)))
            active_row = conn.execute(
                "SELECT status FROM agent_runs WHERE id=?", (active["run_id"],)
            ).fetchone()
            self.assertEqual(active_row["status"], "running")
            self.assertEqual(
                lease.recover_expired_leases(conn, now=t0 + timedelta(seconds=7)), []
            )
        finally:
            conn.close()

    def test_renew_lease_heartbeat_and_rejects_wrong_owner_or_expired(self):
        t0 = datetime(2026, 12, 27, 10, 0, 0, tzinfo=timezone.utc)
        conn = self._open()
        try:
            acquired = lease.acquire_run(
                conn, "rgb", owner_id="owner-a", ttl_seconds=10, now=t0,
            )
            run_id = acquired["run_id"]
            renewed_at = t0 + timedelta(seconds=5)
            self.assertTrue(lease.renew_lease(
                conn, "rgb", "owner-a", run_id, ttl_seconds=10, now=renewed_at,
            ))
            stored = lease.get_lease(conn, "rgb")
            self.assertEqual(stored["heartbeat_at"], lease.format_ts(renewed_at))
            self.assertEqual(
                stored["expires_at"], lease.format_ts(renewed_at + timedelta(seconds=10))
            )
            row = conn.execute(
                "SELECT heartbeat_at FROM agent_runs WHERE id=?", (run_id,)
            ).fetchone()
            self.assertEqual(row["heartbeat_at"], lease.format_ts(renewed_at))
            # Wrong owner/run and expired leases are rejected without changes.
            self.assertFalse(lease.renew_lease(
                conn, "rgb", "owner-b", run_id, ttl_seconds=10,
                now=t0 + timedelta(seconds=6),
            ))
            self.assertFalse(lease.renew_lease(
                conn, "rgb", "owner-a", run_id + 999, ttl_seconds=10,
                now=t0 + timedelta(seconds=6),
            ))
            self.assertFalse(lease.renew_lease(
                conn, "rgb", "owner-a", run_id, ttl_seconds=10,
                now=t0 + timedelta(seconds=16),
            ))
            stored = lease.get_lease(conn, "rgb")
            self.assertEqual(stored["heartbeat_at"], lease.format_ts(renewed_at))
            self.assertEqual(
                stored["expires_at"], lease.format_ts(renewed_at + timedelta(seconds=10))
            )
        finally:
            conn.close()

    def test_finalize_run_and_release_only_by_owner(self):
        t0 = datetime(2026, 12, 27, 10, 0, 0, tzinfo=timezone.utc)
        conn = self._open()
        try:
            # Wrong owner cannot release or finalize.
            first = lease.acquire_run(
                conn, "rgb", owner_id="owner-a", ttl_seconds=10, now=t0,
            )
            run_id = first["run_id"]
            self.assertFalse(lease.release_lease(
                conn, "rgb", "owner-b", run_id, now=t0 + timedelta(seconds=1)
            ))
            with self.assertRaises(lease.LeaseLostError):
                lease.finalize_run(
                    conn, "rgb", "owner-b", run_id,
                    result={"status": "success"}, now=t0 + timedelta(seconds=1),
                )
            self.assertEqual(lease.get_lease(conn, "rgb")["owner_id"], "owner-a")
            row = conn.execute(
                "SELECT status FROM agent_runs WHERE id=?", (run_id,)
            ).fetchone()
            self.assertEqual(row["status"], "running")

            # Valid owner finalizes atomically: run row + source + lease release.
            finalized = lease.finalize_run(
                conn, "rgb", "owner-a", run_id,
                result={
                    "status": "warning", "items_found": 5, "items_new": 2,
                    "items_updated": 1, "items_failed": 1, "items_duplicate": 1,
                    "items_skipped": 1, "error": "partial",
                    "stats": {"pages_fetched": 3, "stop_reason": "fetch_error"},
                },
                now=t0 + timedelta(seconds=2),
            )
            self.assertEqual(finalized["status"], "warning")
            self.assertEqual(finalized["stop_reason"], "fetch_error")
            self.assertEqual(finalized["duration_ms"], 2000)
            row = conn.execute(
                "SELECT * FROM agent_runs WHERE id=?", (run_id,)
            ).fetchone()
            self.assertEqual(row["status"], "warning")
            self.assertEqual(row["items_found"], 5)
            self.assertEqual(row["items_new"], 2)
            self.assertEqual(row["items_updated"], 1)
            self.assertEqual(row["items_failed"], 1)
            self.assertEqual(row["items_duplicate"], 1)
            self.assertEqual(row["items_skipped"], 1)
            self.assertEqual(row["pages_fetched"], 3)
            self.assertEqual(row["error_message"], "partial")
            self.assertEqual(row["stop_reason"], "fetch_error")
            self.assertEqual(row["duration_ms"], 2000)
            self.assertEqual(row["finished_at"], lease.format_ts(t0 + timedelta(seconds=2)))
            source_row = conn.execute(
                "SELECT last_status, last_error FROM connector_sources WHERE source='rgb'"
            ).fetchone()
            self.assertEqual(source_row["last_status"], "warning")
            self.assertEqual(source_row["last_error"], "partial")
            self.assertIsNone(lease.get_lease(conn, "rgb"))
            with self.assertRaises(lease.LeaseLostError):
                lease.finalize_run(
                    conn, "rgb", "owner-a", run_id,
                    result={"status": "success"}, now=t0 + timedelta(seconds=3),
                )
            self.assertFalse(lease.release_lease(
                conn, "rgb", "owner-a", run_id, now=t0 + timedelta(seconds=3)
            ))

            # release_lease works only for live owned leases.
            second = lease.acquire_run(
                conn, "ponisha", owner_id="owner-p", ttl_seconds=10, now=t0,
            )
            self.assertFalse(lease.release_lease(
                conn, "ponisha", "owner-x", second["run_id"],
                now=t0 + timedelta(seconds=1),
            ))
            self.assertFalse(lease.release_lease(
                conn, "ponisha", "owner-p", second["run_id"],
                now=t0 + timedelta(seconds=11),
            ))
            self.assertTrue(lease.release_lease(
                conn, "ponisha", "owner-p", second["run_id"],
                now=t0 + timedelta(seconds=2),
            ))
            self.assertIsNone(lease.get_lease(conn, "ponisha"))
        finally:
            conn.close()

    def test_fenced_connection_blocks_expired_commit_and_replaced_owner(self):
        t0 = datetime(2026, 12, 27, 10, 0, 0, tzinfo=timezone.utc)
        conn = self._open()
        try:
            acquired = lease.acquire_run(
                conn, "rgb", owner_id="owner-a", ttl_seconds=0.2, now=lease.utc_now(),
            )
            wrapped = lease.FencedConnection(
                conn, "rgb", "owner-a", acquired["run_id"],
            )
            notes_before = conn.execute(
                "SELECT notes FROM connector_sources WHERE source='rgb'"
            ).fetchone()["notes"]
            # First write checks the lease then opens a write transaction...
            wrapped.execute(
                "UPDATE connector_sources SET notes='uncommitted' WHERE source='rgb'"
            )
            time.sleep(0.3)
            # ...but a commit after expiry is fenced and rolled back.
            with self.assertRaises(lease.LeaseLostError):
                wrapped.commit()
            wrapped.close()
            check = self._open()
            try:
                notes_after = check.execute(
                    "SELECT notes FROM connector_sources WHERE source='rgb'"
                ).fetchone()["notes"]
                self.assertEqual(notes_after, notes_before)
            finally:
                check.close()
        finally:
            conn.close()

    def test_fenced_connection_blocks_write_by_expired_owner(self):
        conn = self._open()
        ttl = 0.15
        acquired = lease.acquire_run(
            conn, "rgb", owner_id="owner-a", ttl_seconds=ttl, now=lease.utc_now(),
        )
        guard = lease.LeaseGuard("rgb", "owner-a", acquired["run_id"], ttl)
        wrapped = lease.FencedConnection(
            conn, "rgb", "owner-a", acquired["run_id"], guard,
        )
        try:
            time.sleep(0.25)
            with self.assertRaises(lease.LeaseLostError):
                wrapped.execute(
                    "UPDATE connector_sources SET notes='expired-write' WHERE source='rgb'"
                )
            self.assertTrue(guard.lost)
            self.assertTrue(guard.lost_reason)
        finally:
            wrapped.close()
        check = self._open()
        try:
            notes = check.execute(
                "SELECT notes FROM connector_sources WHERE source='rgb'"
            ).fetchone()["notes"]
            self.assertNotEqual(notes, "expired-write")
            self.assertIsNotNone(lease.get_lease(check, "rgb"))
        finally:
            check.close()

    def test_replaced_owner_is_fenced_and_cannot_finalize(self):
        conn1 = self._open()
        wrapped = None
        try:
            first = lease.acquire_run(
                conn1, "rgb", owner_id="owner-old", ttl_seconds=0.15,
                now=lease.utc_now(),
            )
            guard = lease.LeaseGuard("rgb", "owner-old", first["run_id"], 0.15)
            wrapped = lease.FencedConnection(
                conn1, "rgb", "owner-old", first["run_id"], guard,
            )
            time.sleep(0.25)
            conn2 = self._open()
            try:
                second = lease.acquire_run(
                    conn2, "rgb", owner_id="owner-new", ttl_seconds=60,
                    now=lease.utc_now(),
                )
                self.assertTrue(second["acquired"])
                self.assertEqual(second["recovered_run_ids"], [first["run_id"]])
                self.assertNotEqual(second["run_id"], first["run_id"])
                old_row = conn2.execute(
                    "SELECT status, stop_reason FROM agent_runs WHERE id=?",
                    (first["run_id"],),
                ).fetchone()
                self.assertEqual(old_row["status"], "interrupted")
                self.assertEqual(old_row["stop_reason"], "lease_expired")
                with self.assertRaises(lease.LeaseLostError):
                    wrapped.execute(
                        "UPDATE connector_sources SET notes='stale-owner' WHERE source='rgb'"
                    )
                self.assertTrue(guard.lost)
                with self.assertRaises(lease.LeaseLostError):
                    lease.finalize_run(
                        conn2, "rgb", "owner-old", first["run_id"],
                        result={"status": "success"}, now=lease.utc_now(),
                    )
                lease_row = lease.get_lease(conn2, "rgb")
                self.assertEqual(lease_row["owner_id"], "owner-new")
                self.assertEqual(lease_row["run_id"], second["run_id"])
                new_row = conn2.execute(
                    "SELECT status FROM agent_runs WHERE id=?", (second["run_id"],)
                ).fetchone()
                self.assertEqual(new_row["status"], "running")
                notes = conn2.execute(
                    "SELECT notes FROM connector_sources WHERE source='rgb'"
                ).fetchone()["notes"]
                self.assertNotEqual(notes, "stale-owner")
            finally:
                conn2.close()
        finally:
            if wrapped is not None:
                wrapped.close()
            else:
                conn1.close()

    def test_cross_process_acquire_serializes_on_same_source(self):
        child = (
            "import json, sys\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "import database\n"
            "from connectors import lease\n"
            "conn = database.get_connection()\n"
            "try:\n"
            "    res = lease.acquire_run(conn, 'rgb', owner_id=sys.argv[2], ttl_seconds=30)\n"
            "    print(json.dumps({'acquired': bool(res.get('acquired')),"
            " 'run_id': res.get('run_id'), 'owner_id': res.get('owner_id')}))\n"
            "finally:\n"
            "    conn.close()\n"
        )
        env = dict(os.environ)
        env["PROJECTX_DB_PATH"] = str(self.db_path)
        env["PYTHONIOENCODING"] = "utf-8"
        procs = [
            subprocess.Popen(
                [sys.executable, "-c", child, str(BACKEND_DIR), owner],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                encoding="utf-8", env=env, cwd=str(BACKEND_DIR),
            )
            for owner in ("proc-one", "proc-two")
        ]
        outputs = []
        for proc in procs:
            stdout, stderr = proc.communicate(timeout=30)
            self.assertEqual(proc.returncode, 0, stderr)
            lines = [line for line in stdout.strip().splitlines() if line.strip()]
            self.assertTrue(lines, stderr)
            outputs.append(json.loads(lines[-1]))
        winners = [item for item in outputs if item["acquired"]]
        losers = [item for item in outputs if not item["acquired"]]
        self.assertEqual(len(winners), 1, outputs)
        self.assertEqual(len(losers), 1, outputs)
        self.assertIsNone(losers[0]["run_id"])
        winner = winners[0]
        conn = self._open()
        try:
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM agent_runs WHERE source='rgb'").fetchone()[0],
                1,
            )
            row = conn.execute(
                "SELECT status FROM agent_runs WHERE id=?", (winner["run_id"],)
            ).fetchone()
            self.assertEqual(row["status"], "running")
            stored = lease.get_lease(conn, "rgb")
            self.assertEqual(stored["owner_id"], winner["owner_id"])
            self.assertEqual(stored["run_id"], winner["run_id"])
        finally:
            conn.close()


class _PipelineLifecycleTest(_TempDBTestCase):
    def test_success_creates_running_row_then_finalizes_and_releases_lease(self):
        calls = []
        observed = {}

        async def fake_fetch(key, **kwargs):
            calls.append({"key": key, **kwargs})
            conn = self._open()
            try:
                rows = conn.execute(
                    "SELECT * FROM agent_runs WHERE source='rgb'"
                ).fetchall()
                observed["rows"] = [dict(row) for row in rows]
                observed["lease"] = lease.get_lease(conn, "rgb")
                observed["intruder"] = lease.acquire_run(
                    conn, "rgb", owner_id="intruder", ttl_seconds=60,
                )
            finally:
                conn.close()
            return [], "", {"pages_fetched": 2}

        with mock.patch.object(pipeline, "fetch_source", new=fake_fetch):
            result = asyncio.run(pipeline.run_source(
                "rgb", limit=10, max_days=5, max_pages=99,
                trigger="test", detail_limit=0,
            ))
        self.assertEqual(result["source"], "rgb")
        self.assertEqual(result["status"], "success")
        self.assertIsInstance(result["run_id"], int)
        self.assertEqual(result["stats"]["pages_fetched"], 2)
        self.assertEqual(result["stats"]["stop_reason"], "completed")
        self.assertEqual(result["error"], "")
        self.assertEqual(calls[0]["key"], "rgb")
        self.assertEqual(calls[0]["limit"], 10)
        self.assertEqual(calls[0]["max_days"], 5)
        self.assertEqual(calls[0]["max_pages"], 7)  # clamped to rgb cap
        self.assertEqual(calls[0]["detail_limit"], 0)
        # While fetch was running, the run row and lease already existed.
        self.assertEqual(len(observed["rows"]), 1)
        running = observed["rows"][0]
        self.assertEqual(running["status"], "running")
        self.assertEqual(running["trigger"], "test")
        self.assertTrue(running["started_at"])
        self.assertTrue(running["heartbeat_at"])
        self.assertTrue(running["worker_id"])
        params = json.loads(running["parameters_json"])
        self.assertEqual(
            {k: params[k] for k in ("limit", "max_days", "max_pages", "detail_limit")},
            {"limit": 10, "max_days": 5, "max_pages": 7, "detail_limit": 0},
        )
        self.assertEqual(observed["lease"]["run_id"], running["id"])
        self.assertEqual(observed["lease"]["owner_id"], running["worker_id"])
        self.assertFalse(observed["intruder"]["acquired"])
        self.assertIsNone(observed["intruder"]["run_id"])
        # Finalized run row, source row updated, lease released.
        conn = self._open()
        try:
            row = conn.execute(
                "SELECT * FROM agent_runs WHERE id=?", (result["run_id"],)
            ).fetchone()
            self.assertEqual(row["status"], "success")
            self.assertEqual(row["stop_reason"], "completed")
            self.assertEqual(row["pages_fetched"], 2)
            self.assertEqual(row["trigger"], "test")
            self.assertEqual(row["error_message"], "")
            self.assertGreaterEqual(row["duration_ms"], 0)
            self.assertTrue(row["finished_at"])
            stats = json.loads(row["run_stats_json"])
            self.assertEqual(stats["pages_fetched"], 2)
            self.assertEqual(stats["stop_reason"], "completed")
            source_row = conn.execute(
                "SELECT last_status, last_error FROM connector_sources WHERE source='rgb'"
            ).fetchone()
            self.assertEqual(source_row["last_status"], "success")
            self.assertEqual(source_row["last_error"], "")
            self.assertIsNone(lease.get_lease(conn, "rgb"))
        finally:
            conn.close()
        self.assertEqual(pipeline.active_source_runs(), set())

    def test_failure_finalizes_failed_and_releases_lease(self):
        async def boom(key, **kwargs):
            raise RuntimeError("kaboom")

        with mock.patch.object(pipeline, "fetch_source", new=boom):
            result = asyncio.run(pipeline.run_source(
                "rgb", limit=5, max_days=1, max_pages=1, detail_limit=0,
            ))
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["stats"]["stop_reason"], "source_error")
        self.assertIn("kaboom", result["error"])
        self.assertIsInstance(result["run_id"], int)
        conn = self._open()
        try:
            row = conn.execute(
                "SELECT * FROM agent_runs WHERE id=?", (result["run_id"],)
            ).fetchone()
            self.assertEqual(row["status"], "failed")
            self.assertEqual(row["stop_reason"], "source_error")
            self.assertIn("kaboom", row["error_message"])
            self.assertTrue(row["finished_at"])
            source_row = conn.execute(
                "SELECT last_status, last_error FROM connector_sources WHERE source='rgb'"
            ).fetchone()
            self.assertEqual(source_row["last_status"], "failed")
            self.assertIn("kaboom", source_row["last_error"])
            self.assertIsNone(lease.get_lease(conn, "rgb"))
        finally:
            conn.close()
        self.assertEqual(pipeline.active_source_runs(), set())

    def test_warning_result_finalizes_warning_and_releases_lease(self):
        async def warn_fetch(key, **kwargs):
            return [], "fetch failed", {
                "pages_fetched": 1, "stop_reason": "fetch_error",
                "last_error": "fetch failed", "fetch_errors": 1,
            }

        with mock.patch.object(pipeline, "fetch_source", new=warn_fetch):
            result = asyncio.run(pipeline.run_source(
                "rgb", limit=5, max_days=1, max_pages=1, detail_limit=0,
            ))
        self.assertEqual(result["status"], "warning")
        self.assertEqual(result["stats"]["stop_reason"], "fetch_error")
        self.assertIn("fetch failed", result["error"])
        conn = self._open()
        try:
            row = conn.execute(
                "SELECT * FROM agent_runs WHERE id=?", (result["run_id"],)
            ).fetchone()
            self.assertEqual(row["status"], "warning")
            self.assertEqual(row["stop_reason"], "fetch_error")
            self.assertEqual(row["error_message"], "fetch failed")
            self.assertEqual(row["pages_fetched"], 1)
            self.assertEqual(json.loads(row["run_stats_json"])["fetch_errors"], 1)
            self.assertIsNone(lease.get_lease(conn, "rgb"))
        finally:
            conn.close()
        self.assertEqual(pipeline.active_source_runs(), set())

    def test_timeout_finalizes_timeout_and_releases_lease(self):
        async def slow_fetch(key, **kwargs):
            await asyncio.sleep(1.0)
            return [], "", {}

        with mock.patch.object(pipeline, "fetch_source", new=slow_fetch):
            result = asyncio.run(pipeline.run_source(
                "rgb", limit=5, max_days=1, max_pages=1, detail_limit=0,
                timeout=0.05,
            ))
        self.assertEqual(result["status"], "timeout")
        self.assertEqual(result["stats"]["stop_reason"], "timeout")
        self.assertIn("مهلت", result["error"])
        self.assertIsInstance(result["run_id"], int)
        conn = self._open()
        try:
            row = conn.execute(
                "SELECT * FROM agent_runs WHERE id=?", (result["run_id"],)
            ).fetchone()
            self.assertEqual(row["status"], "timeout")
            self.assertEqual(row["stop_reason"], "timeout")
            self.assertIn("مهلت", row["error_message"])
            self.assertTrue(row["finished_at"])
            self.assertIsNotNone(row["duration_ms"])
            source_row = conn.execute(
                "SELECT last_status FROM connector_sources WHERE source='rgb'"
            ).fetchone()
            self.assertEqual(source_row["last_status"], "timeout")
            self.assertIsNone(lease.get_lease(conn, "rgb"))
        finally:
            conn.close()
        self.assertEqual(pipeline.active_source_runs(), set())

    def test_cancellation_finalizes_interrupted_and_releases_lease(self):
        async def scenario():
            started = asyncio.Event()

            async def slow_fetch(key, **kwargs):
                started.set()
                await asyncio.sleep(10)
                return [], "", {}

            with mock.patch.object(pipeline, "fetch_source", new=slow_fetch):
                task = asyncio.create_task(pipeline.run_source(
                    "rgb", limit=1, max_days=1, max_pages=1, detail_limit=0,
                ))
                await asyncio.wait_for(started.wait(), timeout=2)
                conn = self._open()
                try:
                    runs = [
                        dict(row) for row in conn.execute(
                            "SELECT * FROM agent_runs WHERE source='rgb' AND status='running'"
                        ).fetchall()
                    ]
                    active_lease = lease.get_lease(conn, "rgb")
                finally:
                    conn.close()
                self.assertEqual(len(runs), 1)
                self.assertIsNotNone(active_lease)
                self.assertEqual(active_lease["run_id"], runs[0]["id"])
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                return runs[0]["id"]

        run_id = asyncio.run(scenario())
        conn = self._open()
        try:
            row = conn.execute(
                "SELECT * FROM agent_runs WHERE id=?", (run_id,)
            ).fetchone()
            self.assertEqual(row["status"], "interrupted")
            self.assertEqual(row["stop_reason"], "cancelled")
            self.assertTrue(row["finished_at"])
            self.assertIsNotNone(row["duration_ms"])
            self.assertIn("لغو", row["error_message"])
            self.assertIsNone(lease.get_lease(conn, "rgb"))
        finally:
            conn.close()
        self.assertEqual(pipeline.active_source_runs(), set())

    def test_lease_expired_mid_run_blocks_writes_then_recovery_marks_interrupted(self):
        async def late_fetch(key, **kwargs):
            await asyncio.sleep(0.3)
            return [{"title": "late item", "url": "https://rgb.ir/projects/late"}], "", {}

        with mock.patch.object(pipeline, "fetch_source", new=late_fetch):
            result = asyncio.run(pipeline.run_source(
                "rgb", limit=5, max_days=1, max_pages=1, detail_limit=0,
                lease_ttl_seconds=0.15, heartbeat_interval_seconds=10,
            ))
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["stats"]["stop_reason"], "lease_lost")
        self.assertIsInstance(result["run_id"], int)
        conn = self._open()
        try:
            # The expired owner could not persist any raw or opportunity rows.
            self.assertEqual(
                conn.execute(
                    "SELECT COUNT(*) FROM raw_opportunities WHERE source='rgb'"
                ).fetchone()[0],
                0,
            )
            self.assertEqual(
                conn.execute(
                    "SELECT COUNT(*) FROM opportunities WHERE source='rgb'"
                ).fetchone()[0],
                0,
            )
            row = conn.execute(
                "SELECT * FROM agent_runs WHERE id=?", (result["run_id"],)
            ).fetchone()
            self.assertEqual(row["status"], "running")  # not finalized by expired owner
            stored_lease = lease.get_lease(conn, "rgb")
            self.assertIsNotNone(stored_lease)
            self.assertEqual(stored_lease["run_id"], result["run_id"])
            # Recovery resolves the orphaned expired run and removes its lease.
            recovered = lease.recover_expired_leases(conn)
            self.assertTrue(
                any(item["run_id"] == result["run_id"] for item in recovered), recovered
            )
            row = conn.execute(
                "SELECT * FROM agent_runs WHERE id=?", (result["run_id"],)
            ).fetchone()
            self.assertEqual(row["status"], "interrupted")
            self.assertEqual(row["stop_reason"], "lease_expired")
            self.assertIsNone(lease.get_lease(conn, "rgb"))
        finally:
            conn.close()
        self.assertEqual(pipeline.active_source_runs(), set())

    def test_heartbeat_renews_lease_during_slow_fetch(self):
        observed = {}

        async def slow_fetch(key, **kwargs):
            await asyncio.sleep(0.6)
            conn = self._open()
            try:
                stored = lease.get_lease(conn, "rgb")
                row = conn.execute(
                    "SELECT * FROM agent_runs WHERE source='rgb' AND status='running'"
                ).fetchone()
                observed["lease"] = stored
                observed["row"] = dict(row)
                observed["remaining"] = (
                    lease.parse_ts(stored["expires_at"]) - lease.utc_now()
                ).total_seconds()
            finally:
                conn.close()
            return [], "", {"pages_fetched": 1}

        with mock.patch.object(pipeline, "fetch_source", new=slow_fetch):
            result = asyncio.run(pipeline.run_source(
                "rgb", limit=1, max_days=1, max_pages=1, detail_limit=0,
                lease_ttl_seconds=0.8, heartbeat_interval_seconds=0.08,
            ))
        self.assertEqual(result["status"], "success")
        # Without heartbeat renewal the lease would have < 0.2s left here.
        self.assertGreater(observed["remaining"], 0.3)
        self.assertIsNotNone(observed["lease"])
        self.assertGreater(
            lease.parse_ts(observed["lease"]["heartbeat_at"]),
            lease.parse_ts(observed["lease"]["acquired_at"]),
        )
        self.assertGreater(
            lease.parse_ts(observed["row"]["heartbeat_at"]),
            lease.parse_ts(observed["row"]["started_at"]),
        )
        conn = self._open()
        try:
            self.assertIsNone(lease.get_lease(conn, "rgb"))
            row = conn.execute(
                "SELECT status FROM agent_runs WHERE id=?", (result["run_id"],)
            ).fetchone()
            self.assertEqual(row["status"], "success")
        finally:
            conn.close()

    def test_in_process_concurrent_run_blocked_and_two_sources_independent(self):
        async def scenario():
            calls = []
            gate = asyncio.Event()

            async def fake_fetch(key, **kwargs):
                calls.append(key)
                if key == "rgb":
                    gate.set()
                    await asyncio.sleep(0.15)
                else:
                    await asyncio.sleep(0.05)
                return [], "", {"pages_fetched": 1}

            with mock.patch.object(pipeline, "fetch_source", new=fake_fetch):
                first = asyncio.create_task(pipeline.run_source(
                    "rgb", limit=1, max_days=1, max_pages=1, detail_limit=0,
                ))
                await asyncio.wait_for(gate.wait(), timeout=2)
                blocked = await pipeline.run_source(
                    "rgb", limit=1, max_days=1, max_pages=1, detail_limit=0,
                )
                self.assertEqual(blocked["status"], "skipped")
                self.assertTrue(blocked.get("blocked"))
                self.assertIsNone(blocked["run_id"])
                self.assertEqual(
                    blocked["stats"]["stop_reason"], "concurrent_run_blocked"
                )
                others = await asyncio.gather(
                    pipeline.run_source(
                        "parscoders", limit=1, max_days=1, max_pages=1, detail_limit=0,
                    ),
                    pipeline.run_source(
                        "karkon", limit=1, max_days=1, max_pages=1, detail_limit=0,
                    ),
                )
                first_result = await first
            return first_result, blocked, others, calls

        first_result, blocked, others, calls = asyncio.run(scenario())
        self.assertEqual(first_result["status"], "success")
        self.assertEqual([item["status"] for item in others], ["success", "success"])
        self.assertEqual(calls.count("rgb"), 1)
        self.assertEqual(calls.count("parscoders"), 1)
        self.assertEqual(calls.count("karkon"), 1)
        conn = self._open()
        try:
            for source in ("rgb", "parscoders", "karkon"):
                count = conn.execute(
                    "SELECT COUNT(*) FROM agent_runs WHERE source=?", (source,)
                ).fetchone()[0]
                self.assertEqual(count, 1, source)
                self.assertIsNone(lease.get_lease(conn, source))
            self.assertEqual(
                conn.execute(
                    "SELECT COUNT(*) FROM agent_runs WHERE source='rgb' AND status='success'"
                ).fetchone()[0],
                1,
            )
        finally:
            conn.close()
        self.assertEqual(pipeline.active_source_runs(), set())

    def test_normalize_run_parameters_clamps_connector_caps(self):
        self.assertEqual(
            pipeline.normalize_run_parameters(
                "rgb", limit=10, max_days=5, max_pages=99, detail_limit=500,
            ),
            {"limit": 10, "max_days": 5, "max_pages": 7, "detail_limit": 80},
        )
        self.assertEqual(
            pipeline.normalize_run_parameters(
                "parscoders", limit=10, max_days=5, max_pages=99, detail_limit=5,
            ),
            {"limit": 10, "max_days": 5, "max_pages": 1, "detail_limit": None},
        )
        self.assertEqual(
            pipeline.normalize_run_parameters(
                "karkon", limit=10, max_days=5, max_pages=99, detail_limit=500,
            ),
            {"limit": 10, "max_days": 5, "max_pages": 1, "detail_limit": 30},
        )
        self.assertEqual(
            pipeline.normalize_run_parameters(
                "dorlancer", limit=10, max_days=5, max_pages=99, detail_limit=500,
            ),
            {"limit": 10, "max_days": 5, "max_pages": 1, "detail_limit": 60},
        )
        self.assertEqual(
            pipeline.normalize_run_parameters(
                "lancerify", limit=10, max_days=5, max_pages=99, detail_limit=500,
            ),
            {"limit": 10, "max_days": 5, "max_pages": 10, "detail_limit": 80},
        )
        self.assertEqual(
            pipeline.normalize_run_parameters(
                "termit", limit=10, max_days=5, max_pages=99, detail_limit=500,
            ),
            {"limit": 10, "max_days": 5, "max_pages": 20, "detail_limit": 80},
        )
        self.assertEqual(
            pipeline.normalize_run_parameters(
                "ponisha", limit=10, max_days=5, max_pages=99, detail_limit=10,
            ),
            {"limit": 10, "max_days": 5, "max_pages": 15, "detail_limit": None},
        )
        self.assertEqual(
            pipeline.normalize_run_parameters(
                "karlancer", limit=10, max_days=5, max_pages=99, detail_limit=10,
            ),
            {"limit": 10, "max_days": 5, "max_pages": 5, "detail_limit": None},
        )
        self.assertEqual(
            pipeline.normalize_run_parameters(
                "rgb", limit=10, max_days=5, max_pages=None, detail_limit=0,
            ),
            {"limit": 10, "max_days": 5, "max_pages": None, "detail_limit": 0},
        )
        for kwargs in (
            {"limit": 0}, {"limit": 1001}, {"max_days": 0}, {"max_days": 366},
            {"max_pages": 0}, {"detail_limit": -1}, {"limit": 1.5}, {"limit": True},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    pipeline.normalize_run_parameters("rgb", **kwargs)
        self.assertEqual(
            pipeline.validate_parameter_bounds(
                limit=5, max_days=3, max_pages=None, detail_limit=None,
            ),
            {"limit": 5, "max_days": 3, "max_pages": None, "detail_limit": None},
        )
        with self.assertRaises(ValueError):
            asyncio.run(pipeline.run_source("rgb", limit=0))
        conn = self._open()
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM agent_runs").fetchone()[0], 0)
            self.assertIsNone(lease.get_lease(conn, "rgb"))
        finally:
            conn.close()
        self.assertEqual(pipeline.active_source_runs(), set())


class _SchedulerTest(_TempDBTestCase):
    def test_scheduler_disabled_by_default_and_explicit_env(self):
        self.assertFalse(scheduler.scheduler_enabled({}))
        self.assertFalse(scheduler.scheduler_enabled({scheduler.SCHEDULER_ENABLED_ENV: ""}))
        self.assertFalse(scheduler.scheduler_enabled({scheduler.SCHEDULER_ENABLED_ENV: "0"}))
        self.assertFalse(scheduler.scheduler_enabled({scheduler.SCHEDULER_ENABLED_ENV: "false"}))
        for value in ("1", "true", "yes", "on", "TRUE"):
            self.assertTrue(
                scheduler.scheduler_enabled({scheduler.SCHEDULER_ENABLED_ENV: value})
            )
        with _env_vars(PROJECTX_SCHEDULER_ENABLED=None):
            conn = self._open()
            try:
                status = scheduler.scheduler_status(conn)
            finally:
                conn.close()
        self.assertFalse(status["enabled"])
        self.assertFalse(status["global_enabled"])
        self.assertEqual(status["env_var"], "PROJECTX_SCHEDULER_ENABLED")
        self.assertEqual(status["poll_interval_seconds"], 5.0)
        self.assertEqual(status["run_timeout_seconds"], 900.0)
        self.assertIsNone(status["next_run_at"])
        self.assertEqual(len(status["sources"]), len(pipeline.CONNECTOR_KEYS))
        for row in status["sources"]:
            self.assertFalse(row["schedule_enabled"])
            self.assertFalse(row["due"])
            self.assertFalse(row["runnable"])

    def test_schedule_defaults_validation_and_clamping(self):
        conn = self._open()
        try:
            rows = scheduler.list_schedules(
                conn, env={scheduler.SCHEDULER_ENABLED_ENV: "0"},
            )
            self.assertEqual({row["source"] for row in rows}, set(pipeline.CONNECTOR_KEYS))
            self.assertNotIn("teamlancer", {row["source"] for row in rows})
            for row in rows:
                self.assertEqual(row["interval_seconds"], 3600)
                self.assertFalse(row["schedule_enabled"])
                self.assertIsNone(row["next_run_at"])
                self.assertEqual(row["limit"], 250)
                self.assertEqual(row["max_days"], 21)
                self.assertIsNone(row["max_pages"])
                self.assertIsNone(row["detail_limit"])
                self.assertEqual(row["jitter_seconds"], 0)
                self.assertEqual(row["backoff_base_seconds"], 300)
                self.assertEqual(row["backoff_max_seconds"], 3600)
                self.assertEqual(row["consecutive_failures"], 0)
                self.assertFalse(row["scheduler_enabled"])
                self.assertFalse(row["runnable"])
                self.assertFalse(row["due"])
                self.assertEqual(
                    row["effective_parameters"]["max_pages"],
                    pipeline.SPECS[row["source"]]["default_max_pages"],
                )

            rgb = scheduler.update_schedule(
                conn, "rgb", interval_seconds=600, limit=50, max_days=10,
                max_pages=100, detail_limit=500, jitter_seconds=30,
                backoff_base_seconds=60, backoff_max_seconds=600,
            )
            self.assertEqual(rgb["interval_seconds"], 600)
            self.assertEqual(rgb["limit"], 50)
            self.assertEqual(rgb["max_days"], 10)
            self.assertEqual(rgb["max_pages"], 7)
            self.assertEqual(rgb["detail_limit"], 80)
            self.assertEqual(rgb["jitter_seconds"], 30)
            self.assertEqual(rgb["backoff_base_seconds"], 60)
            self.assertEqual(rgb["backoff_max_seconds"], 600)
            self.assertFalse(rgb["schedule_enabled"])
            self.assertIsNone(rgb["next_run_at"])
            self.assertEqual(
                rgb["effective_parameters"],
                {"limit": 50, "max_days": 10, "max_pages": 7, "detail_limit": 80},
            )
            stored = scheduler.get_schedule(conn, "rgb")
            self.assertEqual(stored["max_pages"], 7)
            self.assertEqual(stored["detail_limit"], 80)

            for source, updates, expected_pages, expected_detail in (
                ("parscoders", {"max_pages": 50, "detail_limit": 20}, 1, None),
                ("karkon", {"max_pages": 99, "detail_limit": 500}, 1, 30),
                ("ponisha", {"max_pages": 99, "detail_limit": 10}, 15, None),
                ("dorlancer", {"max_pages": 99, "detail_limit": 1000}, 1, 60),
                ("lancerify", {"max_pages": 99, "detail_limit": 500}, 10, 80),
                ("termit", {"max_pages": 99, "detail_limit": 500}, 20, 80),
                ("karlancer", {"max_pages": 99, "detail_limit": 10}, 5, None),
            ):
                with self.subTest(source=source):
                    row = scheduler.update_schedule(conn, source, **updates)
                    self.assertEqual(row["max_pages"], expected_pages)
                    self.assertEqual(row["detail_limit"], expected_detail)
                    stored = scheduler.get_schedule(conn, source)
                    self.assertEqual(stored["max_pages"], expected_pages)
                    self.assertEqual(stored["detail_limit"], expected_detail)

            invalid_cases = (
                {"interval_seconds": 0},
                {"interval_seconds": -1},
                {"interval_seconds": scheduler.MAX_INTERVAL_SECONDS + 1},
                {"limit": 0},
                {"limit": 1001},
                {"max_days": 0},
                {"max_days": 366},
                {"max_pages": 0},
                {"detail_limit": -1},
                {"jitter_seconds": -1},
                {"backoff_base_seconds": -1},
                {"backoff_max_seconds": -5},
                {"interval_seconds": True},
                {"schedule_enabled": "yes"},
                {"next_run_at": "not-a-date"},
            )
            for updates in invalid_cases:
                with self.subTest(updates=updates):
                    with self.assertRaises(scheduler.ScheduleValidationError):
                        scheduler.update_schedule(conn, "rgb", **updates)
                    stored = scheduler.get_schedule(conn, "rgb")
                    self.assertEqual(stored["interval_seconds"], 600)
                    self.assertEqual(stored["limit"], 50)
                    self.assertEqual(stored["max_days"], 10)
                    self.assertEqual(stored["max_pages"], 7)
                    self.assertEqual(stored["detail_limit"], 80)
                    self.assertEqual(stored["jitter_seconds"], 30)
                    self.assertEqual(stored["backoff_base_seconds"], 60)
                    self.assertEqual(stored["backoff_max_seconds"], 600)
                    self.assertFalse(stored["schedule_enabled"])
            with self.assertRaises(KeyError):
                scheduler.update_schedule(conn, "teamlancer", interval_seconds=10)
            with self.assertRaises(KeyError):
                scheduler.update_schedule(conn, "does-not-exist", interval_seconds=10)
        finally:
            conn.close()

    def test_schedule_enable_disable_and_next_run_at(self):
        conn = self._open()
        try:
            row = scheduler.set_schedule_enabled(conn, "rgb", True)
            self.assertTrue(row["schedule_enabled"])
            self.assertTrue(row["enabled"])
            self.assertTrue(row["runnable"])
            self.assertTrue(row["due"])
            self.assertIsNotNone(row["next_run_at"])
            future = lease.utc_now() + timedelta(hours=1)
            row = scheduler.update_schedule(
                conn, "rgb", interval_seconds=120,
                next_run_at=lease.format_ts(future),
            )
            self.assertTrue(row["schedule_enabled"])
            self.assertEqual(row["interval_seconds"], 120)
            self.assertEqual(row["next_run_at"], lease.format_ts(future))
            self.assertFalse(row["due"])

            row = scheduler.set_schedule_enabled(conn, "rgb", False)
            self.assertFalse(row["schedule_enabled"])
            self.assertIsNone(row["next_run_at"])
            self.assertFalse(row["due"])
            self.assertFalse(row["runnable"])
            stored = scheduler.get_schedule(conn, "rgb")
            self.assertEqual(stored["schedule_enabled"], 0)
            self.assertIsNone(stored["next_run_at"])

            row = scheduler.update_schedule(conn, "rgb", enabled=True)
            self.assertTrue(row["schedule_enabled"])
            self.assertIsNotNone(row["next_run_at"])
            self.assertTrue(row["due"])
            row = scheduler.update_schedule(conn, "rgb", enabled=False)
            self.assertFalse(row["schedule_enabled"])
            self.assertIsNone(row["next_run_at"])
        finally:
            conn.close()

    def test_schedule_is_due_and_select_due_sources_filters(self):
        t0 = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)
        self.assertFalse(scheduler.schedule_is_due(None, now=t0))
        self.assertFalse(scheduler.schedule_is_due(
            {"schedule_enabled": 0, "next_run_at": None}, now=t0,
        ))
        self.assertTrue(scheduler.schedule_is_due(
            {"schedule_enabled": 1, "next_run_at": None}, now=t0,
        ))
        self.assertTrue(scheduler.schedule_is_due(
            {"schedule_enabled": 1, "next_run_at": lease.format_ts(t0 - timedelta(seconds=1))},
            now=t0,
        ))
        self.assertFalse(scheduler.schedule_is_due(
            {"schedule_enabled": 1, "next_run_at": lease.format_ts(t0 + timedelta(seconds=1))},
            now=t0,
        ))
        conn = self._open()
        try:
            scheduler.update_schedule(
                conn, "rgb", schedule_enabled=True, interval_seconds=600,
                limit=11, max_days=3, max_pages=2, detail_limit=0,
                next_run_at=lease.format_ts(t0 - timedelta(hours=1)),
            )
            scheduler.update_schedule(
                conn, "karkon", schedule_enabled=True, interval_seconds=60,
                limit=7, max_days=2, next_run_at=None,
            )
            scheduler.update_schedule(
                conn, "parscoders", schedule_enabled=True,
                next_run_at=lease.format_ts(t0 - timedelta(hours=2)),
            )
            pipeline.set_enabled(conn, "parscoders", False)
            scheduler.update_schedule(
                conn, "lancerify", schedule_enabled=True,
                next_run_at=lease.format_ts(t0 + timedelta(hours=1)),
            )
            # karlancer keeps the default disabled schedule (not due).
            due = scheduler.select_due_sources(
                conn, now=t0, env={scheduler.SCHEDULER_ENABLED_ENV: "0"},
            )
            self.assertEqual([item["source"] for item in due], ["karkon", "rgb"])
            for item in due:
                self.assertTrue(item["due"])
                self.assertTrue(item["runnable"])
                self.assertTrue(item["schedule_enabled"])
                self.assertTrue(item["source_enabled"])
                self.assertTrue(item["implemented"])
                self.assertFalse(item["scheduler_enabled"])
            self.assertEqual(due[0]["limit"], 7)
            self.assertEqual(due[1]["max_pages"], 2)
            self.assertEqual(due[1]["detail_limit"], 0)
            due_on = scheduler.select_due_sources(
                conn, now=t0, env={scheduler.SCHEDULER_ENABLED_ENV: "1"},
            )
            self.assertTrue(all(item["scheduler_enabled"] for item in due_on))

            scheduler.set_schedule_enabled(conn, "karkon", False)
            due = scheduler.select_due_sources(conn, now=t0)
            self.assertEqual([item["source"] for item in due], ["rgb"])
            scheduler.update_schedule(
                conn, "rgb", next_run_at=lease.format_ts(t0 + timedelta(hours=2)),
            )
            self.assertEqual(scheduler.select_due_sources(conn, now=t0), [])
        finally:
            conn.close()

    def test_claim_due_schedule_is_atomic_and_prevents_double_claim(self):
        t0 = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)
        conn = self._open()
        try:
            old = lease.format_ts(t0 - timedelta(hours=1))
            scheduler.update_schedule(
                conn, "rgb", schedule_enabled=True, interval_seconds=600,
                next_run_at=old,
            )
            claimed = scheduler.claim_due_schedule(conn, "rgb", now=t0)
            self.assertIsNotNone(claimed)
            self.assertEqual(claimed["source"], "rgb")
            self.assertEqual(claimed["claimed_at"], lease.format_ts(t0))
            self.assertEqual(claimed["previous_next_run_at"], old)
            self.assertEqual(
                claimed["next_run_at"], lease.format_ts(t0 + timedelta(seconds=600))
            )
            stored = scheduler.get_schedule(conn, "rgb")
            self.assertEqual(stored["last_scheduled_at"], lease.format_ts(t0))
            self.assertEqual(
                stored["next_run_at"], lease.format_ts(t0 + timedelta(seconds=600))
            )
            self.assertEqual(stored["schedule_enabled"], 1)
            # Second claim at the same time sees the provisional future time.
            self.assertIsNone(scheduler.claim_due_schedule(conn, "rgb", now=t0))
            self.assertIsNone(scheduler.claim_due_schedule(conn, "karkon", now=t0))
            scheduler.update_schedule(
                conn, "parscoders", schedule_enabled=True, next_run_at=old,
            )
            pipeline.set_enabled(conn, "parscoders", False)
            self.assertIsNone(scheduler.claim_due_schedule(conn, "parscoders", now=t0))
            # Once the provisional time passes it becomes claimable again.
            later = t0 + timedelta(seconds=601)
            claimed_again = scheduler.claim_due_schedule(conn, "rgb", now=later)
            self.assertIsNotNone(claimed_again)
            self.assertEqual(
                claimed_again["previous_next_run_at"],
                lease.format_ts(t0 + timedelta(seconds=600)),
            )
            self.assertEqual(claimed_again["next_run_at"], lease.format_ts(later + timedelta(seconds=600)))
        finally:
            conn.close()

    def test_compute_next_run_at_success_backoff_jitter_bounds(self):
        t0 = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)
        base = {
            "interval_seconds": 600, "consecutive_failures": 2,
            "jitter_seconds": 100, "backoff_base_seconds": 100,
            "backoff_max_seconds": 250,
        }
        next_at, failures, delay = scheduler.compute_next_run_at(
            base, {"status": "success"}, now=t0, rng=lambda: 0.5,
        )
        self.assertEqual(failures, 0)
        self.assertEqual(delay, 650.0)
        self.assertEqual(next_at, lease.format_ts(t0 + timedelta(seconds=650)))
        for rng_value, expected_delay in ((1.5, 700.0), (-1.0, 600.0), (1.0, 700.0), (0.0, 600.0)):
            with self.subTest(rng_value=rng_value):
                _, failures, delay = scheduler.compute_next_run_at(
                    base, {"status": "success"}, now=t0, rng=lambda v=rng_value: v,
                )
                self.assertEqual(failures, 0)
                self.assertEqual(delay, expected_delay)

        for prior_failures, expected_delay, expected_after in (
            (0, 100.0, 1), (1, 200.0, 2), (2, 250.0, 3), (10, 250.0, 11),
        ):
            sched = {
                "interval_seconds": 600, "consecutive_failures": prior_failures,
                "jitter_seconds": 0, "backoff_base_seconds": 100,
                "backoff_max_seconds": 250,
            }
            for status in ("failed", "timeout", "interrupted", "warning"):
                next_at, failures, delay = scheduler.compute_next_run_at(
                    sched, {"status": status}, now=t0, rng=lambda: 0.0,
                )
                self.assertEqual(failures, expected_after)
                self.assertEqual(delay, expected_delay)
                self.assertEqual(next_at, lease.format_ts(t0 + timedelta(seconds=expected_delay)))

        no_base = {
            "interval_seconds": 600, "consecutive_failures": 0,
            "jitter_seconds": 40, "backoff_base_seconds": 0,
            "backoff_max_seconds": 0,
        }
        next_at, failures, delay = scheduler.compute_next_run_at(
            no_base, {"status": "failed"}, now=t0, rng=lambda: 0.5,
        )
        self.assertEqual(failures, 1)
        self.assertEqual(delay, 20.0)
        self.assertEqual(next_at, lease.format_ts(t0 + timedelta(seconds=20)))

        skipped = {
            "interval_seconds": 600, "consecutive_failures": 5,
            "jitter_seconds": 100, "backoff_base_seconds": 100,
            "backoff_max_seconds": 250,
        }
        next_at, failures, delay = scheduler.compute_next_run_at(
            skipped, {"status": "skipped", "blocked": True}, now=t0, rng=lambda: 0.25,
        )
        self.assertEqual(failures, 5)
        self.assertEqual(delay, 125.0)
        self.assertEqual(next_at, lease.format_ts(t0 + timedelta(seconds=125)))
        next_at, failures, delay = scheduler.compute_next_run_at(
            {**skipped, "backoff_base_seconds": 0, "jitter_seconds": 0,
             "consecutive_failures": 3},
            {"status": "skipped", "blocked": True}, now=t0, rng=lambda: 0.0,
        )
        self.assertEqual((failures, delay), (3, 600.0))
        next_at, failures, delay = scheduler.compute_next_run_at(
            {**skipped, "interval_seconds": 10, "jitter_seconds": 0},
            {"status": "skipped", "blocked": True}, now=t0, rng=lambda: 0.0,
        )
        self.assertEqual((failures, delay), (5, 10.0))

    def test_apply_run_result_uses_completion_time_and_tracks_failures(self):
        t0 = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)
        conn = self._open()
        try:
            scheduler.update_schedule(
                conn, "rgb", schedule_enabled=True, interval_seconds=600,
                jitter_seconds=0, backoff_base_seconds=100,
                backoff_max_seconds=250, next_run_at="2000-01-01T00:00:00+00:00",
            )
            row = scheduler.apply_run_result(
                conn, "rgb", {"status": "success"}, now=t0, rng=lambda: 0.0,
            )
            self.assertEqual(row["schedule_enabled"], 1)
            self.assertEqual(row["consecutive_failures"], 0)
            self.assertEqual(row["next_run_at"], lease.format_ts(t0 + timedelta(seconds=600)))
            self.assertEqual(row["updated_at"], lease.format_ts(t0))

            row = scheduler.apply_run_result(
                conn, "rgb", {"status": "failed"}, now=t0, rng=lambda: 0.0,
            )
            self.assertEqual(row["consecutive_failures"], 1)
            self.assertEqual(row["next_run_at"], lease.format_ts(t0 + timedelta(seconds=100)))

            row = scheduler.apply_run_result(
                conn, "rgb", {"status": "failed"}, now=t0 + timedelta(seconds=101),
                rng=lambda: 0.0,
            )
            self.assertEqual(row["consecutive_failures"], 2)
            self.assertEqual(
                row["next_run_at"],
                lease.format_ts(t0 + timedelta(seconds=301)),
            )
            row = scheduler.apply_run_result(
                conn, "rgb", {"status": "timeout"}, now=t0 + timedelta(seconds=301),
                rng=lambda: 0.0,
            )
            self.assertEqual(row["consecutive_failures"], 3)
            self.assertEqual(
                row["next_run_at"],
                lease.format_ts(t0 + timedelta(seconds=551)),
            )

            scheduler.update_schedule(conn, "rgb", jitter_seconds=100)
            t2 = t0 + timedelta(seconds=1000)
            row = scheduler.apply_run_result(
                conn, "rgb", {"status": "success"}, now=t2, rng=lambda: 0.5,
            )
            self.assertEqual(row["consecutive_failures"], 0)
            self.assertEqual(row["next_run_at"], lease.format_ts(t2 + timedelta(seconds=650)))

            scheduler.update_schedule(
                conn, "rgb", consecutive_failures=2, next_run_at=lease.format_ts(t2),
                jitter_seconds=0,
            )
            row = scheduler.apply_run_result(
                conn, "rgb", {"status": "skipped", "blocked": True},
                now=t2, rng=lambda: 0.0,
            )
            self.assertEqual(row["consecutive_failures"], 2)
            self.assertEqual(row["next_run_at"], lease.format_ts(t2 + timedelta(seconds=100)))

            scheduler.set_schedule_enabled(conn, "rgb", False)
            row = scheduler.apply_run_result(
                conn, "rgb", {"status": "success"}, now=t2, rng=lambda: 0.0,
            )
            self.assertEqual(row["schedule_enabled"], 0)
            self.assertIsNone(row["next_run_at"])
            self.assertIsNone(scheduler.apply_run_result(
                conn, "unknown-source", {"status": "success"}, now=t2,
            ))
        finally:
            conn.close()

    def test_run_cycle_disabled_does_not_run_or_claim(self):
        t0 = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)
        old = lease.format_ts(t0 - timedelta(hours=1))
        conn = self._open()
        try:
            scheduler.update_schedule(
                conn, "rgb", schedule_enabled=True, next_run_at=old,
            )
        finally:
            conn.close()
        calls = []

        async def runner(source, **kwargs):
            calls.append((source, kwargs))
            return {"source": source, "status": "success"}

        sched = scheduler.ConnectorScheduler(
            runner=runner, env={scheduler.SCHEDULER_ENABLED_ENV: "0"},
            now=lambda: t0, rng=lambda: 0.0,
        )
        cycle = asyncio.run(sched.run_cycle())
        self.assertFalse(cycle["enabled"])
        self.assertEqual(cycle["count"], 0)
        self.assertEqual(cycle["ran"], [])
        self.assertEqual(cycle["results"], [])
        self.assertEqual(cycle["recovered"], [])
        self.assertEqual(cycle["server_time"], lease.format_ts(t0))
        self.assertEqual(calls, [])
        conn = self._open()
        try:
            stored = scheduler.get_schedule(conn, "rgb")
            self.assertIsNone(stored["last_scheduled_at"])
            self.assertEqual(stored["next_run_at"], old)
        finally:
            conn.close()

    def test_run_cycle_runs_due_sources_sequentially_with_scheduler_trigger(self):
        t0 = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)
        past = lease.format_ts(t0 - timedelta(hours=1))
        future = lease.format_ts(t0 + timedelta(hours=1))
        conn = self._open()
        try:
            scheduler.update_schedule(
                conn, "ponisha", schedule_enabled=True, interval_seconds=300,
                limit=20, max_days=7, max_pages=1, detail_limit=4,
                jitter_seconds=0, next_run_at=None,
            )
            scheduler.update_schedule(
                conn, "rgb", schedule_enabled=True, interval_seconds=600,
                limit=10, max_days=5, max_pages=2, detail_limit=0,
                jitter_seconds=0, next_run_at=past,
            )
            scheduler.update_schedule(
                conn, "parscoders", schedule_enabled=True, interval_seconds=600,
                next_run_at=past,
            )
            pipeline.set_enabled(conn, "parscoders", False)
            scheduler.update_schedule(
                conn, "lancerify", schedule_enabled=True, interval_seconds=600,
                next_run_at=future,
            )
        finally:
            conn.close()

        events = []
        calls = []

        async def runner(source, **kwargs):
            events.append(("start", source))
            calls.append((source, dict(kwargs)))
            await asyncio.sleep(0.01)
            events.append(("end", source))
            return {
                "source": source, "status": "success", "run_id": None,
                "items_found": 0, "items_new": 0, "items_updated": 0, "error": "",
                "stats": {},
            }

        sched = scheduler.ConnectorScheduler(
            runner=runner, env={scheduler.SCHEDULER_ENABLED_ENV: "1"},
            now=lambda: t0, rng=lambda: 0.0, run_timeout=12.5,
        )
        cycle = asyncio.run(sched.run_cycle())
        self.assertTrue(cycle["enabled"])
        self.assertEqual(cycle["count"], 2)
        self.assertEqual([entry["source"] for entry in cycle["ran"]], ["ponisha", "rgb"])
        self.assertEqual(cycle["recovered"], [])
        self.assertEqual(
            events,
            [
                ("start", "ponisha"), ("end", "ponisha"),
                ("start", "rgb"), ("end", "rgb"),
            ],
        )
        self.assertEqual([call[0] for call in calls], ["ponisha", "rgb"])
        ponisha_kwargs = calls[0][1]
        self.assertEqual(ponisha_kwargs["limit"], 20)
        self.assertEqual(ponisha_kwargs["max_days"], 7)
        self.assertEqual(ponisha_kwargs["max_pages"], 1)
        self.assertIsNone(ponisha_kwargs["detail_limit"])
        self.assertEqual(ponisha_kwargs["trigger"], "scheduler")
        self.assertEqual(ponisha_kwargs["timeout"], 12.5)
        rgb_kwargs = calls[1][1]
        self.assertEqual(rgb_kwargs["limit"], 10)
        self.assertEqual(rgb_kwargs["max_days"], 5)
        self.assertEqual(rgb_kwargs["max_pages"], 2)
        self.assertEqual(rgb_kwargs["detail_limit"], 0)
        self.assertEqual(rgb_kwargs["trigger"], "scheduler")
        self.assertEqual(rgb_kwargs["timeout"], 12.5)

        entries = {entry["source"]: entry for entry in cycle["ran"]}
        self.assertEqual(
            entries["ponisha"]["next_run_at"],
            lease.format_ts(t0 + timedelta(seconds=300)),
        )
        self.assertEqual(
            entries["rgb"]["next_run_at"],
            lease.format_ts(t0 + timedelta(seconds=600)),
        )
        for entry in entries.values():
            self.assertEqual(entry["status"], "success")
            self.assertEqual(entry["consecutive_failures"], 0)
            self.assertEqual(entry["last_scheduled_at"], lease.format_ts(t0))
        self.assertEqual(cycle["results"], [entry["result"] for entry in cycle["ran"]])

        conn = self._open()
        try:
            ponisha_row = scheduler.get_schedule(conn, "ponisha")
            rgb_row = scheduler.get_schedule(conn, "rgb")
            self.assertEqual(ponisha_row["next_run_at"], lease.format_ts(t0 + timedelta(seconds=300)))
            self.assertEqual(rgb_row["next_run_at"], lease.format_ts(t0 + timedelta(seconds=600)))
            self.assertEqual(rgb_row["consecutive_failures"], 0)
            self.assertEqual(rgb_row["last_scheduled_at"], lease.format_ts(t0))
            parscoders_row = scheduler.get_schedule(conn, "parscoders")
            self.assertIsNone(parscoders_row["last_scheduled_at"])
            self.assertEqual(parscoders_row["next_run_at"], past)
            lancerify_row = scheduler.get_schedule(conn, "lancerify")
            self.assertIsNone(lancerify_row["last_scheduled_at"])
            self.assertEqual(lancerify_row["next_run_at"], future)
        finally:
            conn.close()

    def test_run_cycle_failure_applies_bounded_backoff(self):
        t0 = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)
        old = lease.format_ts(t0 - timedelta(hours=1))
        conn = self._open()
        try:
            scheduler.update_schedule(
                conn, "rgb", schedule_enabled=True, interval_seconds=600,
                jitter_seconds=0, backoff_base_seconds=100,
                backoff_max_seconds=250, limit=5, max_days=2, next_run_at=old,
            )
        finally:
            conn.close()
        clock = [t0]
        calls = []

        async def failing_runner(source, **kwargs):
            calls.append(source)
            return {"source": source, "status": "failed", "error": "boom", "stats": {}}

        sched = scheduler.ConnectorScheduler(
            runner=failing_runner, env={scheduler.SCHEDULER_ENABLED_ENV: "1"},
            now=lambda: clock[0], rng=lambda: 0.0,
        )
        first = asyncio.run(sched.run_cycle())
        self.assertEqual(first["count"], 1)
        entry = first["ran"][0]
        self.assertEqual(entry["status"], "failed")
        self.assertEqual(entry["consecutive_failures"], 1)
        self.assertEqual(entry["next_run_at"], lease.format_ts(t0 + timedelta(seconds=100)))
        self.assertEqual(asyncio.run(sched.run_cycle())["count"], 0)
        self.assertEqual(len(calls), 1)

        clock[0] = t0 + timedelta(seconds=100)
        second = asyncio.run(sched.run_cycle())
        self.assertEqual(second["count"], 1)
        self.assertEqual(second["ran"][0]["consecutive_failures"], 2)
        self.assertEqual(
            second["ran"][0]["next_run_at"],
            lease.format_ts(t0 + timedelta(seconds=300)),
        )
        clock[0] = t0 + timedelta(seconds=250)
        self.assertEqual(asyncio.run(sched.run_cycle())["count"], 0)

        clock[0] = t0 + timedelta(seconds=300)
        third = asyncio.run(sched.run_cycle())
        self.assertEqual(third["count"], 1)
        self.assertEqual(third["ran"][0]["consecutive_failures"], 3)
        self.assertEqual(
            third["ran"][0]["next_run_at"],
            lease.format_ts(t0 + timedelta(seconds=550)),
        )
        self.assertEqual(len(calls), 3)
        conn = self._open()
        try:
            stored = scheduler.get_schedule(conn, "rgb")
            self.assertEqual(stored["consecutive_failures"], 3)
            self.assertEqual(
                stored["next_run_at"], lease.format_ts(t0 + timedelta(seconds=550))
            )
        finally:
            conn.close()

    def test_run_cycle_timeout_is_isolated_and_schedules_retry(self):
        t0 = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)
        old = lease.format_ts(t0 - timedelta(hours=1))
        conn = self._open()
        try:
            scheduler.update_schedule(
                conn, "rgb", schedule_enabled=True, interval_seconds=60,
                jitter_seconds=0, backoff_base_seconds=10,
                backoff_max_seconds=100, next_run_at=old,
            )
        finally:
            conn.close()

        async def slow_runner(source, **kwargs):
            await asyncio.sleep(1.0)
            return {"source": source, "status": "success"}

        sched = scheduler.ConnectorScheduler(
            runner=slow_runner, env={scheduler.SCHEDULER_ENABLED_ENV: "1"},
            now=lambda: t0, rng=lambda: 0.0, run_timeout=0.05,
        )
        cycle = asyncio.run(sched.run_cycle())
        self.assertEqual(cycle["count"], 1)
        entry = cycle["ran"][0]
        self.assertEqual(entry["status"], "timeout")
        self.assertIn("مهلت", entry["result"]["error"])
        self.assertEqual(entry["result"]["stats"]["stop_reason"], "timeout")
        self.assertEqual(entry["consecutive_failures"], 1)
        self.assertEqual(entry["next_run_at"], lease.format_ts(t0 + timedelta(seconds=10)))
        conn = self._open()
        try:
            stored = scheduler.get_schedule(conn, "rgb")
            self.assertEqual(stored["consecutive_failures"], 1)
            self.assertEqual(
                stored["next_run_at"], lease.format_ts(t0 + timedelta(seconds=10))
            )
        finally:
            conn.close()


class _SchedulerLoopTest(_TempDBTestCase):
    def test_restart_overdue_schedule_does_not_run_massively(self):
        t0 = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)
        conn = self._open()
        try:
            scheduler.update_schedule(
                conn, "rgb", schedule_enabled=True, interval_seconds=600,
                jitter_seconds=0, backoff_base_seconds=100,
                backoff_max_seconds=250, limit=5, max_days=2,
                next_run_at="2020-01-01T00:00:00+00:00",
            )
        finally:
            conn.close()
        env = {scheduler.SCHEDULER_ENABLED_ENV: "1"}
        calls = []

        async def runner(source, **kwargs):
            calls.append(source)
            return {"source": source, "status": "success", "run_id": None, "stats": {}}

        sched = scheduler.ConnectorScheduler(
            runner=runner, env=env, now=lambda: t0, rng=lambda: 0.0,
        )
        first = asyncio.run(sched.run_cycle())
        self.assertEqual(first["count"], 1)
        self.assertEqual(first["ran"][0]["source"], "rgb")
        self.assertEqual(
            first["ran"][0]["next_run_at"],
            lease.format_ts(t0 + timedelta(seconds=600)),
        )
        # Immediately restarting another cycle must not replay the missed run.
        second = asyncio.run(sched.run_cycle())
        self.assertEqual(second["count"], 0)
        self.assertEqual(second["ran"], [])
        self.assertEqual(calls, ["rgb"])
        conn = self._open()
        try:
            status = scheduler.scheduler_status(conn, now=t0, env=env)
            self.assertTrue(status["enabled"])
            self.assertEqual(
                status["next_run_at"],
                lease.format_ts(t0 + timedelta(seconds=600)),
            )
            rgb = next(item for item in status["sources"] if item["source"] == "rgb")
            self.assertFalse(rgb["due"])
            self.assertEqual(
                scheduler.next_due_delay(conn, now=t0, poll_interval=5.0), 5.0,
            )
        finally:
            conn.close()

    def test_default_runner_passes_trigger_scheduler_and_timeout(self):
        t0 = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)
        conn = self._open()
        try:
            scheduler.update_schedule(
                conn, "rgb", schedule_enabled=True, interval_seconds=600,
                limit=15, max_days=9, max_pages=3, detail_limit=12,
                jitter_seconds=0, next_run_at=lease.format_ts(t0 - timedelta(hours=1)),
            )
        finally:
            conn.close()
        env = {
            scheduler.SCHEDULER_ENABLED_ENV: "1",
            scheduler.SCHEDULER_RUN_TIMEOUT_ENV: "12.5",
        }
        called = []

        async def fake_run_source(source, **kwargs):
            called.append((source, dict(kwargs)))
            return {
                "source": source, "status": "success", "run_id": 77,
                "items_found": 0, "items_new": 0, "items_updated": 0,
                "items_failed": 0, "items_duplicate": 0, "items_skipped": 0,
                "error": "", "stats": {"stop_reason": "completed"},
            }

        sched = scheduler.ConnectorScheduler(
            env=env, now=lambda: t0, rng=lambda: 0.0,
        )
        with mock.patch.object(pipeline, "run_source", new=fake_run_source):
            cycle = asyncio.run(sched.run_cycle())
        self.assertEqual(cycle["count"], 1)
        entry = cycle["ran"][0]
        self.assertEqual(entry["source"], "rgb")
        self.assertEqual(entry["status"], "success")
        self.assertEqual(entry["run_id"], 77)
        self.assertEqual(
            entry["next_run_at"], lease.format_ts(t0 + timedelta(seconds=600))
        )
        self.assertEqual(len(called), 1)
        source, kwargs = called[0]
        self.assertEqual(source, "rgb")
        self.assertEqual(kwargs["limit"], 15)
        self.assertEqual(kwargs["max_days"], 9)
        self.assertEqual(kwargs["max_pages"], 3)
        self.assertEqual(kwargs["detail_limit"], 12)
        self.assertEqual(kwargs["trigger"], "scheduler")
        self.assertEqual(kwargs["timeout"], 12.5)

    def test_default_runner_integration_runs_pipeline_with_scheduler_trigger(self):
        t0 = lease.utc_now()
        conn = self._open()
        try:
            scheduler.update_schedule(
                conn, "rgb", schedule_enabled=True, interval_seconds=600,
                jitter_seconds=0, backoff_base_seconds=100,
                backoff_max_seconds=250, limit=5, max_days=2, max_pages=2,
                detail_limit=0, next_run_at=lease.format_ts(t0 - timedelta(hours=1)),
            )
        finally:
            conn.close()
        calls = []

        async def fake_fetch(key, **kwargs):
            calls.append({"key": key, **kwargs})
            return [], "", {"pages_fetched": 1}

        env = {scheduler.SCHEDULER_ENABLED_ENV: "1"}
        sched = scheduler.ConnectorScheduler(
            env=env, now=lambda: t0, rng=lambda: 0.0, run_timeout=5.0,
        )
        with mock.patch.object(pipeline, "fetch_source", new=fake_fetch):
            cycle = asyncio.run(sched.run_cycle())
        self.assertEqual(cycle["count"], 1)
        entry = cycle["ran"][0]
        self.assertEqual(entry["source"], "rgb")
        self.assertEqual(entry["status"], "success")
        self.assertIsInstance(entry["run_id"], int)
        self.assertEqual(
            entry["next_run_at"], lease.format_ts(t0 + timedelta(seconds=600))
        )
        self.assertEqual(entry["last_scheduled_at"], lease.format_ts(t0))
        self.assertEqual(entry["consecutive_failures"], 0)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["key"], "rgb")
        self.assertEqual(calls[0]["limit"], 5)
        self.assertEqual(calls[0]["max_days"], 2)
        self.assertEqual(calls[0]["max_pages"], 2)
        self.assertEqual(calls[0]["detail_limit"], 0)
        self.assertEqual(calls[0]["demo"], False)
        conn = self._open()
        try:
            row = conn.execute(
                "SELECT * FROM agent_runs WHERE id=?", (entry["run_id"],)
            ).fetchone()
            self.assertEqual(row["source"], "rgb")
            self.assertEqual(row["trigger"], "scheduler")
            self.assertEqual(row["status"], "success")
            self.assertEqual(row["stop_reason"], "completed")
            self.assertEqual(row["pages_fetched"], 1)
            self.assertTrue(row["started_at"])
            self.assertTrue(row["finished_at"])
            params = json.loads(row["parameters_json"])
            self.assertEqual(
                {k: params[k] for k in ("limit", "max_days", "max_pages", "detail_limit")},
                {"limit": 5, "max_days": 2, "max_pages": 2, "detail_limit": 0},
            )
            self.assertIsNone(lease.get_lease(conn, "rgb"))
            stored = scheduler.get_schedule(conn, "rgb")
            self.assertEqual(stored["consecutive_failures"], 0)
            self.assertEqual(
                stored["next_run_at"], lease.format_ts(t0 + timedelta(seconds=600))
            )
        finally:
            conn.close()
        self.assertEqual(pipeline.active_source_runs(), set())

    def test_run_with_lease_already_held_is_skipped_and_rescheduled(self):
        conn = self._open()
        try:
            manual = lease.acquire_run(
                conn, "rgb", owner_id="external-owner", ttl_seconds=600,
            )
            scheduler.update_schedule(
                conn, "rgb", schedule_enabled=True, interval_seconds=600,
                jitter_seconds=0, backoff_base_seconds=300,
                backoff_max_seconds=3600, limit=5, max_days=1, max_pages=1,
                detail_limit=0, next_run_at="2020-01-01T00:00:00+00:00",
            )
        finally:
            conn.close()
        t0 = lease.utc_now()
        calls = []

        async def fake_fetch(key, **kwargs):
            calls.append(1)
            return [], "", {}

        env = {scheduler.SCHEDULER_ENABLED_ENV: "1"}
        sched = scheduler.ConnectorScheduler(
            env=env, now=lambda: t0, rng=lambda: 0.0, run_timeout=5.0,
        )
        with mock.patch.object(pipeline, "fetch_source", new=fake_fetch):
            cycle = asyncio.run(sched.run_cycle())
        self.assertEqual(cycle["count"], 1)
        entry = cycle["ran"][0]
        self.assertEqual(entry["source"], "rgb")
        self.assertEqual(entry["status"], "skipped")
        self.assertTrue(entry["result"]["blocked"])
        self.assertIsNone(entry["result"]["run_id"])
        self.assertEqual(
            entry["next_run_at"], lease.format_ts(t0 + timedelta(seconds=300))
        )
        self.assertEqual(entry["consecutive_failures"], 0)
        self.assertEqual(calls, [])
        conn = self._open()
        try:
            rows = conn.execute(
                "SELECT * FROM agent_runs WHERE source='rgb'"
            ).fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["id"], manual["run_id"])
            self.assertEqual(rows[0]["status"], "running")
            stored_lease = lease.get_lease(conn, "rgb")
            self.assertEqual(stored_lease["owner_id"], "external-owner")
            self.assertEqual(stored_lease["run_id"], manual["run_id"])
            stored = scheduler.get_schedule(conn, "rgb")
            self.assertEqual(stored["consecutive_failures"], 0)
            self.assertEqual(
                stored["next_run_at"], lease.format_ts(t0 + timedelta(seconds=300))
            )
        finally:
            conn.close()

    def test_run_forever_max_cycles_and_sleep_delays(self):
        t0 = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)
        old = lease.format_ts(t0 - timedelta(hours=1))
        conn = self._open()
        try:
            scheduler.update_schedule(
                conn, "rgb", schedule_enabled=True, interval_seconds=600,
                jitter_seconds=0, backoff_base_seconds=100,
                backoff_max_seconds=250, next_run_at=old,
            )
        finally:
            conn.close()

        calls = []

        async def runner(source, **kwargs):
            calls.append(source)
            return {"source": source, "status": "success", "run_id": None, "stats": {}}

        # Disabled: cycles still poll but never claim/run anything.
        sleeps = []

        async def fake_sleep(delay):
            sleeps.append(delay)

        sched_off = scheduler.ConnectorScheduler(
            runner=runner, env={scheduler.SCHEDULER_ENABLED_ENV: "0"},
            now=lambda: t0, rng=lambda: 0.0, sleep=fake_sleep,
            poll_interval=0.25,
        )
        summary_off = asyncio.run(sched_off.run_forever(max_cycles=2))
        self.assertFalse(summary_off["enabled"])
        self.assertEqual(summary_off["cycles"], 2)
        self.assertEqual(summary_off["ran"], [])
        self.assertTrue(summary_off["stopped"])
        self.assertEqual(sleeps, [0.25])
        self.assertEqual(calls, [])

        # Enabled with a due source: runs once across cycles, then idles.
        sleeps2 = []

        async def fake_sleep2(delay):
            sleeps2.append(delay)

        sched_on = scheduler.ConnectorScheduler(
            runner=runner, env={scheduler.SCHEDULER_ENABLED_ENV: "1"},
            now=lambda: t0, rng=lambda: 0.0, sleep=fake_sleep2,
            poll_interval=0.25,
        )
        summary_on = asyncio.run(sched_on.run_forever(max_cycles=2))
        self.assertTrue(summary_on["enabled"])
        self.assertEqual(summary_on["cycles"], 2)
        self.assertEqual(len(summary_on["ran"]), 1)
        self.assertEqual(summary_on["ran"][0]["source"], "rgb")
        self.assertTrue(summary_on["stopped"])
        self.assertEqual(calls, ["rgb"])
        self.assertEqual(sleeps2, [0.25])
        self.assertEqual(summary_on["last_cycle"]["count"], 0)
        conn = self._open()
        try:
            stored = scheduler.get_schedule(conn, "rgb")
            self.assertEqual(
                stored["next_run_at"], lease.format_ts(t0 + timedelta(seconds=600))
            )
        finally:
            conn.close()

    def test_run_forever_stops_between_due_sources_on_shutdown(self):
        t0 = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)
        conn = self._open()
        try:
            scheduler.update_schedule(
                conn, "rgb", schedule_enabled=True, interval_seconds=600,
                jitter_seconds=0, next_run_at=None,
            )
            scheduler.update_schedule(
                conn, "ponisha", schedule_enabled=True, interval_seconds=300,
                jitter_seconds=0,
                next_run_at=lease.format_ts(t0 - timedelta(hours=1)),
            )
        finally:
            conn.close()
        holder = {}
        calls = []

        async def runner(source, **kwargs):
            calls.append(source)
            if source == "rgb":
                holder["sched"].request_shutdown()
            return {"source": source, "status": "success", "run_id": None, "stats": {}}

        sched = scheduler.ConnectorScheduler(
            runner=runner, env={scheduler.SCHEDULER_ENABLED_ENV: "1"},
            now=lambda: t0, rng=lambda: 0.0,
        )
        holder["sched"] = sched
        cycle = asyncio.run(sched.run_cycle())
        self.assertEqual(cycle["count"], 1)
        self.assertEqual([entry["source"] for entry in cycle["ran"]], ["rgb"])
        self.assertEqual(calls, ["rgb"])
        conn = self._open()
        try:
            ponisha_row = scheduler.get_schedule(conn, "ponisha")
            self.assertIsNone(ponisha_row["last_scheduled_at"])
            self.assertEqual(
                ponisha_row["next_run_at"],
                lease.format_ts(t0 - timedelta(hours=1)),
            )
            rgb_row = scheduler.get_schedule(conn, "rgb")
            self.assertEqual(
                rgb_row["next_run_at"], lease.format_ts(t0 + timedelta(seconds=600))
            )
        finally:
            conn.close()

    def test_shutdown_cancels_active_run_and_finishes(self):
        async def scenario():
            t0 = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)
            conn = self._open()
            try:
                scheduler.update_schedule(
                    conn, "rgb", schedule_enabled=True, interval_seconds=60,
                    jitter_seconds=0,
                    next_run_at=lease.format_ts(t0 - timedelta(hours=1)),
                )
            finally:
                conn.close()
            started = asyncio.Event()
            state = {"cancelled": False}

            async def slow_runner(source, **kwargs):
                started.set()
                try:
                    await asyncio.sleep(10)
                except asyncio.CancelledError:
                    state["cancelled"] = True
                    raise
                return {"source": source, "status": "success"}

            sched = scheduler.ConnectorScheduler(
                runner=slow_runner, env={scheduler.SCHEDULER_ENABLED_ENV: "1"},
                poll_interval=0.05,
            )
            task = asyncio.create_task(sched.run_forever())
            await asyncio.wait_for(started.wait(), timeout=2)
            done = await sched.shutdown(cancel_active=True, wait_timeout=2.0)
            self.assertTrue(done)
            summary = await asyncio.wait_for(task, timeout=2.0)
            return summary, state

        summary, state = asyncio.run(scenario())
        self.assertTrue(state["cancelled"])
        self.assertTrue(summary["stopped"])
        self.assertEqual(summary["cycles"], 0)
        self.assertEqual(summary["ran"], [])

    def test_shutdown_graceful_lets_active_run_finish(self):
        async def scenario():
            t0 = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)
            conn = self._open()
            try:
                scheduler.update_schedule(
                    conn, "rgb", schedule_enabled=True, interval_seconds=60,
                    jitter_seconds=0,
                    next_run_at=lease.format_ts(t0 - timedelta(hours=1)),
                )
            finally:
                conn.close()
            started = asyncio.Event()
            release = asyncio.Event()
            state = {"completed": False}

            async def gated_runner(source, **kwargs):
                started.set()
                await release.wait()
                state["completed"] = True
                return {"source": source, "status": "success", "stats": {}}

            sched = scheduler.ConnectorScheduler(
                runner=gated_runner, env={scheduler.SCHEDULER_ENABLED_ENV: "1"},
                poll_interval=0.05,
            )
            task = asyncio.create_task(sched.run_forever())
            await asyncio.wait_for(started.wait(), timeout=2)
            done_now = await sched.shutdown(cancel_active=False, wait_timeout=0.05)
            self.assertFalse(done_now)
            release.set()
            summary = await asyncio.wait_for(task, timeout=2.0)
            return summary, state

        summary, state = asyncio.run(scenario())
        self.assertTrue(state["completed"])
        self.assertTrue(summary["stopped"])
        self.assertEqual(summary["cycles"], 1)
        self.assertEqual(len(summary["ran"]), 1)
        self.assertEqual(summary["ran"][0]["source"], "rgb")
        self.assertEqual(summary["ran"][0]["status"], "success")
        conn = self._open()
        try:
            stored = scheduler.get_schedule(conn, "rgb")
            self.assertEqual(stored["consecutive_failures"], 0)
            self.assertIsNotNone(stored["next_run_at"])
            self.assertEqual(stored["last_scheduled_at"] is not None, True)
        finally:
            conn.close()

    def test_run_scheduler_once_and_sync_run_forever_wrappers(self):
        t0 = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)
        old = lease.format_ts(t0 - timedelta(hours=1))
        conn = self._open()
        try:
            scheduler.update_schedule(
                conn, "rgb", schedule_enabled=True, interval_seconds=600,
                jitter_seconds=0, next_run_at=old,
            )
            scheduler.update_schedule(
                conn, "ponisha", schedule_enabled=True, interval_seconds=300,
                jitter_seconds=0, next_run_at=old,
            )
        finally:
            conn.close()
        calls = []

        async def runner(source, **kwargs):
            calls.append(source)
            return {"source": source, "status": "success", "run_id": None, "stats": {}}

        env = {scheduler.SCHEDULER_ENABLED_ENV: "1"}
        cycle = asyncio.run(scheduler.run_scheduler_once(
            runner=runner, env=env, now=lambda: t0, rng=lambda: 0.0,
        ))
        self.assertEqual(cycle["count"], 2)
        ran_sources = [entry["source"] for entry in cycle["ran"]]
        self.assertEqual(set(ran_sources), {"rgb", "ponisha"})
        self.assertEqual(set(calls), {"rgb", "ponisha"})
        conn = self._open()
        try:
            scheduler.update_schedule(
                conn, "rgb", interval_seconds=600, jitter_seconds=0,
                next_run_at=lease.format_ts(t0 - timedelta(hours=1)),
            )
            scheduler.update_schedule(
                conn, "ponisha", interval_seconds=300, jitter_seconds=0,
                next_run_at=lease.format_ts(t0 - timedelta(hours=1)),
            )
        finally:
            conn.close()
        calls.clear()
        summary = scheduler.run_forever(
            max_cycles=1, runner=runner, env=env, now=lambda: t0, rng=lambda: 0.0,
        )
        self.assertEqual(summary["cycles"], 1)
        self.assertTrue(summary["stopped"])
        self.assertEqual(len(summary["ran"]), 2)
        self.assertEqual(len(calls), 2)


class _MonitoringTest(_TempDBTestCase):
    def test_source_health_states_and_required_fields(self):
        t0 = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)
        conn = self._open()
        try:
            # rgb: pristine healthy source with real recent data and schedule.
            self._insert_raw(conn, "rgb", t0 - timedelta(minutes=30), "rgb-raw")
            self._insert_opportunity(
                conn, "rgb", t0 - timedelta(minutes=20), "rgb-opp"
            )
            conn.commit()
            rgb_run = self._insert_run(
                "rgb", "success", finished_at=t0 - timedelta(hours=1),
                duration_ms=500, pages_fetched=2, items_found=3,
                stop_reason="completed",
                stats={"pages_fetched": 2, "fetch_errors": 0},
                parameters={"limit": 10, "max_days": 5},
            )
            next_rgb = lease.format_ts(t0 + timedelta(minutes=10))
            scheduler.update_schedule(
                conn, "rgb", schedule_enabled=True, interval_seconds=600,
                next_run_at=next_rgb,
            )

            # ponisha: latest failed run -> warning + recent errors.
            self._insert_raw(conn, "ponisha", t0 - timedelta(minutes=15), "p-raw")
            conn.commit()
            failed_id = self._insert_run(
                "ponisha", "failed", finished_at=t0 - timedelta(minutes=10),
                duration_ms=500, pages_fetched=1, items_found=0,
                stop_reason="source_error", error="boom",
                stats={"pages_fetched": 1, "fetch_errors": 1},
            )

            # karlancer: robots policy block -> blocked.
            self._insert_run(
                "karlancer", "success", finished_at=t0 - timedelta(minutes=10),
                duration_ms=100, pages_fetched=1, items_found=1,
                stop_reason="robots_disallowed",
            )

            # parscoders: concurrent-run skip is NOT a site block.
            self._insert_run(
                "parscoders", "skipped", finished_at=t0 - timedelta(minutes=5),
                duration_ms=5, pages_fetched=0,
                stop_reason="concurrent_run_blocked", error="busy",
            )

            # lancerify: successful run but data older than stale threshold.
            self._insert_opportunity(
                conn, "lancerify", t0 - timedelta(hours=25), "l-old"
            )
            conn.commit()
            self._insert_run(
                "lancerify", "success", finished_at=t0 - timedelta(hours=26),
                duration_ms=100, pages_fetched=1, items_found=1,
                stop_reason="completed",
            )

            # termit: disabled source -> disabled regardless of runs.
            pipeline.set_enabled(conn, "termit", False)

            rgb = monitoring.get_source_health(conn, "rgb", now=t0)
            self.assertIsNotNone(rgb)
            self.assertEqual(rgb["health"], "healthy")
            self.assertEqual(rgb["status"], "healthy")
            self.assertEqual(rgb["derived_status"], "healthy")
            self.assertEqual(rgb["health_reasons"], [])
            self.assertEqual(rgb["reasons"], [])
            self.assertTrue(rgb["implemented"])
            self.assertTrue(rgb["enabled"])
            self.assertEqual(rgb["source_status"], "implemented")
            self.assertEqual(rgb["last_status"], "success")
            self.assertEqual(rgb["last_run_id"], rgb_run)
            self.assertEqual(rgb["last_success_run_id"], rgb_run)
            self.assertEqual(rgb["last_error"], "")
            self.assertEqual(rgb["last_stop_reason"], "completed")
            self.assertEqual(
                rgb["last_success_at"], lease.format_ts(t0 - timedelta(hours=1))
            )
            self.assertEqual(
                rgb["last_run_at"], lease.format_ts(t0 - timedelta(hours=1))
            )
            self.assertEqual(
                rgb["last_data_received_at"],
                lease.format_ts(t0 - timedelta(minutes=20)),
            )
            self.assertEqual(rgb["last_data_age_seconds"], 1200)
            self.assertEqual(rgb["duration_ms"], 500)
            self.assertEqual(
                rgb["recent_duration_ms"],
                {"last": 500, "average": 500.0, "max": 500, "samples": 1},
            )
            self.assertEqual(rgb["pages_fetched"], 2)
            self.assertEqual(rgb["items_found"], 3)
            self.assertEqual(rgb["fetch_errors"], 0)
            self.assertEqual(
                rgb["recent_stats"],
                {
                    "window_hours": 24.0, "runs": 1, "success": 1,
                    "warning": 0, "errors": 0, "success_rate": 1.0,
                    "error_rate": 0.0, "warning_rate": 0.0,
                    "pages_fetched": 2, "items_found": 3, "fetch_errors": 0,
                },
            )
            self.assertEqual(rgb["success_rate"], 1.0)
            self.assertEqual(rgb["error_rate"], 0.0)
            self.assertFalse(rgb["lease"]["active"])
            self.assertFalse(rgb["lease"]["expired"])
            self.assertFalse(rgb["lease_active"])
            self.assertIsNone(rgb["active_run"])
            self.assertTrue(rgb["schedule_enabled"])
            self.assertEqual(rgb["next_run_at"], next_rgb)
            self.assertEqual(rgb["schedule"]["next_run_at"], next_rgb)
            self.assertEqual(rgb["last_run"]["parameters"], {"limit": 10, "max_days": 5})
            self.assertEqual(rgb["last_run"]["stats"]["pages_fetched"], 2)

            ponisha = monitoring.get_source_health(conn, "ponisha", now=t0)
            self.assertEqual(ponisha["health"], "warning")
            self.assertEqual(ponisha["last_run_id"], failed_id)
            self.assertEqual(ponisha["last_status"], "failed")
            self.assertEqual(ponisha["last_error"], "boom")
            self.assertEqual(ponisha["last_stop_reason"], "source_error")
            self.assertEqual(ponisha["recent_stats"]["errors"], 1)
            self.assertEqual(ponisha["recent_stats"]["error_rate"], 1.0)
            self.assertEqual(ponisha["error_rate"], 1.0)
            self.assertIn("last_run_failed", ponisha["health_reasons"])
            self.assertIn("recent_errors", ponisha["health_reasons"])
            self.assertIn("stop_reason:source_error", ponisha["health_reasons"])

            karlancer = monitoring.get_source_health(conn, "karlancer", now=t0)
            self.assertEqual(karlancer["health"], "blocked")
            self.assertIn("blocked:robots_disallowed", karlancer["health_reasons"])

            parscoders = monitoring.get_source_health(conn, "parscoders", now=t0)
            self.assertEqual(parscoders["health"], "warning")
            self.assertNotEqual(parscoders["health"], "blocked")
            self.assertIn(
                "stop_reason:concurrent_run_blocked",
                parscoders["health_reasons"],
            )
            self.assertFalse(
                any("blocked" in reason and "concurrent" not in reason
                    for reason in parscoders["health_reasons"])
            )

            lancerify = monitoring.get_source_health(conn, "lancerify", now=t0)
            self.assertEqual(lancerify["health"], "stale")
            self.assertIn("stale_data", lancerify["health_reasons"])
            self.assertEqual(lancerify["recent_stats"]["runs"], 0)
            self.assertEqual(
                lancerify["last_data_received_at"],
                lease.format_ts(t0 - timedelta(hours=25)),
            )
            self.assertEqual(lancerify["last_data_age_seconds"], 25 * 3600)

            termit = monitoring.get_source_health(conn, "termit", now=t0)
            self.assertEqual(termit["health"], "disabled")
            self.assertFalse(termit["enabled"])
            self.assertIn("source_disabled", termit["health_reasons"])

            dorlancer = monitoring.get_source_health(conn, "dorlancer", now=t0)
            self.assertEqual(dorlancer["health"], "warning")
            self.assertIn("no_runs_yet", dorlancer["health_reasons"])
            self.assertIsNone(dorlancer["last_run"])
            self.assertEqual(dorlancer["last_status"], "")
            self.assertEqual(dorlancer["last_run_id"], None)

            # Slow run requires the configurable duration threshold.
            self._insert_raw(conn, "karkon", t0 - timedelta(minutes=5), "k-raw")
            conn.commit()
            self._insert_run(
                "karkon", "success", finished_at=t0 - timedelta(minutes=10),
                duration_ms=1500, pages_fetched=1, items_found=1,
                stop_reason="completed",
            )
            with _env_vars(PROJECTX_MONITOR_SLOW_MS="1000"):
                karkon = monitoring.get_source_health(conn, "karkon", now=t0)
            self.assertEqual(karkon["health"], "slow")
            self.assertIn("slow_run", karkon["health_reasons"])
            self.assertEqual(karkon["duration_ms"], 1500)
            self.assertIsNone(monitoring.get_source_health(conn, "unknown", now=t0))
        finally:
            conn.close()

    def test_recent_window_rates_and_aggregates(self):
        t0 = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)
        conn = self._open()
        try:
            self._insert_run(
                "rgb", "success", finished_at=t0 - timedelta(hours=30),
                duration_ms=9000, pages_fetched=9, items_found=9,
                stop_reason="completed", stats={"fetch_errors": 7},
            )
            self._insert_run(
                "rgb", "success", finished_at=t0 - timedelta(hours=4),
                duration_ms=1000, pages_fetched=2, items_found=3,
                stop_reason="completed", stats={"fetch_errors": 1},
                trigger="scheduler",
            )
            second_success_id = self._insert_run(
                "rgb", "success", finished_at=t0 - timedelta(hours=3),
                duration_ms=2000, pages_fetched=4, items_found=5,
                stop_reason="completed", stats={"fetch_errors": 0},
                trigger="scheduler",
            )
            self._insert_run(
                "rgb", "warning", finished_at=t0 - timedelta(hours=2),
                duration_ms=3000, pages_fetched=1, items_found=2,
                stop_reason="fetch_error", error="partial",
                stats={"fetch_errors": 2},
            )
            latest_id = self._insert_run(
                "rgb", "failed", finished_at=t0 - timedelta(hours=1),
                duration_ms=4000, pages_fetched=3, items_found=1,
                stop_reason="source_error", error="boom",
                stats={"fetch_errors": 3},
            )
            with _env_vars(
                PROJECTX_MONITOR_WINDOW_HOURS=None,
                PROJECTX_MONITOR_STALE_HOURS=None,
                PROJECTX_MONITOR_SLOW_MS=None,
            ):
                health = monitoring.get_source_health(conn, "rgb", now=t0)
            self.assertEqual(health["health"], "warning")
            self.assertEqual(health["last_run_id"], latest_id)
            self.assertEqual(health["last_success_run_id"], second_success_id)
            self.assertEqual(
                health["last_success_at"], lease.format_ts(t0 - timedelta(hours=3))
            )
            self.assertEqual(
                health["last_run_at"], lease.format_ts(t0 - timedelta(hours=1))
            )
            self.assertEqual(health["last_status"], "failed")
            self.assertEqual(health["last_error"], "boom")
            self.assertEqual(health["duration_ms"], 4000)
            self.assertEqual(
                health["recent_duration_ms"],
                {"last": 4000, "average": 2500.0, "max": 4000, "samples": 4},
            )
            self.assertEqual(health["pages_fetched"], 3)
            self.assertEqual(health["items_found"], 1)
            self.assertEqual(health["fetch_errors"], 3)
            stats = health["recent_stats"]
            self.assertEqual(stats["window_hours"], 24.0)
            self.assertEqual(stats["runs"], 4)
            self.assertEqual(stats["success"], 2)
            self.assertEqual(stats["warning"], 1)
            self.assertEqual(stats["errors"], 1)
            self.assertEqual(stats["success_rate"], 0.5)
            self.assertEqual(stats["warning_rate"], 0.25)
            self.assertEqual(stats["error_rate"], 0.25)
            self.assertEqual(stats["pages_fetched"], 10)
            self.assertEqual(stats["items_found"], 11)
            self.assertEqual(stats["fetch_errors"], 6)
            self.assertEqual(health["success_rate"], 0.5)
            self.assertEqual(health["error_rate"], 0.25)
            self.assertIn("recent_errors", health["health_reasons"])
            self.assertIn("last_run_failed", health["health_reasons"])
        finally:
            conn.close()

    def test_lease_states_blocked_status_and_schedule_failures(self):
        t0 = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)
        conn = self._open()
        try:
            acquired = lease.acquire_run(
                conn, "rgb", owner_id="monitor-owner", ttl_seconds=10, now=t0,
            )
            active = monitoring.get_source_health(
                conn, "rgb", now=t0 + timedelta(seconds=5),
            )
            self.assertTrue(active["lease"]["active"])
            self.assertFalse(active["lease"]["expired"])
            self.assertTrue(active["lease_active"])
            self.assertEqual(active["lease"]["owner_id"], "monitor-owner")
            self.assertEqual(active["lease"]["run_id"], acquired["run_id"])
            self.assertIsNotNone(active["active_run"])
            self.assertEqual(active["active_run"]["id"], acquired["run_id"])
            self.assertEqual(active["active_run"]["status"], "running")
            self.assertEqual(active["active_run"]["source"], "rgb")
            self.assertEqual(active["active_run"]["stats"], {})
            self.assertEqual(active["active_run"]["parameters"], {})
            self.assertIn("run_in_progress", active["health_reasons"])
            self.assertIn(active["health"], ("healthy", "warning"))

            expired = monitoring.get_source_health(
                conn, "rgb", now=t0 + timedelta(seconds=11),
            )
            self.assertFalse(expired["lease"]["active"])
            self.assertTrue(expired["lease"]["expired"])
            self.assertFalse(expired["lease_active"])
            self.assertEqual(expired["health"], "warning")
            self.assertIn("lease_expired", expired["health_reasons"])
            self.assertIn("run_in_progress", expired["health_reasons"])

            self._insert_run(
                "dorlancer", "success", finished_at=t0 - timedelta(minutes=5),
                duration_ms=100, pages_fetched=1, items_found=1,
                stop_reason="robots_disallowed",
            )
            blocked = monitoring.get_source_health(conn, "dorlancer", now=t0)
            self.assertEqual(blocked["health"], "blocked")
            self.assertIn("blocked:robots_disallowed", blocked["health_reasons"])

            self._insert_run(
                "karlancer", "success", finished_at=t0 - timedelta(minutes=5),
                duration_ms=100, pages_fetched=1, items_found=1,
                stop_reason="completed",
            )
            self._insert_raw(
                conn, "karlancer", t0 - timedelta(minutes=4), "karlancer-data"
            )
            conn.commit()
            scheduler.update_schedule(conn, "karlancer", consecutive_failures=2)
            failing = monitoring.get_source_health(conn, "karlancer", now=t0)
            self.assertEqual(failing["health"], "warning")
            self.assertIn("consecutive_failures", failing["health_reasons"])
            self.assertEqual(failing["health_reasons"].count("consecutive_failures"), 1)
        finally:
            conn.close()

    def test_monitoring_summary_counts_next_run_and_lease_totals(self):
        t0 = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)
        conn = self._open()
        try:
            # healthy rgb
            self._insert_raw(conn, "rgb", t0 - timedelta(minutes=10), "rgb-raw")
            conn.commit()
            self._insert_run(
                "rgb", "success", finished_at=t0 - timedelta(minutes=20),
                duration_ms=100, pages_fetched=1, items_found=1,
                stop_reason="completed",
            )
            earliest = lease.format_ts(t0 + timedelta(minutes=30))
            scheduler.update_schedule(
                conn, "rgb", schedule_enabled=True, next_run_at=lease.format_ts(t0 + timedelta(hours=2)),
            )
            scheduler.update_schedule(
                conn, "ponisha", schedule_enabled=True, next_run_at=earliest,
            )
            scheduler.update_schedule(
                conn, "parscoders", schedule_enabled=True,
                next_run_at=lease.format_ts(t0 + timedelta(minutes=45)),
            )
            scheduler.update_schedule(
                conn, "lancerify", schedule_enabled=False,
                next_run_at=lease.format_ts(t0 - timedelta(hours=5)),
            )
            # warning ponisha
            self._insert_run(
                "ponisha", "failed", finished_at=t0 - timedelta(minutes=10),
                duration_ms=100, pages_fetched=1, stop_reason="source_error",
                error="boom",
            )
            # blocked karlancer
            self._insert_run(
                "karlancer", "success", finished_at=t0 - timedelta(minutes=10),
                duration_ms=100, pages_fetched=1, items_found=1,
                stop_reason="robots_disallowed",
            )
            # stale lancerify
            self._insert_opportunity(
                conn, "lancerify", t0 - timedelta(hours=25), "stale"
            )
            conn.commit()
            self._insert_run(
                "lancerify", "success", finished_at=t0 - timedelta(hours=26),
                duration_ms=100, pages_fetched=1, items_found=1,
                stop_reason="completed",
            )
            # slow karkon
            self._insert_raw(conn, "karkon", t0 - timedelta(minutes=10), "k-raw")
            conn.commit()
            self._insert_run(
                "karkon", "success", finished_at=t0 - timedelta(minutes=20),
                duration_ms=2000, pages_fetched=1, items_found=1,
                stop_reason="completed",
            )
            # no-runs warning parscoders; disabled termit and dorlancer
            pipeline.set_enabled(conn, "termit", False)
            pipeline.set_enabled(conn, "dorlancer", False)
            with _env_vars(
                PROJECTX_MONITOR_SLOW_MS="1000",
                PROJECTX_MONITOR_WINDOW_HOURS=None,
                PROJECTX_MONITOR_STALE_HOURS=None,
                PROJECTX_SCHEDULER_ENABLED="0",
            ):
                summary = monitoring.monitoring_summary(conn, now=t0)
            self.assertEqual(summary["generated_at"], lease.format_ts(t0))
            self.assertFalse(summary["scheduler_enabled"])
            self.assertEqual(summary["total"], 8)
            self.assertEqual(summary["enabled"], 6)
            self.assertEqual(len(summary["sources"]), 8)
            self.assertEqual(
                summary["counts"],
                {
                    "healthy": 1, "warning": 2, "blocked": 1, "slow": 1,
                    "stale": 1, "disabled": 2,
                },
            )
            self.assertEqual(summary["active_leases"], 0)
            self.assertEqual(summary["expired_leases"], 0)
            self.assertEqual(summary["next_run_at"], earliest)

            lease.acquire_run(
                conn, "rgb", owner_id="summary-active", ttl_seconds=100, now=t0,
            )
            lease.acquire_run(
                conn, "parscoders", owner_id="summary-expired", ttl_seconds=10, now=t0,
            )
            with _env_vars(
                PROJECTX_MONITOR_SLOW_MS="1000",
                PROJECTX_MONITOR_WINDOW_HOURS=None,
                PROJECTX_MONITOR_STALE_HOURS=None,
                PROJECTX_SCHEDULER_ENABLED="1",
            ):
                after = monitoring.monitoring_summary(
                    conn, now=t0 + timedelta(seconds=20)
                )
            self.assertTrue(after["scheduler_enabled"])
            self.assertEqual(after["active_leases"], 1)
            self.assertEqual(after["expired_leases"], 1)
            self.assertEqual(after["counts"], summary["counts"])
            rgb = next(item for item in after["sources"] if item["source"] == "rgb")
            self.assertTrue(rgb["lease"]["active"])
            self.assertIn("run_in_progress", rgb["health_reasons"])
            parscoders = next(
                item for item in after["sources"] if item["source"] == "parscoders"
            )
            self.assertTrue(parscoders["lease"]["expired"])
            self.assertIn("lease_expired", parscoders["health_reasons"])
        finally:
            conn.close()

    def test_source_run_history_pagination_filters_and_validation(self):
        t0 = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)
        conn = self._open()
        try:
            ids = []
            statuses = ["failed", "success", "warning", "success", "success"]
            triggers = ["manual", "scheduler", "scheduler", "manual", "api"]
            for index, (status, trigger) in enumerate(zip(statuses, triggers)):
                ids.append(self._insert_run(
                    "rgb", status, finished_at=t0 - timedelta(hours=5 - index),
                    duration_ms=100 * (index + 1), pages_fetched=index + 1,
                    items_found=index, stop_reason="completed" if status == "success" else "source_error",
                    error="" if status == "success" else "err",
                    trigger=trigger,
                    stats={"pages_fetched": index + 1, "fetch_errors": index % 2},
                    parameters={"limit": 10},
                ))
            self._insert_run(
                "ponisha", "success", finished_at=t0, duration_ms=10,
            )
            page1 = monitoring.source_run_history(conn, "rgb", page=1, per_page=2)
            self.assertEqual(page1["source"], "rgb")
            self.assertEqual(page1["page"], 1)
            self.assertEqual(page1["per_page"], 2)
            self.assertEqual(page1["limit"], 2)
            self.assertEqual(page1["offset"], 0)
            self.assertEqual(page1["total"], 5)
            self.assertEqual(page1["pages"], 3)
            self.assertTrue(page1["has_more"])
            self.assertEqual([run["id"] for run in page1["runs"]], [ids[4], ids[3]])
            first = page1["runs"][0]
            self.assertEqual(first["status"], "success")
            self.assertEqual(first["trigger"], "api")
            self.assertEqual(first["stats"]["pages_fetched"], 5)
            self.assertEqual(first["parameters"], {"limit": 10})
            self.assertEqual(first["stop_reason"], "completed")
            self.assertEqual(first["fetch_errors"], 0)
            self.assertIn("started_at", first)

            page3 = monitoring.source_run_history(conn, "rgb", page=3, per_page=2)
            self.assertEqual(page3["page"], 3)
            self.assertEqual(page3["offset"], 4)
            self.assertFalse(page3["has_more"])
            self.assertEqual([run["id"] for run in page3["runs"]], [ids[0]])

            limited = monitoring.source_run_history(
                conn, "rgb", limit=2, offset=2
            )
            self.assertEqual(limited["per_page"], 2)
            self.assertEqual(limited["limit"], 2)
            self.assertEqual(limited["offset"], 2)
            self.assertEqual(limited["page"], 2)
            self.assertEqual([run["id"] for run in limited["runs"]], [ids[2], ids[1]])

            success = monitoring.source_run_history(
                conn, "rgb", status="success", per_page=10
            )
            self.assertEqual(success["total"], 3)
            self.assertTrue(all(run["status"] == "success" for run in success["runs"]))
            scheduled = monitoring.source_run_history(
                conn, "rgb", trigger="scheduler", per_page=10
            )
            self.assertEqual(scheduled["total"], 2)
            self.assertTrue(
                all(run["trigger"] == "scheduler" for run in scheduled["runs"])
            )
            combined = monitoring.source_run_history(
                conn, "rgb", status="warning", trigger="scheduler", per_page=10
            )
            self.assertEqual(combined["total"], 1)
            self.assertEqual(combined["runs"][0]["id"], ids[2])

            clamped = monitoring.source_run_history(conn, "rgb", per_page=500)
            self.assertEqual(clamped["per_page"], 100)
            self.assertIsNone(monitoring.source_run_history(conn, "unknown"))
            with self.assertRaises(ValueError):
                monitoring.source_run_history(conn, "rgb", per_page=0)
            with self.assertRaises(ValueError):
                monitoring.source_run_history(conn, "rgb", limit=0)
        finally:
            conn.close()


class _AdminAPITest(_TempDBTestCase):
    def setUp(self):
        super().setUp()
        conn = self._open()
        try:
            verified = datetime.now(timezone.utc).isoformat()
            self.tokens = {}
            for name, role in (("admin", "admin"), ("user", "user")):
                cur = conn.execute(
                    """INSERT INTO users(
                         email, name, password_hash, email_verified_at,
                         account_role, skills, keywords, specialty)
                       VALUES(?,?,?,?,?,?,?,?)""",
                    (
                        f"{name}@example.test", f"{name} user", "", verified,
                        role, "", "", "برنامه‌نویس وب",
                    ),
                )
                self.tokens[name] = main.issue_session(conn, cur.lastrowid)
            conn.commit()
        finally:
            conn.close()
        self.origin = sorted(security.ALLOWED_ORIGINS)[0]
        self.client = TestClient(main.app)

    def tearDown(self):
        self.client.close()
        super().tearDown()

    def _headers(self, who=None, *, origin=False, extra=None):
        headers = {}
        if who:
            headers["Cookie"] = f"{security.COOKIE_NAME}={self.tokens[who]}"
        if origin:
            headers["Origin"] = self.origin
        if extra:
            headers.update(extra)
        return headers

    def test_admin_endpoints_auth_boundaries_health_and_runs_contract(self):
        admin_only_gets = [
            "/api/admin/monitoring/summary",
            "/api/admin/monitoring/sources/rgb",
            "/api/admin/monitoring/sources/rgb/runs",
            "/api/admin/scheduler",
            "/api/admin/scheduler/schedules",
            "/api/admin/scheduler/schedules/rgb",
        ]
        with _env_vars(PROJECTX_SCHEDULER_ENABLED=None):
            for path in admin_only_gets:
                with self.subTest(path=path):
                    guest = self.client.get(path)
                    self.assertEqual(guest.status_code, 401, guest.text)
                    normal = self.client.get(
                        path, headers=self._headers("user")
                    )
                    self.assertEqual(normal.status_code, 403, normal.text)
                    admin = self.client.get(
                        path, headers=self._headers("admin")
                    )
                    self.assertEqual(admin.status_code, 200, admin.text)

            patch_body = {"interval_seconds": 120}
            for method, path, kwargs in (
                ("patch", "/api/admin/scheduler/schedules/rgb", {"json": patch_body}),
                ("post", "/api/admin/scheduler/schedules/rgb/enable", {}),
                ("post", "/api/admin/scheduler/schedules/rgb/disable", {}),
                ("post", "/api/agent/run", {"params": {"source": "rgb"}}),
            ):
                with self.subTest(method=method, path=path):
                    call = getattr(self.client, method)
                    guest = call(
                        path, headers=self._headers(origin=True), **kwargs
                    )
                    self.assertEqual(guest.status_code, 401, guest.text)
                    normal = call(
                        path, headers=self._headers("user", origin=True), **kwargs
                    )
                    self.assertEqual(normal.status_code, 403, normal.text)

            # Unknown sources/schedules never leak or create rows.
            for path in (
                "/api/admin/monitoring/sources/unknown",
                "/api/admin/monitoring/sources/unknown/runs",
                "/api/admin/scheduler/schedules/unknown",
            ):
                response = self.client.get(path, headers=self._headers("admin"))
                self.assertEqual(response.status_code, 404, response.text)
            for method, path, kwargs in (
                ("patch", "/api/admin/scheduler/schedules/unknown",
                 {"json": {"interval_seconds": 60}}),
                ("post", "/api/admin/scheduler/schedules/unknown/enable", {}),
                ("post", "/api/admin/scheduler/schedules/unknown/disable", {}),
            ):
                response = getattr(self.client, method)(
                    path, headers=self._headers("admin", origin=True), **kwargs
                )
                self.assertEqual(response.status_code, 404, response.text)

        # /api/runs keeps its existing contract for authenticated users.
        run_id = self._insert_run(
            "rgb", "success", finished_at=datetime.now(timezone.utc),
            duration_ms=1234, pages_fetched=3, items_found=4,
            stop_reason="completed", trigger="scheduler",
            stats={"pages_fetched": 3}, parameters={"limit": 10},
        )
        self.assertEqual(self.client.get("/api/runs").status_code, 401)
        for who in ("user", "admin"):
            response = self.client.get("/api/runs", headers=self._headers(who))
            self.assertEqual(response.status_code, 200, response.text)
            payload = response.json()
            self.assertEqual(len(payload), 1)
            row = payload[0]
            self.assertEqual(row["id"], run_id)
            self.assertEqual(row["source"], "rgb")
            self.assertEqual(row["status"], "success")
            self.assertEqual(row["trigger"], "scheduler")
            self.assertEqual(row["duration_ms"], 1234)
            self.assertEqual(
                set(row) >= {
                    "id", "source", "status", "items_found", "items_new",
                    "items_updated", "error_message", "created_at",
                    "items_failed", "items_duplicate", "items_skipped",
                    "pages_fetched", "run_stats_json", "duration_ms",
                    "finished_at", "trigger", "started_at", "heartbeat_at",
                    "stop_reason", "parameters_json", "worker_id",
                },
                True,
            )

        # Public /api/health stays minimal and exposes no internals.
        conn = self._open()
        try:
            lease.acquire_run(conn, "rgb", owner_id="hidden-owner", ttl_seconds=60)
            scheduler.update_schedule(conn, "rgb", schedule_enabled=True)
        finally:
            conn.close()
        health = self.client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        payload = health.json()
        self.assertEqual(
            set(payload), {"status", "project", "database", "sources"}
        )
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["database"], "connected")
        self.assertEqual(payload["sources"], ["ponisha", "karlancer", "parscoders"])
        lowered = health.text.lower()
        for forbidden in ("lease", "owner", "schedule", "worker", "next_run_at"):
            self.assertNotIn(forbidden, lowered)

    def test_admin_monitoring_summary_detail_and_history_endpoints(self):
        t0 = datetime.now(timezone.utc)
        conn = self._open()
        try:
            ids = []
            statuses = ["failed", "success", "warning", "success", "success"]
            triggers = ["manual", "scheduler", "scheduler", "manual", "api"]
            for index, (status, trigger) in enumerate(zip(statuses, triggers)):
                ids.append(self._insert_run(
                    "rgb", status, finished_at=t0 - timedelta(hours=5 - index),
                    duration_ms=100 * (index + 1), pages_fetched=index + 1,
                    items_found=index,
                    stop_reason="completed" if status == "success" else "source_error",
                    error="" if status == "success" else "err",
                    trigger=trigger,
                    stats={"pages_fetched": index + 1, "fetch_errors": index % 2},
                    parameters={"limit": 10},
                ))
            self._insert_run(
                "ponisha", "success", finished_at=t0, duration_ms=10,
                pages_fetched=1, items_found=1, stop_reason="completed",
            )
        finally:
            conn.close()

        with _env_vars(
            PROJECTX_SCHEDULER_ENABLED="0",
            PROJECTX_MONITOR_WINDOW_HOURS="24",
            PROJECTX_MONITOR_STALE_HOURS="24",
            PROJECTX_MONITOR_SLOW_MS="60000",
        ):
            summary = self.client.get(
                "/api/admin/monitoring/summary",
                headers=self._headers("admin"),
            )
            self.assertEqual(summary.status_code, 200, summary.text)
            data = summary.json()
            self.assertEqual(data["total"], 8)
            self.assertEqual(len(data["sources"]), 8)
            self.assertEqual(sum(data["counts"].values()), 8)
            self.assertFalse(data["scheduler_enabled"])
            self.assertEqual(
                set(data["counts"]),
                {"healthy", "warning", "blocked", "slow", "stale", "disabled"},
            )

            detail = self.client.get(
                "/api/admin/monitoring/sources/rgb",
                headers=self._headers("admin"),
            )
            self.assertEqual(detail.status_code, 200, detail.text)
            health = detail.json()
            self.assertEqual(health["source"], "rgb")
            self.assertEqual(health["last_run_id"], ids[-1])
            self.assertIn("recent_stats", health)
            self.assertIn("lease", health)
            self.assertIn("active_run", health)
            self.assertEqual(health["recent_stats"]["runs"], 5)
            self.assertIn("next_run_at", health)
            self.assertIn("last_data_received_at", health)

            page1 = self.client.get(
                "/api/admin/monitoring/sources/rgb/runs",
                params={"page": 1, "per_page": 2},
                headers=self._headers("admin"),
            )
            self.assertEqual(page1.status_code, 200, page1.text)
            body = page1.json()
            self.assertEqual(body["total"], 5)
            self.assertEqual(body["pages"], 3)
            self.assertEqual(body["page"], 1)
            self.assertEqual(body["per_page"], 2)
            self.assertTrue(body["has_more"])
            self.assertEqual([run["id"] for run in body["runs"]], [ids[4], ids[3]])
            self.assertEqual(
                body["runs"][0]["stats"]["pages_fetched"], 5
            )
            self.assertEqual(body["runs"][0]["parameters"], {"limit": 10})

            page3 = self.client.get(
                "/api/admin/monitoring/sources/rgb/runs",
                params={"page": 3, "per_page": 2},
                headers=self._headers("admin"),
            )
            self.assertEqual(page3.status_code, 200)
            self.assertEqual([run["id"] for run in page3.json()["runs"]], [ids[0]])
            self.assertFalse(page3.json()["has_more"])

            windowed = self.client.get(
                "/api/admin/monitoring/sources/rgb/runs",
                params={"limit": 2, "offset": 2},
                headers=self._headers("admin"),
            )
            self.assertEqual(windowed.status_code, 200)
            self.assertEqual(windowed.json()["per_page"], 2)
            self.assertEqual(windowed.json()["offset"], 2)
            self.assertEqual(windowed.json()["page"], 2)
            self.assertEqual(
                [run["id"] for run in windowed.json()["runs"]],
                [ids[2], ids[1]],
            )

            filtered = self.client.get(
                "/api/admin/monitoring/sources/rgb/runs",
                params={"status": "warning", "trigger": "scheduler"},
                headers=self._headers("admin"),
            )
            self.assertEqual(filtered.status_code, 200)
            self.assertEqual(filtered.json()["total"], 1)
            self.assertEqual(filtered.json()["runs"][0]["id"], ids[2])

            capped = self.client.get(
                "/api/admin/monitoring/sources/rgb/runs",
                params={"per_page": 500},
                headers=self._headers("admin"),
            )
            self.assertEqual(capped.status_code, 200)
            self.assertEqual(capped.json()["per_page"], 100)

            invalid = self.client.get(
                "/api/admin/monitoring/sources/rgb/runs",
                params={"per_page": 0},
                headers=self._headers("admin"),
            )
            self.assertEqual(invalid.status_code, 400, invalid.text)
            missing = self.client.get(
                "/api/admin/monitoring/sources/unknown/runs",
                headers=self._headers("admin"),
            )
            self.assertEqual(missing.status_code, 404)

    def test_admin_schedule_read_update_enable_disable_validation(self):
        with _env_vars(PROJECTX_SCHEDULER_ENABLED=None):
            status_response = self.client.get(
                "/api/admin/scheduler", headers=self._headers("admin")
            )
            self.assertEqual(status_response.status_code, 200, status_response.text)
            status = status_response.json()
            self.assertFalse(status["enabled"])
            self.assertFalse(status["global_enabled"])
            self.assertEqual(status["env_var"], "PROJECTX_SCHEDULER_ENABLED")
            self.assertEqual(status["poll_interval_seconds"], 5.0)
            self.assertEqual(status["run_timeout_seconds"], 900.0)
            self.assertIsNone(status["next_run_at"])
            self.assertEqual(len(status["sources"]), 8)

            schedules_response = self.client.get(
                "/api/admin/scheduler/schedules",
                headers=self._headers("admin"),
            )
            self.assertEqual(schedules_response.status_code, 200)
            payload = schedules_response.json()
            self.assertEqual(
                set(payload), {"enabled", "server_time", "next_run_at", "sources"}
            )
            self.assertFalse(payload["enabled"])
            self.assertEqual(len(payload["sources"]), 8)

        row_response = self.client.get(
            "/api/admin/scheduler/schedules/rgb",
            headers=self._headers("admin"),
        )
        self.assertEqual(row_response.status_code, 200, row_response.text)
        row = row_response.json()
        self.assertEqual(row["source"], "rgb")
        self.assertFalse(row["schedule_enabled"])
        self.assertEqual(row["interval_seconds"], 3600)
        self.assertEqual(row["limit"], 250)
        self.assertEqual(row["max_days"], 21)
        self.assertIsNone(row["max_pages"])
        self.assertIsNone(row["detail_limit"])
        self.assertIsNone(row["next_run_at"])

        empty_patch = self.client.patch(
            "/api/admin/scheduler/schedules/rgb",
            json={},
            headers=self._headers("admin", origin=True),
        )
        self.assertEqual(empty_patch.status_code, 200, empty_patch.text)
        self.assertEqual(empty_patch.json()["interval_seconds"], 3600)

        updated = self.client.patch(
            "/api/admin/scheduler/schedules/rgb",
            json={
                "schedule_enabled": True, "interval_seconds": 900,
                "limit": 50, "max_days": 7, "max_pages": 99,
                "detail_limit": 500, "jitter_seconds": 10,
                "backoff_base_seconds": 30, "backoff_max_seconds": 120,
            },
            headers=self._headers("admin", origin=True),
        )
        self.assertEqual(updated.status_code, 200, updated.text)
        row = updated.json()
        self.assertTrue(row["schedule_enabled"])
        self.assertTrue(row["enabled"])
        self.assertTrue(row["runnable"])
        self.assertTrue(row["due"])
        self.assertEqual(row["interval_seconds"], 900)
        self.assertEqual(row["limit"], 50)
        self.assertEqual(row["max_days"], 7)
        self.assertEqual(row["max_pages"], 7)
        self.assertEqual(row["detail_limit"], 80)
        self.assertEqual(row["jitter_seconds"], 10)
        self.assertEqual(row["backoff_base_seconds"], 30)
        self.assertEqual(row["backoff_max_seconds"], 120)
        self.assertIsNotNone(row["next_run_at"])
        self.assertEqual(
            row["effective_parameters"],
            {"limit": 50, "max_days": 7, "max_pages": 7, "detail_limit": 80},
        )

        persisted = self.client.get(
            "/api/admin/scheduler/schedules/rgb",
            headers=self._headers("admin"),
        )
        self.assertEqual(persisted.status_code, 200)
        self.assertEqual(persisted.json()["max_pages"], 7)
        self.assertEqual(persisted.json()["detail_limit"], 80)

        invalid_bodies = (
            {"interval_seconds": 0},
            {"limit": 1001},
            {"limit": 0},
            {"max_days": 366},
            {"max_days": 0},
            {"max_pages": 0},
            {"detail_limit": -1},
            {"jitter_seconds": -1},
            {"backoff_base_seconds": -1},
            {"next_run_at": "not-a-date"},
        )
        for body in invalid_bodies:
            with self.subTest(body=body):
                response = self.client.patch(
                    "/api/admin/scheduler/schedules/rgb",
                    json=body,
                    headers=self._headers("admin", origin=True),
                )
                self.assertEqual(response.status_code, 400, response.text)
                check = self.client.get(
                    "/api/admin/scheduler/schedules/rgb",
                    headers=self._headers("admin"),
                ).json()
                self.assertEqual(check["interval_seconds"], 900)
                self.assertEqual(check["limit"], 50)
                self.assertEqual(check["max_days"], 7)
                self.assertEqual(check["max_pages"], 7)
                self.assertEqual(check["detail_limit"], 80)
                self.assertTrue(check["schedule_enabled"])

        parscoders = self.client.patch(
            "/api/admin/scheduler/schedules/parscoders",
            json={"max_pages": 99, "detail_limit": 10},
            headers=self._headers("admin", origin=True),
        )
        self.assertEqual(parscoders.status_code, 200, parscoders.text)
        self.assertEqual(parscoders.json()["max_pages"], 1)
        self.assertIsNone(parscoders.json()["detail_limit"])

        disabled = self.client.post(
            "/api/admin/scheduler/schedules/rgb/disable",
            headers=self._headers("admin", origin=True),
        )
        self.assertEqual(disabled.status_code, 200, disabled.text)
        self.assertFalse(disabled.json()["schedule_enabled"])
        self.assertIsNone(disabled.json()["next_run_at"])
        self.assertFalse(disabled.json()["runnable"])

        enabled = self.client.post(
            "/api/admin/scheduler/schedules/rgb/enable",
            headers=self._headers("admin", origin=True),
        )
        self.assertEqual(enabled.status_code, 200, enabled.text)
        self.assertTrue(enabled.json()["schedule_enabled"])
        self.assertIsNotNone(enabled.json()["next_run_at"])
        self.assertTrue(enabled.json()["due"])

    def test_agent_run_parameter_validation_caps_and_disabled_sources(self):
        base = self._headers("admin", origin=True)
        invalid_params = (
            {"source": "rgb", "limit": 0},
            {"source": "rgb", "limit": 1001},
            {"source": "rgb", "max_days": 0},
            {"source": "rgb", "max_days": 366},
            {"source": "rgb", "max_pages": 0},
            {"source": "rgb", "detail_limit": -1},
        )
        for params in invalid_params:
            with self.subTest(params=params):
                response = self.client.post(
                    "/api/agent/run", params=params, headers=base
                )
                self.assertEqual(response.status_code, 400, response.text)
        unknown = self.client.post(
            "/api/agent/run", params={"source": "unknown"}, headers=base
        )
        self.assertEqual(unknown.status_code, 400, unknown.text)

        conn = self._open()
        try:
            pipeline.set_enabled(conn, "rgb", False)
        finally:
            conn.close()
        disabled = self.client.post(
            "/api/agent/run", params={"source": "rgb"}, headers=base
        )
        self.assertEqual(disabled.status_code, 400, disabled.text)
        conn = self._open()
        try:
            pipeline.set_enabled(conn, "rgb", True)
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM agent_runs").fetchone()[0], 0
            )
        finally:
            conn.close()

        calls = []

        async def fake_fetch(key, **kwargs):
            calls.append({"key": key, **kwargs})
            return [], "", {"pages_fetched": 1}

        with mock.patch.object(pipeline, "fetch_source", new=fake_fetch):
            response = self.client.post(
                "/api/agent/run",
                params={
                    "source": "rgb", "limit": 10, "max_days": 5,
                    "max_pages": 99, "detail_limit": 500, "demo": False,
                },
                headers=base,
            )
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["items_found"], 0)
        self.assertEqual(payload["items_new"], 0)
        self.assertEqual(len(payload["results"]), 1)
        result = payload["results"][0]
        self.assertEqual(result["source"], "rgb")
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["stats"]["pages_fetched"], 1)
        self.assertIsInstance(result["run_id"], int)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["key"], "rgb")
        self.assertEqual(calls[0]["limit"], 10)
        self.assertEqual(calls[0]["max_days"], 5)
        self.assertEqual(calls[0]["max_pages"], 7)
        self.assertEqual(calls[0]["detail_limit"], 80)
        self.assertFalse(calls[0]["demo"])

        conn = self._open()
        try:
            row = conn.execute(
                "SELECT * FROM agent_runs WHERE id=?", (result["run_id"],)
            ).fetchone()
            self.assertEqual(row["source"], "rgb")
            self.assertEqual(row["trigger"], "api")
            self.assertEqual(row["status"], "success")
            self.assertEqual(row["stop_reason"], "completed")
            self.assertTrue(row["started_at"])
            self.assertTrue(row["finished_at"])
            self.assertTrue(row["heartbeat_at"])
            self.assertTrue(row["worker_id"])
            params = json.loads(row["parameters_json"])
            self.assertEqual(params["max_pages"], 7)
            self.assertEqual(params["detail_limit"], 80)
            self.assertIsNone(lease.get_lease(conn, "rgb"))
        finally:
            conn.close()
        self.assertEqual(pipeline.active_source_runs(), set())


class _CLITest(_TempDBTestCase):
    def _cli(self, *argv, env=None):
        managed = {
            "PROJECTX_SCHEDULER_ENABLED": None,
            "PROJECTX_SCHEDULER_RUN_TIMEOUT_SECONDS": None,
            "PROJECTX_SCHEDULER_POLL_SECONDS": None,
        }
        if env:
            managed.update(env)
        out = io.StringIO()
        err = io.StringIO()
        with _env_vars(**managed), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_cli_scheduler_status_and_schedule_management(self):
        code, out, err = self._cli("scheduler-status", "--json")
        self.assertEqual(code, 0, err)
        status = json.loads(out)
        self.assertFalse(status["enabled"])
        self.assertEqual(status["env_var"], "PROJECTX_SCHEDULER_ENABLED")
        self.assertEqual(status["poll_interval_seconds"], 5.0)
        self.assertEqual(status["run_timeout_seconds"], 900.0)
        self.assertEqual(len(status["sources"]), 8)
        self.assertTrue(all(not item["schedule_enabled"] for item in status["sources"]))
        self.assertTrue(all(not item["runnable"] for item in status["sources"]))
        self.assertIsNone(status["next_run_at"])

        code, out, err = self._cli("scheduler-status")
        self.assertEqual(code, 0, err)
        self.assertIn("Scheduler: disabled", out)
        self.assertIn("rgb", out)

        code, out, err = self._cli("schedules", "--json")
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertFalse(payload["enabled"])
        self.assertEqual(len(payload["sources"]), 8)

        code, out, err = self._cli("schedule-show", "rgb", "--json")
        self.assertEqual(code, 0, err)
        row = json.loads(out)
        self.assertEqual(row["source"], "rgb")
        self.assertEqual(row["interval_seconds"], 3600)
        self.assertEqual(row["limit"], 250)
        self.assertEqual(row["max_days"], 21)
        self.assertFalse(row["schedule_enabled"])
        self.assertIsNone(row["next_run_at"])

        code, out, err = self._cli("schedule-show", "unknown", "--json")
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("not found", err.lower())

        code, out, err = self._cli(
            "schedule-set", "rgb", "--interval", "900", "--limit", "50",
            "--max-days", "7", "--max-pages", "99", "--detail-limit", "500",
            "--jitter", "10", "--backoff-base", "20", "--backoff-max", "100",
            "--json",
        )
        self.assertEqual(code, 0, err)
        row = json.loads(out)
        self.assertEqual(row["interval_seconds"], 900)
        self.assertEqual(row["limit"], 50)
        self.assertEqual(row["max_days"], 7)
        self.assertEqual(row["max_pages"], 7)
        self.assertEqual(row["detail_limit"], 80)
        self.assertEqual(row["jitter_seconds"], 10)
        self.assertEqual(row["backoff_base_seconds"], 20)
        self.assertEqual(row["backoff_max_seconds"], 100)
        self.assertFalse(row["schedule_enabled"])

        code, out, err = self._cli(
            "schedule-set", "rgb", "--interval", "0", "--json"
        )
        self.assertEqual(code, 2)
        self.assertIn("invalid schedule", err.lower())
        code, out, err = self._cli("schedule-show", "rgb", "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["interval_seconds"], 900)

        code, out, err = self._cli(
            "schedule-set", "teamlancer", "--interval", "60"
        )
        self.assertEqual(code, 2)
        self.assertIn("unknown", err.lower())

        code, out, err = self._cli("schedule-enable", "rgb", "--json")
        self.assertEqual(code, 0, err)
        row = json.loads(out)
        self.assertTrue(row["schedule_enabled"])
        self.assertTrue(row["due"])
        self.assertTrue(row["runnable"])
        self.assertIsNotNone(lease.parse_ts(row["next_run_at"]))

        code, out, err = self._cli("schedule-disable", "rgb", "--json")
        self.assertEqual(code, 0, err)
        row = json.loads(out)
        self.assertFalse(row["schedule_enabled"])
        self.assertIsNone(row["next_run_at"])
        self.assertFalse(row["due"])

        for command in ("schedule-enable", "schedule-disable"):
            code, out, err = self._cli(command, "does-not-exist")
            self.assertEqual(code, 2, command)
            self.assertIn("unknown", err.lower())

        code, out, err = self._cli("scheduler-once", "--json")
        self.assertEqual(code, 1)
        self.assertIn("disabled", err.lower())
        code, out, err = self._cli("scheduler-run", "--max-cycles", "1")
        self.assertEqual(code, 1)
        self.assertIn("disabled", err.lower())
        conn = self._open()
        try:
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM agent_runs").fetchone()[0], 0
            )
        finally:
            conn.close()

    def test_cli_scheduler_once_and_run_execute_due_sources(self):
        code, out, err = self._cli(
            "schedule-enable", "rgb", "--interval", "300", "--limit", "12",
            "--max-days", "4", "--max-pages", "99", "--detail-limit", "500",
            "--json",
        )
        self.assertEqual(code, 0, err)
        self.assertTrue(json.loads(out)["schedule_enabled"])
        self.assertEqual(json.loads(out)["max_pages"], 7)
        self.assertEqual(json.loads(out)["detail_limit"], 80)

        calls = []

        async def fake_fetch(key, **kwargs):
            calls.append({"key": key, **kwargs})
            return [], "", {"pages_fetched": 1}

        env = {"PROJECTX_SCHEDULER_ENABLED": "1"}
        with mock.patch.object(pipeline, "fetch_source", new=fake_fetch):
            code, out, err = self._cli("scheduler-once", "--json", env=env)
            self.assertEqual(code, 0, err)
            cycle = json.loads(out)
            self.assertTrue(cycle["enabled"])
            self.assertEqual(cycle["count"], 1)
            self.assertEqual(len(cycle["ran"]), 1)
            entry = cycle["ran"][0]
            self.assertEqual(entry["source"], "rgb")
            self.assertEqual(entry["status"], "success")
            self.assertIsInstance(entry["run_id"], int)
            self.assertIsNotNone(lease.parse_ts(entry["next_run_at"]))
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0]["key"], "rgb")
            self.assertEqual(calls[0]["limit"], 12)
            self.assertEqual(calls[0]["max_days"], 4)
            self.assertEqual(calls[0]["max_pages"], 7)
            self.assertEqual(calls[0]["detail_limit"], 80)

            conn = self._open()
            try:
                rows = conn.execute("SELECT * FROM agent_runs").fetchall()
                self.assertEqual(len(rows), 1)
                row = rows[0]
                self.assertEqual(row["source"], "rgb")
                self.assertEqual(row["trigger"], "scheduler")
                self.assertEqual(row["status"], "success")
                self.assertEqual(row["stop_reason"], "completed")
                self.assertEqual(row["pages_fetched"], 1)
                self.assertIsNone(lease.get_lease(conn, "rgb"))
                stored = scheduler.get_schedule(conn, "rgb")
                self.assertEqual(stored["next_run_at"], entry["next_run_at"])
                self.assertEqual(stored["consecutive_failures"], 0)
            finally:
                conn.close()

            # Immediate second cycle: next_run_at is in the future, so no catch-up.
            code, out, err = self._cli("scheduler-once", "--json", env=env)
            self.assertEqual(code, 0, err)
            cycle = json.loads(out)
            self.assertEqual(cycle["count"], 0)
            self.assertEqual(cycle["ran"], [])
            self.assertEqual(len(calls), 1)

            # Force the schedule due and exercise the continuous CLI wrapper.
            code, out, err = self._cli(
                "schedule-set", "rgb",
                "--next-run-at", "2000-01-01T00:00:00+00:00", "--json",
            )
            self.assertEqual(code, 0, err)
            code, out, err = self._cli(
                "scheduler-run", "--max-cycles", "1",
                "--poll-interval", "0.05", "--json", env=env,
            )
            self.assertEqual(code, 0, err)
            summary = json.loads(out)
            self.assertEqual(summary["cycles"], 1)
            self.assertTrue(summary["stopped"])
            self.assertEqual(len(summary["ran"]), 1)
            self.assertEqual(summary["ran"][0]["source"], "rgb")
            self.assertEqual(summary["ran"][0]["status"], "success")
            self.assertEqual(len(calls), 2)
        self.assertEqual(pipeline.active_source_runs(), set())
        conn = self._open()
        try:
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM agent_runs").fetchone()[0], 2
            )
            self.assertIsNone(lease.get_lease(conn, "rgb"))
        finally:
            conn.close()

    def test_cli_preserves_legacy_commands_and_parameter_handling(self):
        code, out, err = self._cli("list", "--json")
        self.assertEqual(code, 0, err)
        rows = json.loads(out)
        rgb = next(item for item in rows if item["source"] == "rgb")
        self.assertTrue(rgb["implemented"])
        self.assertTrue(rgb["enabled"])

        code, out, err = self._cli("list", "--implemented")
        self.assertEqual(code, 0, err)
        self.assertIn("rgb", out)

        code, out, err = self._cli("disable", "parscoders")
        self.assertEqual(code, 0, err)
        conn = self._open()
        try:
            self.assertEqual(
                conn.execute(
                    "SELECT enabled FROM connector_sources WHERE source='parscoders'"
                ).fetchone()[0], 0
            )
        finally:
            conn.close()
        code, out, err = self._cli("run", "--source", "parscoders")
        self.assertEqual(code, 1)
        self.assertIn("disabled", err.lower())
        code, out, err = self._cli("enable", "parscoders")
        self.assertEqual(code, 0, err)
        code, out, err = self._cli("disable", "unknown")
        self.assertEqual(code, 2)
        self.assertIn("unknown", err.lower())

        code, out, err = self._cli("stats", "--json")
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertTrue(
            {"runs", "raw", "opportunities", "duplicate_links"} <= set(payload)
        )

        code, out, err = self._cli("reprocess", "--source", "rgb", "--limit", "5")
        self.assertEqual(code, 0, err)
        stats = json.loads(out)
        self.assertTrue(
            {"raw_saved", "normalized", "new", "updated", "failed"} <= set(stats)
        )

        calls = []

        async def fake_fetch(key, **kwargs):
            calls.append({"key": key, **kwargs})
            return [], "", {"pages_fetched": 1}

        with mock.patch.object(pipeline, "fetch_source", new=fake_fetch):
            code, out, err = self._cli(
                "run", "--source", "rgb", "--limit", "10", "--max-days", "5",
                "--max-pages", "99", "--detail-limit", "500", "--json",
            )
            self.assertEqual(code, 0, err)
            results = json.loads(out)
            self.assertEqual(len(results), 1)
            self.assertEqual(results[0]["source"], "rgb")
            self.assertEqual(results[0]["status"], "success")
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0]["key"], "rgb")
            self.assertEqual(calls[0]["limit"], 10)
            self.assertEqual(calls[0]["max_days"], 5)
            self.assertEqual(calls[0]["max_pages"], 7)
            self.assertEqual(calls[0]["detail_limit"], 80)
            conn = self._open()
            try:
                row = conn.execute(
                    "SELECT * FROM agent_runs WHERE id=?", (results[0]["run_id"],)
                ).fetchone()
                self.assertEqual(row["trigger"], "cli")
                self.assertEqual(row["status"], "success")
                params = json.loads(row["parameters_json"])
                self.assertEqual(params["max_pages"], 7)
                self.assertEqual(params["detail_limit"], 80)
                self.assertIsNone(lease.get_lease(conn, "rgb"))
            finally:
                conn.close()

            prior_calls = len(calls)
            for argv in (
                ("run", "--source", "rgb", "--limit", "0"),
                ("run", "--source", "rgb", "--detail-limit", "-1"),
                ("run", "--source", "unknown"),
            ):
                with self.subTest(argv=argv):
                    code, out, err = self._cli(*argv)
                    self.assertEqual(code, 2, err)
            self.assertEqual(len(calls), prior_calls)

            # Legacy --all selects only implemented, enabled sources.
            conn = self._open()
            try:
                for source in pipeline.CONNECTOR_KEYS:
                    if source != "rgb":
                        pipeline.set_enabled(conn, source, False)
            finally:
                conn.close()
            code, out, err = self._cli(
                "run", "--all", "--limit", "5", "--max-days", "2", "--json"
            )
            self.assertEqual(code, 0, err)
            results = json.loads(out)
            self.assertEqual([item["source"] for item in results], ["rgb"])
            self.assertEqual(len(calls), prior_calls + 1)
            self.assertEqual(calls[-1]["key"], "rgb")
        self.assertEqual(pipeline.active_source_runs(), set())


if __name__ == "__main__":
    unittest.main()
