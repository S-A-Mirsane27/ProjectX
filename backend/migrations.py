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


AUTH_OTPS_DDL = """
CREATE TABLE IF NOT EXISTS auth_otps (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  email TEXT NOT NULL,
  purpose TEXT NOT NULL CHECK(purpose IN ('email_verify', 'password_reset')),
  code_hash TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  attempts INTEGER NOT NULL DEFAULT 0,
  max_attempts INTEGER NOT NULL DEFAULT 5,
  consumed_at TEXT,
  invalidated_at TEXT,
  created_at TEXT NOT NULL
)
"""

AUTH_INDEXES = (
    ("idx_auth_otps_user_purpose", "auth_otps", "user_id, purpose, created_at"),
    ("idx_auth_otps_expires", "auth_otps", "expires_at"),
    ("idx_sessions_user_id", "sessions", "user_id"),
    ("idx_sessions_expires_at", "sessions", "expires_at"),
)


def _up_002(conn):
    """Additive email-verification / password-reset schema.

    Existing users keep every existing value; email_verified_at starts NULL so
    no legacy account is silently treated as verified.
    """
    if "email_verified_at" not in _columns(conn, "users"):
        conn.execute("ALTER TABLE users ADD COLUMN email_verified_at TEXT")
    conn.execute(AUTH_OTPS_DDL)
    for name, table, columns in AUTH_INDEXES:
        conn.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {table}({columns})")


def _down_002(conn):
    for name, _, _ in reversed(AUTH_INDEXES):
        conn.execute(f"DROP INDEX IF EXISTS {name}")
    conn.execute("DROP TABLE IF EXISTS auth_otps")
    if "email_verified_at" in _columns(conn, "users"):
        conn.execute("ALTER TABLE users DROP COLUMN email_verified_at")


# ---------------------------------------------------------------------------
# v3 — canonical connector contract, raw storage, feature/completeness
# metadata, connector registry and non-destructive duplicate links.
#
# ``opportunities.budget_min/budget_max`` stay in Toman for legacy UI/API
# compatibility; the canonical IRR amounts live in ``price_min_irr`` /
# ``price_max_irr``. Legacy rows keep NULL canonical fields and
# ``validation_status='legacy'``.
# ---------------------------------------------------------------------------

