"""
db.py — database connection and tables.

A new connection is opened for each operation. That is cheap in SQLite and
avoids sharing one connection between the web handlers, the live updates and
the network listener, which all run separately.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    username       TEXT    NOT NULL UNIQUE,
    password_hash  TEXT    NOT NULL,
    is_admin       INTEGER NOT NULL DEFAULT 0,
    must_change    INTEGER NOT NULL DEFAULT 0,   -- force set-your-own-credentials
    created_at     REAL    NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash  TEXT    PRIMARY KEY,             -- sha256 of the opaque cookie
    user_id     INTEGER NOT NULL,
    created_at  REAL    NOT NULL,
    last_seen   REAL    NOT NULL,                -- for the sliding idle expiry
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS remember_tokens (
    token_hash  TEXT    PRIMARY KEY,             -- sha256 of the remember cookie
    user_id     INTEGER NOT NULL,
    created_at  REAL    NOT NULL,
    expires_at  REAL    NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS app_access (
    user_id   INTEGER NOT NULL,
    app_name  TEXT    NOT NULL,
    PRIMARY KEY (user_id, app_name),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

-- Devices are ONLY ever created via UDP discovery (0xC253 reply).
CREATE TABLE IF NOT EXISTS devices (
    esp_id                INTEGER PRIMARY KEY,   -- uint16 assigned at flash time
    name                  TEXT    NOT NULL,      -- user-editable display name
    ip                    TEXT,                  -- observed source IP of last reply
    first_seen            REAL    NOT NULL,
    last_seen             REAL    NOT NULL,      -- any message (reply/keep-alive/climate)
    cumulative_runtime_s  INTEGER NOT NULL DEFAULT 0,
    last_uptime_s         INTEGER,               -- last reported uptime (reboot detect)
    definition_json       TEXT,                  -- uploaded IR definition file
    last_sent_freq        INTEGER,               -- last-sent state (per device)
    last_sent_raw         TEXT,                  -- JSON list[int] of last-sent durations
    device_type           INTEGER NOT NULL DEFAULT 0,  -- DeviceType announced by the ESP
    temperature_c         REAL,                  -- last valid climate reading
    humidity_pct          REAL,
    climate_status        INTEGER,               -- ClimateStatus of the LAST report
    climate_updated_at    REAL                   -- when the last VALID reading arrived
);
"""

# Columns added after the first release. Creating a table does nothing if it
# already exists, so an older database needs these added separately. Each one is
# only applied if it is actually missing, so this is safe to run on every start.
_DEVICE_COLUMN_MIGRATIONS: list[tuple[str, str]] = [
    ("device_type",        "INTEGER NOT NULL DEFAULT 0"),
    ("temperature_c",      "REAL"),
    ("humidity_pct",       "REAL"),
    ("climate_status",     "INTEGER"),
    ("climate_updated_at", "REAL"),
]


def _migrate(conn) -> None:
    existing = {row["name"] for row in conn.execute("PRAGMA table_info(devices)")}
    if not existing:
        return  # brand new database, the table above already has every column
    for column, spec in _DEVICE_COLUMN_MIGRATIONS:
        if column not in existing:
            conn.execute(f"ALTER TABLE devices ADD COLUMN {column} {spec}")


@contextmanager
def connection():
    """Open a connection, commit on success, roll back on error, always close."""
    conn = sqlite3.connect(str(config.DB_PATH), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    """Create the tables if needed, then add any columns an older database is
    missing."""
    Path(config.DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    with connection() as conn:
        conn.executescript(SCHEMA)
        _migrate(conn)
