"""Standalone command line interface for ProjectX connectors.

Run from the repository root:

    python backend/connectors/cli.py list
    python backend/connectors/cli.py enable rgb
    python backend/connectors/cli.py disable karkon
    python backend/connectors/cli.py run rgb --limit 20 --max-days 21
    python backend/connectors/cli.py run --source all --limit 20
    python backend/connectors/cli.py stats
    python backend/connectors/cli.py reprocess --source rgb --limit 50
    python backend/connectors/cli.py scheduler-status --json
    python backend/connectors/cli.py scheduler-once
    python backend/connectors/cli.py scheduler-run
    python backend/connectors/cli.py schedules
    python backend/connectors/cli.py schedule-set rgb --interval 900 --limit 100 --max-pages 3
    python backend/connectors/cli.py schedule-enable rgb
    python backend/connectors/cli.py schedule-disable rgb

or from ``backend/`` as ``python -m connectors.cli ...``.

The database location is selected by ``PROJECTX_DB_PATH`` (default:
``backend/projectx.db``). Use a temporary path for experiments so the real
database is only migrated by the application itself. Every command is safe to
re-run; disabling a source never deletes collected data.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import database  # noqa: E402
from connectors import pipeline, scheduler  # noqa: E402


def _open():
    database.init_db()
    return database.get_connection()


def _print_sources(rows: list[dict]) -> None:
    headers = ["source", "name", "implemented", "enabled", "status", "last_run", "opps", "last_status"]
    widths = [14, 18, 11, 7, 12, 20, 6, 11]
    print("  ".join(h.ljust(w) for h, w in zip(headers, widths)))
    for row in rows:
        values = [
            row.get("source", ""),
            row.get("display_name", ""),
            "yes" if row.get("implemented") else "no",
            "yes" if row.get("enabled") else "no",
            row.get("status", ""),
            str(row.get("last_run_at") or "-")[:19],
            str(row.get("opportunities", 0)),
            row.get("last_status") or "-",
        ]
        print("  ".join(str(v).ljust(w) for v, w in zip(values, widths)))
        notes = row.get("notes") or ""
        if notes:
            print(f"    - {notes}")


def cmd_list(args) -> int:
    conn = _open()
    try:
        rows = pipeline.list_sources(conn)
    finally:
        conn.close()
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2, default=str))
    elif args.implemented:
        _print_sources([r for r in rows if r.get("implemented")])
    else:
        _print_sources(rows)
    return 0


def cmd_toggle(args, enabled: bool) -> int:
    conn = _open()
    try:
        ok = pipeline.set_enabled(conn, args.source, enabled)
    finally:
        conn.close()
    if not ok:
        print(f"Unknown or unimplemented source: {args.source}", file=sys.stderr)
        return 2
    print(f"{args.source}: {'enabled' if enabled else 'disabled'}")
    return 0


def cmd_run(args) -> int:
    if args.source and args.source != "all":
        targets = [args.source]
    elif args.source == "all" or args.all or not args.sources:
        targets = ["all"]
    else:
        targets = list(args.sources)
    results: list[dict] = []
    run_all = targets == ["all"]
    for target in (targets if not run_all else ["all"]):
        if target != "all" and target not in pipeline.CONNECTOR_KEYS:
            print(f"Unknown or unimplemented source: {target} "
                  f"(available: {', '.join(sorted(pipeline.CONNECTOR_KEYS))})", file=sys.stderr)
            return 2
        try:
            run_kwargs = {
                "demo": args.demo, "limit": args.limit,
                "max_days": args.max_days, "max_pages": args.max_pages,
                "trigger": "cli",
            }
            if args.detail_limit is not None:
                run_kwargs["detail_limit"] = args.detail_limit
            run = asyncio.run(pipeline.run_collectors(target, **run_kwargs))
        except PermissionError:
            print(f"Source is disabled: {target} (enable it with 'cli.py enable {target}')",
                  file=sys.stderr)
            return 1
        except ValueError as exc:
            print(f"Invalid run parameters for {target}: {exc}", file=sys.stderr)
            return 2
        results.extend(run["results"])
    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2, default=str))
    else:
        for result in results:
            stats = result.get("stats") or {}
            print(
                f"[{result.get('source')}] status={result.get('status')} "
                f"found={result.get('items_found', 0)} new={result.get('items_new', 0)} "
                f"updated={result.get('items_updated', 0)} failed={result.get('items_failed', 0)} "
                f"dup={result.get('items_duplicate', 0)} skipped={result.get('items_skipped', 0)} "
                f"pages={stats.get('pages_fetched', 0)} run_id={result.get('run_id')}"
            )
            if result.get("error"):
                print(f"    note: {result['error']}")
    return 0 if all(r.get("status") in ("success", "warning") for r in results) else 1


def cmd_stats(args) -> int:
    conn = _open()
    try:
        runs = conn.execute(
            "SELECT id, source, status, items_found, items_new, items_updated, "
            "items_failed, items_duplicate, items_skipped, pages_fetched, duration_ms, "
            "trigger, created_at, finished_at, error_message FROM agent_runs "
            "ORDER BY id DESC LIMIT ?",
            (args.limit,),
        ).fetchall()
        raw = conn.execute(
            "SELECT source, parse_status, COUNT(*) AS n FROM raw_opportunities "
            "GROUP BY source, parse_status ORDER BY source, parse_status"
        ).fetchall()
        totals = conn.execute(
            "SELECT source, COUNT(*) AS n, SUM(validation_status='valid') AS valid, "
            "SUM(price_type='unknown') AS price_unknown, "
            "SUM(CASE WHEN dedup_fingerprint<>'' THEN 1 ELSE 0 END) AS fingerprints "
            "FROM opportunities GROUP BY source ORDER BY source"
        ).fetchall()
        dup_links = conn.execute(
            "SELECT duplicate_source, COUNT(*) AS n FROM opportunity_duplicate_links "
            "GROUP BY duplicate_source ORDER BY duplicate_source"
        ).fetchall()
    finally:
        conn.close()
    payload = {
        "runs": [dict(r) for r in runs],
        "raw": [dict(r) for r in raw],
        "opportunities": [dict(r) for r in totals],
        "duplicate_links": [dict(r) for r in dup_links],
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
        return 0
    print("== Recent runs ==")
    for run in payload["runs"]:
        print(
            f"#{run['id']} {run['source']} {run['status']} found={run['items_found']} "
            f"new={run['items_new']} updated={run['items_updated']} failed={run['items_failed']} "
            f"dup={run['items_duplicate']} pages={run['pages_fetched']} "
            f"ms={run['duration_ms']} at={run['created_at']}"
        )
        if run.get("error_message"):
            print(f"    note: {run['error_message']}")
    print("== Opportunities by source ==")
    for row in payload["opportunities"]:
        print(
            f"{row['source']}: total={row['n']} valid={row['valid']} "
            f"price_unknown={row['price_unknown']} fingerprints={row['fingerprints']}"
        )
    print("== Raw storage ==")
    for row in payload["raw"]:
        print(f"{row['source']} [{row['parse_status']}]: {row['n']}")
    if payload["duplicate_links"]:
        print("== Duplicate links (kept, never deleted) ==")
        for row in payload["duplicate_links"]:
            print(f"{row['duplicate_source']}: {row['n']} linked rows")
    return 0


def cmd_reprocess(args) -> int:
    conn = _open()
    try:
        stats = pipeline.reprocess_raw(conn, source=args.source, limit=args.limit)
    finally:
        conn.close()
    print(json.dumps(stats, ensure_ascii=False, indent=2, default=str))
    return 0


def _print_schedule(row: dict) -> None:
    print(
        f"{row.get('source')}: schedule={'on' if row.get('schedule_enabled') else 'off'} "
        f"source_enabled={'yes' if row.get('source_enabled') else 'no'} "
        f"runnable={'yes' if row.get('runnable') else 'no'} "
        f"due={'yes' if row.get('due') else 'no'} "
        f"interval={row.get('interval_seconds')}s "
        f"next_run_at={row.get('next_run_at') or '-'} "
        f"limit={row.get('limit')} max_days={row.get('max_days')} "
        f"max_pages={row.get('max_pages')} detail_limit={row.get('detail_limit')} "
        f"jitter={row.get('jitter_seconds')}s "
        f"backoff={row.get('backoff_base_seconds')}..{row.get('backoff_max_seconds')}s "
        f"failures={row.get('consecutive_failures')}"
    )


def _schedule_updates(args) -> dict:
    updates = {}
    mapping = (
        ("interval", "interval_seconds"),
        ("limit", "limit"),
        ("max_days", "max_days"),
        ("max_pages", "max_pages"),
        ("detail_limit", "detail_limit"),
        ("jitter", "jitter_seconds"),
        ("backoff_base", "backoff_base_seconds"),
        ("backoff_max", "backoff_max_seconds"),
        ("next_run_at", "next_run_at"),
    )
    for attr, field in mapping:
        value = getattr(args, attr, None)
        if value is not None:
            updates[field] = value
    return updates


def cmd_scheduler_status(args) -> int:
    conn = _open()
    try:
        payload = scheduler.scheduler_status(conn)
    finally:
        conn.close()
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
        return 0
    print(
        f"Scheduler: {'enabled' if payload['enabled'] else 'disabled'} "
        f"({payload['env_var']}) | server_time={payload['server_time']} "
        f"| next_run_at={payload.get('next_run_at') or '-'} "
        f"| poll={payload['poll_interval_seconds']}s "
        f"| timeout={payload['run_timeout_seconds']}s"
    )
    for row in payload.get("sources", []):
        _print_schedule(row)
    return 0


def cmd_schedules(args) -> int:
    conn = _open()
    try:
        rows = scheduler.list_schedules(conn)
        enabled = scheduler.scheduler_enabled()
    finally:
        conn.close()
    if args.json:
        print(json.dumps(
            {"enabled": enabled, "sources": rows},
            ensure_ascii=False, indent=2, default=str,
        ))
        return 0
    print(f"Scheduler global enabled: {'yes' if enabled else 'no'}")
    for row in rows:
        _print_schedule(row)
    return 0


def cmd_schedule_show(args) -> int:
    conn = _open()
    try:
        rows = scheduler.list_schedules(conn)
    finally:
        conn.close()
    row = next((item for item in rows if item["source"] == args.source), None)
    if row is None:
        print(f"Schedule not found or not implemented: {args.source}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(row, ensure_ascii=False, indent=2, default=str))
    else:
        _print_schedule(row)
    return 0


def _apply_schedule_change(args, enabled: bool | None) -> int:
    updates = _schedule_updates(args)
    conn = _open()
    try:
        if enabled is None:
            row = scheduler.update_schedule(conn, args.source, **updates)
        else:
            row = scheduler.set_schedule_enabled(
                conn, args.source, enabled, **updates
            )
    except KeyError:
        print(f"Unknown or unimplemented source: {args.source}", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"Invalid schedule settings for {args.source}: {exc}", file=sys.stderr)
        return 2
    finally:
        conn.close()
    if args.json:
        print(json.dumps(row, ensure_ascii=False, indent=2, default=str))
    else:
        _print_schedule(row)
    return 0


def cmd_schedule_set(args) -> int:
    return _apply_schedule_change(args, None)


def cmd_schedule_enable(args) -> int:
    return _apply_schedule_change(args, True)


def cmd_schedule_disable(args) -> int:
    return _apply_schedule_change(args, False)


def cmd_scheduler_once(args) -> int:
    if not scheduler.scheduler_enabled():
        print(
            "Scheduler is disabled; set PROJECTX_SCHEDULER_ENABLED=1 to opt in.",
            file=sys.stderr,
        )
        return 1
    cycle = asyncio.run(scheduler.run_scheduler_once())
    if args.json:
        print(json.dumps(cycle, ensure_ascii=False, indent=2, default=str))
        return 0
    print(
        f"Scheduler cycle: enabled={cycle.get('enabled')} "
        f"ran={cycle.get('count', 0)} recovered={len(cycle.get('recovered', []))}"
    )
    for entry in cycle.get("ran", []):
        print(
            f"[{entry['source']}] status={entry.get('status')} "
            f"run_id={entry.get('run_id')} next_run_at={entry.get('next_run_at') or '-'}"
        )
    return 0


def cmd_scheduler_run(args) -> int:
    if not scheduler.scheduler_enabled():
        print(
            "Scheduler is disabled; set PROJECTX_SCHEDULER_ENABLED=1 to opt in.",
            file=sys.stderr,
        )
        return 1
    try:
        summary = scheduler.run_forever(
            max_cycles=args.max_cycles, poll_interval=args.poll_interval,
        )
    except KeyboardInterrupt:
        print("Scheduler stopped.", file=sys.stderr)
        return 130
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2, default=str))
    else:
        print(
            f"Scheduler stopped: cycles={summary.get('cycles', 0)} "
            f"runs={len(summary.get('ran', []))} stopped={summary.get('stopped')}"
        )
    return 0


def _add_schedule_update_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--interval", type=int, default=None, help="schedule interval in seconds")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--max-days", type=int, default=None)
    parser.add_argument("--max-pages", type=int, default=None)
    parser.add_argument("--detail-limit", type=int, default=None)
    parser.add_argument("--jitter", type=int, default=None, help="jitter seconds bound")
    parser.add_argument("--backoff-base", type=int, default=None)
    parser.add_argument("--backoff-max", type=int, default=None)
    parser.add_argument("--next-run-at", default=None, help="ISO-8601 timestamp or empty")
    parser.add_argument("--json", action="store_true")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="projectx-connectors", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="list registered sources and status")
    p_list.add_argument("--implemented", action="store_true", help="show only implemented connectors")
    p_list.add_argument("--json", action="store_true")
    p_list.set_defaults(func=cmd_list)

    p_enable = sub.add_parser("enable", help="enable an implemented source")
    p_enable.add_argument("source")
    p_enable.set_defaults(func=lambda a: cmd_toggle(a, True))

    p_disable = sub.add_parser("disable", help="disable a source without deleting data")
    p_disable.add_argument("source")
    p_disable.set_defaults(func=lambda a: cmd_toggle(a, False))

    p_run = sub.add_parser("run", help="run one, several, or all enabled connectors")
    p_run.add_argument("sources", nargs="*", help="source keys (default: all enabled with --all)")
    p_run.add_argument("--source", help="single source key or 'all'")
    p_run.add_argument("--all", action="store_true", help="run all enabled connectors")
    p_run.add_argument("--limit", type=int, default=250)
    p_run.add_argument("--max-days", type=int, default=21)
    p_run.add_argument("--max-pages", type=int, default=None)
    p_run.add_argument("--detail-limit", type=int, default=None)
    p_run.add_argument("--demo", action="store_true", help="use offline demo items for ponisha")
    p_run.add_argument("--json", action="store_true")
    p_run.set_defaults(func=cmd_run)

    p_stats = sub.add_parser("stats", help="show run history and stored data statistics")
    p_stats.add_argument("--limit", type=int, default=20)
    p_stats.add_argument("--json", action="store_true")
    p_stats.set_defaults(func=cmd_stats)

    p_re = sub.add_parser("reprocess", help="re-run normalization/persistence from stored raw items (no network)")
    p_re.add_argument("--source", default=None)
    p_re.add_argument("--limit", type=int, default=500)
    p_re.set_defaults(func=cmd_reprocess)

    p_sched_status = sub.add_parser("scheduler-status", help="show scheduler status, next_run_at and source schedules")
    p_sched_status.add_argument("--json", action="store_true")
    p_sched_status.set_defaults(func=cmd_scheduler_status)

    p_sched_once = sub.add_parser("scheduler-once", help="run one scheduler cycle (requires explicit env opt-in)")
    p_sched_once.add_argument("--json", action="store_true")
    p_sched_once.set_defaults(func=cmd_scheduler_once)

    p_sched_run = sub.add_parser("scheduler-run", help="run the scheduler continuously (requires explicit env opt-in)")
    p_sched_run.add_argument("--max-cycles", type=int, default=None)
    p_sched_run.add_argument("--poll-interval", type=float, default=None)
    p_sched_run.add_argument("--json", action="store_true")
    p_sched_run.set_defaults(func=cmd_scheduler_run)

    p_schedules = sub.add_parser("schedules", help="list per-source schedules and effective parameters")
    p_schedules.add_argument("--json", action="store_true")
    p_schedules.set_defaults(func=cmd_schedules)

    p_sched_show = sub.add_parser("schedule-show", help="show one source schedule")
    p_sched_show.add_argument("source")
    p_sched_show.add_argument("--json", action="store_true")
    p_sched_show.set_defaults(func=cmd_schedule_show)

    p_sched_set = sub.add_parser("schedule-set", help="update interval/run parameters/backoff for one source")
    p_sched_set.add_argument("source")
    _add_schedule_update_args(p_sched_set)
    p_sched_set.set_defaults(func=cmd_schedule_set)

    p_sched_enable = sub.add_parser("schedule-enable", help="enable the schedule for one source")
    p_sched_enable.add_argument("source")
    _add_schedule_update_args(p_sched_enable)
    p_sched_enable.set_defaults(func=cmd_schedule_enable)

    p_sched_disable = sub.add_parser("schedule-disable", help="disable the schedule for one source")
    p_sched_disable.add_argument("source")
    p_sched_disable.add_argument("--json", action="store_true")
    p_sched_disable.set_defaults(func=cmd_schedule_disable)
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