V3_OPPORTUNITY_COLUMNS = (
    ("canonical_category", "TEXT"),
    ("source_category", "TEXT"),
    ("price_type", "TEXT NOT NULL DEFAULT 'unknown'"),
    ("currency", "TEXT NOT NULL DEFAULT 'IRR'"),
    ("price_unit", "TEXT NOT NULL DEFAULT 'unknown'"),
    ("price_raw", "TEXT NOT NULL DEFAULT ''"),
    ("price_min_irr", "INTEGER"),
    ("price_max_irr", "INTEGER"),
    ("canonical_skills_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("source_skills_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("features_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("provenance_json", "TEXT NOT NULL DEFAULT '{}'"),
    ("completeness_json", "TEXT NOT NULL DEFAULT '{}'"),
    ("field_issues_json", "TEXT NOT NULL DEFAULT '{}'"),
    ("validation_status", "TEXT NOT NULL DEFAULT 'legacy'"),
    ("normalized_schema_version", "TEXT"),
    ("dedup_fingerprint", "TEXT NOT NULL DEFAULT ''"),
    ("source_status", "TEXT"),
    ("posted_at", "TEXT"),
    ("collected_at", "TEXT"),
    ("duration_days", "INTEGER"),
    ("experience_level", "TEXT"),
    ("work_mode", "TEXT"),
    ("employment_type", "TEXT"),
    ("location", "TEXT"),
    ("team_size", "INTEGER"),
    ("employer_rating", "REAL"),
    ("employer_history_json", "TEXT NOT NULL DEFAULT '{}'"),
    ("portfolio_required", "INTEGER"),
    ("long_term", "INTEGER"),
    ("raw_item_id", "INTEGER"),
)

V3_AGENT_RUN_COLUMNS = (
    ("items_failed", "INTEGER NOT NULL DEFAULT 0"),
    ("items_duplicate", "INTEGER NOT NULL DEFAULT 0"),
    ("items_skipped", "INTEGER NOT NULL DEFAULT 0"),
    ("pages_fetched", "INTEGER NOT NULL DEFAULT 0"),
    ("run_stats_json", "TEXT NOT NULL DEFAULT '{}'"),
    ("duration_ms", "INTEGER"),
    ("finished_at", "TEXT"),
    ("trigger", "TEXT NOT NULL DEFAULT 'manual'"),
)

RAW_OPPORTUNITIES_DDL = """
CREATE TABLE IF NOT EXISTS raw_opportunities (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source TEXT NOT NULL,
  external_id TEXT NOT NULL DEFAULT '',
  url TEXT NOT NULL DEFAULT '',
  raw_key TEXT NOT NULL UNIQUE,
  raw_hash TEXT NOT NULL,
  raw_json TEXT NOT NULL,
  parse_status TEXT NOT NULL DEFAULT 'raw',
  error TEXT NOT NULL DEFAULT '',
  collected_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  processed_at TEXT,
  last_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  normalized_json TEXT,
  opportunity_id INTEGER
)
"""

CONNECTOR_SOURCES_DDL = """
CREATE TABLE IF NOT EXISTS connector_sources (
  source TEXT PRIMARY KEY,
  display_name TEXT NOT NULL DEFAULT '',
  base_url TEXT NOT NULL DEFAULT '',
  enabled INTEGER NOT NULL DEFAULT 1,
  status TEXT NOT NULL DEFAULT 'unverified',
  robots_policy TEXT NOT NULL DEFAULT '',
  notes TEXT NOT NULL DEFAULT '',
  public_fields_json TEXT NOT NULL DEFAULT '[]',
  last_run_at TEXT,
  last_status TEXT,
  last_error TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
)
"""

DUPLICATE_LINKS_DDL = """
CREATE TABLE IF NOT EXISTS opportunity_duplicate_links (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  duplicate_opportunity_id INTEGER NOT NULL,
  primary_opportunity_id INTEGER NOT NULL,
  duplicate_source TEXT NOT NULL,
  primary_source TEXT NOT NULL,
  reason TEXT NOT NULL DEFAULT '',
  fingerprint TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(duplicate_opportunity_id)
)
"""

V3_INDEXES = (
    ("idx_opportunities_dedup_fingerprint", "opportunities", "dedup_fingerprint"),
    ("idx_opportunities_canonical_category", "opportunities", "canonical_category"),
    ("idx_raw_opportunities_source", "raw_opportunities", "source"),
    ("idx_raw_opportunities_external_id", "raw_opportunities", "source, external_id"),
    ("idx_raw_opportunities_processed", "raw_opportunities", "parse_status"),
    ("idx_duplicate_links_primary", "opportunity_duplicate_links", "primary_opportunity_id"),
)


def _up_003(conn):
    existing = _columns(conn, "opportunities")
    for name, declaration in V3_OPPORTUNITY_COLUMNS:
        if name not in existing:
            conn.execute(f"ALTER TABLE opportunities ADD COLUMN {name} {declaration}")
    run_columns = _columns(conn, "agent_runs")
    for name, declaration in V3_AGENT_RUN_COLUMNS:
        if name not in run_columns:
            conn.execute(f"ALTER TABLE agent_runs ADD COLUMN {name} {declaration}")
    conn.execute(RAW_OPPORTUNITIES_DDL)
    conn.execute(CONNECTOR_SOURCES_DDL)
    conn.execute(DUPLICATE_LINKS_DDL)
    for name, table, columns in V3_INDEXES:
        conn.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {table}({columns})")


def _down_003(conn):
    for name, _, _ in reversed(V3_INDEXES):
        conn.execute(f"DROP INDEX IF EXISTS {name}")
    conn.execute("DROP TABLE IF EXISTS opportunity_duplicate_links")
    conn.execute("DROP TABLE IF EXISTS connector_sources")
    conn.execute("DROP TABLE IF EXISTS raw_opportunities")
    existing = _columns(conn, "agent_runs")
    for name, _ in reversed(V3_AGENT_RUN_COLUMNS):
        if name in existing:
            conn.execute(f"ALTER TABLE agent_runs DROP COLUMN {name}")
    existing = _columns(conn, "opportunities")
    for name, _ in reversed(V3_OPPORTUNITY_COLUMNS):
        if name in existing:
            conn.execute(f"ALTER TABLE opportunities DROP COLUMN {name}")


# ---------------------------------------------------------------------------
# v4 — raw provenance metadata: list/detail parser versions and fetch times.
#
# Additive only. Existing raw payloads and legacy rows are never rewritten;
# new nullable/defaulted columns are populated for newly stored raw items and
# old rows keep their original raw_json/normalized_json byte-for-byte.
# ---------------------------------------------------------------------------

V4_RAW_COLUMNS = (
    ("parser_version", "TEXT NOT NULL DEFAULT ''"),
    ("detail_parser_version", "TEXT"),
    ("detail_status", "TEXT NOT NULL DEFAULT ''"),
    ("fetched_at", "TEXT"),
    ("detail_fetched_at", "TEXT"),
)

V4_INDEXES = (
    ("idx_raw_opportunities_detail_status", "raw_opportunities", "source, detail_status"),
)


def _up_004(conn):
    existing = _columns(conn, "raw_opportunities")
    for name, declaration in V4_RAW_COLUMNS:
        if name not in existing:
            conn.execute(f"ALTER TABLE raw_opportunities ADD COLUMN {name} {declaration}")
    for name, table, columns in V4_INDEXES:
        conn.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {table}({columns})")


def _down_004(conn):
    for name, _, _ in reversed(V4_INDEXES):
        conn.execute(f"DROP INDEX IF EXISTS {name}")
    existing = _columns(conn, "raw_opportunities")
    for name, _ in reversed(V4_RAW_COLUMNS):
        if name in existing:
            conn.execute(f"ALTER TABLE raw_opportunities DROP COLUMN {name}")


# ---------------------------------------------------------------------------
# v5 — durable scheduler leases, per-source scheduler settings and run
# lifecycle metadata. Additive only: existing runs/raw/opportunity rows keep
# every existing value; new lifecycle columns are nullable/defaulted.
# ---------------------------------------------------------------------------

V5_AGENT_RUN_COLUMNS = (
    ("started_at", "TEXT"),
    ("heartbeat_at", "TEXT"),
    ("stop_reason", "TEXT NOT NULL DEFAULT ''"),
    ("parameters_json", "TEXT NOT NULL DEFAULT '{}'"),
    ("worker_id", "TEXT"),
)

CONNECTOR_RUN_LEASES_DDL = """
CREATE TABLE IF NOT EXISTS connector_run_leases (
  source TEXT PRIMARY KEY,
  owner_id TEXT NOT NULL,
  run_id INTEGER NOT NULL,
  acquired_at TEXT NOT NULL,
  heartbeat_at TEXT NOT NULL,
  expires_at TEXT NOT NULL
)
"""

CONNECTOR_SCHEDULES_DDL = """
CREATE TABLE IF NOT EXISTS connector_schedules (
  source TEXT PRIMARY KEY,
  schedule_enabled INTEGER NOT NULL DEFAULT 0 CHECK(schedule_enabled IN (0, 1)),
  interval_seconds INTEGER NOT NULL DEFAULT 3600 CHECK(interval_seconds > 0),
  next_run_at TEXT,
  "limit" INTEGER NOT NULL DEFAULT 250 CHECK("limit" > 0),
  max_days INTEGER NOT NULL DEFAULT 21 CHECK(max_days > 0),
  max_pages INTEGER,
  detail_limit INTEGER,
  jitter_seconds INTEGER NOT NULL DEFAULT 0 CHECK(jitter_seconds >= 0),
  backoff_base_seconds INTEGER NOT NULL DEFAULT 300 CHECK(backoff_base_seconds >= 0),
  backoff_max_seconds INTEGER NOT NULL DEFAULT 3600 CHECK(backoff_max_seconds >= 0),
  consecutive_failures INTEGER NOT NULL DEFAULT 0,
  last_scheduled_at TEXT,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
)
"""

V5_INDEXES = (
    ("idx_agent_runs_source_created_at", "agent_runs", "source, created_at"),
    ("idx_agent_runs_source_status_created_at", "agent_runs", "source, status, created_at"),
    ("idx_agent_runs_created_at", "agent_runs", "created_at"),
    ("idx_connector_schedules_due", "connector_schedules", "schedule_enabled, next_run_at"),
)


def _up_005(conn):
    run_columns = _columns(conn, "agent_runs")
    for name, declaration in V5_AGENT_RUN_COLUMNS:
        if name not in run_columns:
            conn.execute(f"ALTER TABLE agent_runs ADD COLUMN {name} {declaration}")
    conn.execute(CONNECTOR_RUN_LEASES_DDL)
    conn.execute(CONNECTOR_SCHEDULES_DDL)
    for name, table, columns in V5_INDEXES:
        conn.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {table}({columns})")


def _down_005(conn):
    for name, _, _ in reversed(V5_INDEXES):
        conn.execute(f"DROP INDEX IF EXISTS {name}")
    conn.execute("DROP TABLE IF EXISTS connector_schedules")
    conn.execute("DROP TABLE IF EXISTS connector_run_leases")
    existing = _columns(conn, "agent_runs")
    for name, _ in reversed(V5_AGENT_RUN_COLUMNS):
        if name in existing:
            conn.execute(f"ALTER TABLE agent_runs DROP COLUMN {name}")


MIGRATIONS = (
    (1, "opportunity_structured_fields", _up_001, _down_001),
    (2, "auth_email_otp", _up_002, _down_002),
    (3, "connector_contract_raw_features_dedup", _up_003, _down_003),
    (4, "raw_parser_fetch_provenance", _up_004, _down_004),
    (5, "scheduler_leases_run_lifecycle", _up_005, _down_005),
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
