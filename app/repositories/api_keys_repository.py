"""Storage for API keys (the `api_keys` table in each tenant's database).

Two kinds share the table: keys an administrator creates for another system
(``user_id`` NULL), and device sign-ins, made when a user signs in from a phone
app (``user_id`` set): those act as that user.

Only a SHA-256 hash of each key is stored. Keys are long random strings, so a
fast hash is enough: nobody can guess one from its hash.
"""

from __future__ import annotations

import sqlite3
import uuid
from datetime import datetime, timedelta, timezone

from app.db import db_session

ACCESS_LEVELS = ("read", "write")
_COLUMNS = "id, name, access, prefix, created_at, created_by, last_used_at, user_id"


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
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS api_idempotency (
                key_id TEXT NOT NULL,
                idempotency_key TEXT NOT NULL,
                fingerprint TEXT NOT NULL,
                status INTEGER,
                content_type TEXT,
                body BLOB,
                created_at TEXT NOT NULL,
                PRIMARY KEY (key_id, idempotency_key)
            )
            """
        )
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(api_keys)").fetchall()}
        if "user_id" not in columns:
            connection.execute("ALTER TABLE api_keys ADD COLUMN user_id INTEGER REFERENCES users(id) ON DELETE CASCADE")


def create(
    name: str, access: str, key_hash: str, prefix: str, created_by: str, user_id: int | None = None
) -> sqlite3.Row:
    key_id = str(uuid.uuid4())
    with db_session() as connection:
        connection.execute(
            """
            INSERT INTO api_keys (id, name, access, key_hash, prefix, created_at, created_by, user_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (key_id, name, access, key_hash, prefix, _now().isoformat(timespec="seconds"), created_by, user_id),
        )
        return connection.execute(f"SELECT {_COLUMNS} FROM api_keys WHERE id = ?", (key_id,)).fetchone()


def list_active() -> list[sqlite3.Row]:
    """Keys for other systems, not device sign-ins."""
    with db_session() as connection:
        return connection.execute(
            f"SELECT {_COLUMNS} FROM api_keys WHERE revoked_at IS NULL AND user_id IS NULL ORDER BY created_at DESC, name"
        ).fetchall()


def list_active_devices() -> list[sqlite3.Row]:
    """Device sign-ins, with the user's email, most recently used first."""
    with db_session() as connection:
        return connection.execute(
            """
            SELECT api_keys.id, api_keys.name, api_keys.created_at, api_keys.last_used_at,
                   api_keys.user_id, users.email
            FROM api_keys JOIN users ON users.id = api_keys.user_id
            WHERE api_keys.revoked_at IS NULL
            ORDER BY COALESCE(api_keys.last_used_at, api_keys.created_at) DESC
            """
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


# --- Idempotency keys ------------------------------------------------------------
# One row per API key and Idempotency-Key: the request's fingerprint and, once it
# is answered, the answer. ``status`` NULL: still running.

IDEMPOTENCY_HOURS = 24


def claim_idempotency_key(key_id: str, idempotency_key: str, fingerprint: str) -> tuple[str, sqlite3.Row | None]:
    """("new", None) when this request may run; ("replay", row) with the stored answer;
    ("mismatch", None) for a key used before with another request; ("running", None)."""
    now = _now()
    cutoff = (now - timedelta(hours=IDEMPOTENCY_HOURS)).isoformat(timespec="seconds")
    with db_session() as connection:
        connection.execute("DELETE FROM api_idempotency WHERE created_at < ?", (cutoff,))
        row = connection.execute(
            "SELECT * FROM api_idempotency WHERE key_id = ? AND idempotency_key = ?", (key_id, idempotency_key)
        ).fetchone()
        if row is None:
            connection.execute(
                "INSERT INTO api_idempotency (key_id, idempotency_key, fingerprint, created_at) VALUES (?, ?, ?, ?)",
                (key_id, idempotency_key, fingerprint, now.isoformat(timespec="seconds")),
            )
            return "new", None
    if row["fingerprint"] != fingerprint:
        return "mismatch", None
    if row["status"] is None:
        return "running", None
    return "replay", row


def save_idempotent_answer(key_id: str, idempotency_key: str, status: int, content_type: str, body: bytes) -> None:
    with db_session() as connection:
        connection.execute(
            "UPDATE api_idempotency SET status = ?, content_type = ?, body = ? WHERE key_id = ? AND idempotency_key = ?",
            (status, content_type, body, key_id, idempotency_key),
        )


def release_idempotency_key(key_id: str, idempotency_key: str) -> None:
    """Forget a request that failed with a server error, so it can be retried."""
    with db_session() as connection:
        connection.execute(
            "DELETE FROM api_idempotency WHERE key_id = ? AND idempotency_key = ?", (key_id, idempotency_key)
        )
