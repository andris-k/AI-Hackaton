"""Storage for API keys (the `api_keys` table in each tenant's database).

Only a SHA-256 hash of each key is stored. Keys are long random strings, so a
fast hash is enough: nobody can guess one from its hash.
"""

from __future__ import annotations

import sqlite3
import uuid
from datetime import datetime, timedelta, timezone

from app.db import db_session

ACCESS_LEVELS = ("read", "write")
_COLUMNS = "id, name, access, prefix, created_at, created_by, last_used_at"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def initialize_api_key_storage() -> None:
    with db_session() as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS api_keys (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL CHECK (length(name) <= 100),
                access TEXT NOT NULL CHECK (access IN ('read', 'write')),
                key_hash TEXT NOT NULL UNIQUE,
                prefix TEXT NOT NULL,
                created_at TEXT NOT NULL,
                created_by TEXT,
                last_used_at TEXT,
                revoked_at TEXT
            )
            """
        )


def create(name: str, access: str, key_hash: str, prefix: str, created_by: str) -> sqlite3.Row:
    key_id = str(uuid.uuid4())
    with db_session() as connection:
        connection.execute(
            """
            INSERT INTO api_keys (id, name, access, key_hash, prefix, created_at, created_by)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (key_id, name, access, key_hash, prefix, _now().isoformat(timespec="seconds"), created_by),
        )
        return connection.execute(f"SELECT {_COLUMNS} FROM api_keys WHERE id = ?", (key_id,)).fetchone()


def list_active() -> list[sqlite3.Row]:
    with db_session() as connection:
        return connection.execute(
            f"SELECT {_COLUMNS} FROM api_keys WHERE revoked_at IS NULL ORDER BY created_at DESC, name"
        ).fetchall()


def get_active(key_id: str) -> sqlite3.Row | None:
    with db_session() as connection:
        return connection.execute(
            f"SELECT {_COLUMNS} FROM api_keys WHERE id = ? AND revoked_at IS NULL", (key_id,)
        ).fetchone()


def find_active_by_hash(key_hash: str) -> sqlite3.Row | None:
    with db_session() as connection:
        return connection.execute(
            f"SELECT {_COLUMNS} FROM api_keys WHERE key_hash = ? AND revoked_at IS NULL", (key_hash,)
        ).fetchone()


def touch(key_id: str) -> None:
    """Record that the key was used. At most once a minute, so a busy client
    doesn't cause a write on every request."""
    now = _now()
    with db_session() as connection:
        connection.execute(
            "UPDATE api_keys SET last_used_at = ? WHERE id = ? AND (last_used_at IS NULL OR last_used_at < ?)",
            (now.isoformat(timespec="seconds"), key_id, (now - timedelta(minutes=1)).isoformat(timespec="seconds")),
        )


def revoke(key_id: str) -> bool:
    with db_session() as connection:
        cursor = connection.execute(
            "UPDATE api_keys SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
            (_now().isoformat(timespec="seconds"), key_id),
        )
        return cursor.rowcount > 0
