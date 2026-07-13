from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from app.config import get_settings

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS tenants (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS oauth_states (
    state TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    code_verifier TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS posthog_connections (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    posthog_user_uuid TEXT,
    posthog_user_email TEXT,
    organization_id TEXT,
    organization_name TEXT,
    region TEXT NOT NULL,
    api_host TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending_project',
    scopes TEXT,
    selected_project_id INTEGER,
    selected_project_name TEXT,
    confirmed_at TEXT,
    connected_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    last_refreshed_at TEXT,
    last_validated_at TEXT,
    UNIQUE (tenant_id)
);

CREATE TABLE IF NOT EXISTS oauth_credentials (
    connection_id TEXT PRIMARY KEY
        REFERENCES posthog_connections(id) ON DELETE CASCADE,
    access_token_enc BLOB NOT NULL,
    refresh_token_enc BLOB NOT NULL,
    token_type TEXT NOT NULL DEFAULT 'Bearer',
    access_token_expires_at TEXT NOT NULL,
    scope TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS posthog_projects (
    id TEXT PRIMARY KEY,
    connection_id TEXT NOT NULL
        REFERENCES posthog_connections(id) ON DELETE CASCADE,
    project_id INTEGER NOT NULL,
    project_uuid TEXT,
    name TEXT NOT NULL,
    api_token_enc BLOB NOT NULL,
    is_primary INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (connection_id, project_id)
);

CREATE INDEX IF NOT EXISTS idx_oauth_states_expires
    ON oauth_states(expires_at);
CREATE INDEX IF NOT EXISTS idx_projects_connection
    ON posthog_projects(connection_id);
"""

# Columns added after initial POC schema (SQLite has no IF NOT EXISTS for columns).
_CONNECTION_MIGRATIONS: list[tuple[str, str]] = [
    ("selected_project_id", "INTEGER"),
    ("selected_project_name", "TEXT"),
    ("confirmed_at", "TEXT"),
    ("last_validated_at", "TEXT"),
]


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def connect() -> sqlite3.Connection:
    settings = get_settings()
    path = Path(settings.database_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def get_db() -> Iterator[sqlite3.Connection]:
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _migrate(conn: sqlite3.Connection) -> None:
    cols = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(posthog_connections)").fetchall()
    }
    for name, col_type in _CONNECTION_MIGRATIONS:
        if name not in cols:
            conn.execute(f"ALTER TABLE posthog_connections ADD COLUMN {name} {col_type}")
    # Pre-select schema: active without selection → pending_project
    if "selected_project_id" in {
        row["name"] for row in conn.execute("PRAGMA table_info(posthog_connections)").fetchall()
    }:
        conn.execute(
            """
            UPDATE posthog_connections
            SET status = 'pending_project'
            WHERE selected_project_id IS NULL
              AND status = 'active'
            """
        )


def init_db() -> None:
    settings = get_settings()
    with get_db() as conn:
        conn.executescript(SCHEMA)
        _migrate(conn)
        conn.execute(
            """
            INSERT INTO tenants (id, name, created_at)
            VALUES (?, ?, ?)
            ON CONFLICT(id) DO NOTHING
            """,
            (settings.default_tenant_id, settings.default_tenant_name, utc_now()),
        )


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return dict(row)
