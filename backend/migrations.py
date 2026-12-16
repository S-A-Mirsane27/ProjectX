"""Versioned, reversible, additive schema migrations for ProjectX.

Each migration has an ``up`` and a ``down`` step. Migrations only add nullable /
defaulted columns, so existing rows are preserved and older code keeps working.
Applied versions are recorded in ``schema_migrations``.

    apply_pending(conn)            # idempotent; called from database.init_db()
    rollback_to(conn, version)     # runs ``down`` for every newer migration

The real database is never migrated by tests or tooling: it is upgraded only
when the application itself starts with this code.
"""

from __future__ import annotations

NEW_OPPORTUNITY_COLUMNS = (
    ("budget_min", "INTEGER"),
    ("budget_max", "INTEGER"),
    ("budget_type", "TEXT NOT NULL DEFAULT 'unknown'"),
    ("source_created_at", "TEXT"),
    ("deadline", "TEXT"),
    ("project_type", "TEXT"),
    ("skills_meta_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("proposal_count_updated_at", "TEXT"),
)


def _columns(conn, table):
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def _up_001(conn):
    existing = _columns(conn, "opportunities")
    for name, declaration in NEW_OPPORTUNITY_COLUMNS:
        if name not in existing:
            conn.execute(f"ALTER TABLE opportunities ADD COLUMN {name} {declaration}")


def _down_001(conn):
    existing = _columns(conn, "opportunities")
    for name, _ in reversed(NEW_OPPORTUNITY_COLUMNS):
        if name in existing:
            conn.execute(f"ALTER TABLE opportunities DROP COLUMN {name}")


MIGRATIONS = (
    (1, "opportunity_structured_fields", _up_001, _down_001),
)


def _ensure_table(conn):
    conn.execute(
        """CREATE TABLE IF NOT EXISTS schema_migrations (
             version INTEGER PRIMARY KEY,
             name TEXT NOT NULL,
             applied_at TEXT DEFAULT CURRENT_TIMESTAMP
           )"""
    )


def applied_versions(conn) -> list[int]:
    _ensure_table(conn)
    return [row[0] for row in conn.execute("SELECT version FROM schema_migrations ORDER BY version")]


def apply_pending(conn) -> list[int]:
    """Apply every migration that is not recorded yet; returns the new versions."""
    _ensure_table(conn)
    done = set(applied_versions(conn))
    applied: list[int] = []
    for version, name, up, _ in MIGRATIONS:
        if version in done:
            continue
        up(conn)
        conn.execute("INSERT INTO schema_migrations(version, name) VALUES(?, ?)", (version, name))
        applied.append(version)
    return applied


def rollback_to(conn, target_version: int = 0) -> list[int]:
    """Undo migrations newer than ``target_version`` (newest first)."""
    _ensure_table(conn)
    done = set(applied_versions(conn))
    undone: list[int] = []
    for version, _, _, down in sorted(MIGRATIONS, key=lambda m: m[0], reverse=True):
        if version > target_version and version in done:
            down(conn)
            conn.execute("DELETE FROM schema_migrations WHERE version=?", (version,))
            undone.append(version)
    return undone
