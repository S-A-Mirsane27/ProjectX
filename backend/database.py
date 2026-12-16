import os
import sqlite3
from pathlib import Path

import migrations

DB_PATH = Path(os.getenv("PROJECTX_DB_PATH", Path(__file__).resolve().parent / "projectx.db"))


def get_connection():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


def _ensure_column(conn, table, column, declaration):
    existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
    if column not in existing:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {declaration}")


def init_db():
    conn = get_connection()
    try:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS users (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          email TEXT UNIQUE NOT NULL,
          name TEXT NOT NULL,
          specialty TEXT DEFAULT 'برنامه‌نویس وب',
          avatar_url TEXT DEFAULT '',
          google_sub TEXT UNIQUE,
          password_hash TEXT DEFAULT '',
          account_role TEXT NOT NULL DEFAULT 'user' CHECK(account_role IN ('user','admin')),
          skills TEXT DEFAULT 'React,Python,FastAPI,WordPress,JavaScript',
          keywords TEXT DEFAULT 'وب,سایت,داشبورد,فروشگاه,API',
          created_at TEXT DEFAULT CURRENT_TIMESTAMP,
          last_login_at TEXT
        );
        CREATE TABLE IF NOT EXISTS sessions (
          token_hash TEXT PRIMARY KEY,
          user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          expires_at TEXT NOT NULL,
          created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS opportunities (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          source TEXT NOT NULL,
          source_project_id TEXT DEFAULT '',
          title TEXT NOT NULL,
          description TEXT DEFAULT '',
          url TEXT NOT NULL,
          skills TEXT DEFAULT '[]',
          budget TEXT DEFAULT 'نامشخص',
          proposal_count INTEGER,
          age_days INTEGER,
          content_hash TEXT NOT NULL,
          first_seen_at TEXT DEFAULT CURRENT_TIMESTAMP,
          last_seen_at TEXT DEFAULT CURRENT_TIMESTAMP,
          updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
          UNIQUE(source, source_project_id),
          UNIQUE(source, url)
        );
        CREATE INDEX IF NOT EXISTS idx_opportunities_source ON opportunities(source);
        CREATE INDEX IF NOT EXISTS idx_opportunities_last_seen ON opportunities(last_seen_at);
        CREATE TABLE IF NOT EXISTS user_opportunity_states (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          opportunity_id INTEGER NOT NULL REFERENCES opportunities(id) ON DELETE CASCADE,
          state TEXT NOT NULL DEFAULT 'new' CHECK(state IN ('new','saved','completed','rejected')),
          updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
          UNIQUE(user_id, opportunity_id)
        );
        CREATE TABLE IF NOT EXISTS agent_runs (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          source TEXT NOT NULL,
          status TEXT NOT NULL,
          items_found INTEGER DEFAULT 0,
          items_new INTEGER DEFAULT 0,
          items_updated INTEGER DEFAULT 0,
          error_message TEXT DEFAULT '',
          created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS admin_audit (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          admin_user_id INTEGER,
          action TEXT NOT NULL,
          target TEXT DEFAULT '',
          details TEXT DEFAULT '',
          created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        """)
        # Additive migration only. No existing records are dropped or rewritten.
        _ensure_column(conn, "opportunities", "raw_data_json", "TEXT NOT NULL DEFAULT '{}'")
        _ensure_column(conn, "opportunities", "source_fields_json", "TEXT NOT NULL DEFAULT '{}'")
        _ensure_column(conn, "opportunities", "source_last_published_text", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "opportunities", "source_updated_at", "TEXT NOT NULL DEFAULT ''")
        # Versioned additive migrations (structured budget/skills/time fields).
        migrations.apply_pending(conn)
        # Bootstrap an initial administrator only through an explicit user id and
        # only while no administrator exists. Promotion by email is intentionally
        # unsupported: signup emails are not verified, so anyone could claim the
        # configured address and gain admin access.
        bootstrap_admin_id = os.getenv("PROJECTX_ADMIN_USER_ID", "").strip()
        if bootstrap_admin_id.isdigit():
            has_admin = conn.execute(
                "SELECT 1 FROM users WHERE account_role='admin' LIMIT 1"
            ).fetchone()
            if not has_admin:
                conn.execute(
                    "UPDATE users SET account_role='admin' WHERE id=?",
                    (int(bootstrap_admin_id),),
                )
        conn.commit()
    finally:
        conn.close()
