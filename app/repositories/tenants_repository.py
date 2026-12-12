"""The central database: the list of tenants, and which tenant each email logs in to.

It holds no tenant data. Accounts themselves (password, role, status) are in the
tenant's own database; ``tenant_logins`` only makes an email unique across tenants
and tells the login form which database to check.
"""

from __future__ import annotations

import secrets
import sqlite3
import uuid
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import datetime, timezone

from app import config
from app.tenancy import DEFAULT_TENANT_ID, Tenant

DEFAULT_TENANT_NAME = "Main organization"
_TENANT_COLUMNS = "id, name, status, join_code, created_at, activated_at"


@contextmanager
def _central_session() -> Iterator[sqlite3.Connection]:
    path = config.central_database_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _new_join_code() -> str:
    return secrets.token_urlsafe(16)


def _email_key(email: str) -> str:
    return email.strip().lower()


def initialize() -> None:
    with _central_session() as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS tenants (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL CHECK (length(name) <= 100),
                status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'suspended')),
                join_code TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL,
                activated_at TEXT
            )
            """
        )
        # Names were unique at first. Tenants can now choose their own name, and an
        # "already exists" would tell them about other tenants.
        connection.execute("DROP INDEX IF EXISTS ux_tenants_name")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS tenant_logins (
                email TEXT PRIMARY KEY,
                tenant_id TEXT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE
            )
            """
        )
        connection.execute("CREATE INDEX IF NOT EXISTS idx_tenant_logins_tenant_id ON tenant_logins(tenant_id)")
        connection.execute(
            """
            INSERT INTO tenants (id, name, join_code, created_at, activated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (id) DO NOTHING
            """,
            (DEFAULT_TENANT_ID, DEFAULT_TENANT_NAME, _new_join_code(), _now(), _now()),
        )


def to_tenant(row: sqlite3.Row) -> Tenant:
    return Tenant(id=str(row["id"]), name=str(row["name"]), is_active=row["status"] == "active")


def _find(condition: str, value: str) -> sqlite3.Row | None:
    with _central_session() as connection:
        return connection.execute(f"SELECT {_TENANT_COLUMNS} FROM tenants WHERE {condition}", (value,)).fetchone()


def get_by_id(tenant_id: str) -> sqlite3.Row | None:
    return _find("id = ?", tenant_id)


def find_by_join_code(join_code: str) -> sqlite3.Row | None:
    return _find("join_code = ?", join_code.strip())


def find_by_email(email: str) -> sqlite3.Row | None:
    return _find("id = (SELECT tenant_id FROM tenant_logins WHERE email = ?)", _email_key(email))


def list_all() -> list[sqlite3.Row]:
    """All tenants with their number of accounts, the default one first."""
    with _central_session() as connection:
        return connection.execute(
            f"""
            SELECT {_TENANT_COLUMNS},
                   (SELECT COUNT(1) FROM tenant_logins WHERE tenant_id = tenants.id) AS users_count
            FROM tenants
            ORDER BY id <> ?, lower(name)
            """,
            (DEFAULT_TENANT_ID,),
        ).fetchall()


def _require_free_name(connection: sqlite3.Connection, name: str, exclude_id: str | None = None) -> None:
    # Compared in Python: SQLite's lower() only handles ASCII letters.
    for row in connection.execute("SELECT id, name FROM tenants"):
        if row["id"] != exclude_id and str(row["name"]).casefold() == name.casefold():
            raise ValueError("A tenant with this name already exists.")


def create(name: str, first_email: str) -> sqlite3.Row:
    """Create a tenant and reserve its first login. Raises ValueError if the name
    or the email is already used."""
    tenant_id = uuid.uuid4().hex
    with _central_session() as connection:
        _require_free_name(connection, name)
        connection.execute(
            "INSERT INTO tenants (id, name, join_code, created_at) VALUES (?, ?, ?, ?)",
            (tenant_id, name, _new_join_code(), _now()),
        )
        _insert_login(connection, first_email, tenant_id)
    return get_by_id(tenant_id)


def delete(tenant_id: str) -> None:
    """Undo ``create`` when setting the tenant up failed."""
    with _central_session() as connection:
        connection.execute("DELETE FROM tenants WHERE id = ? AND id <> ?", (tenant_id, DEFAULT_TENANT_ID))


def rename(tenant_id: str, name: str, *, unique: bool = True) -> None:
    with _central_session() as connection:
        if unique:
            _require_free_name(connection, name, exclude_id=tenant_id)
        connection.execute("UPDATE tenants SET name = ? WHERE id = ?", (name, tenant_id))


def set_status(tenant_id: str, status: str) -> None:
    with _central_session() as connection:
        connection.execute("UPDATE tenants SET status = ? WHERE id = ?", (status, tenant_id))


def renew_join_code(tenant_id: str) -> None:
    with _central_session() as connection:
        connection.execute("UPDATE tenants SET join_code = ? WHERE id = ?", (_new_join_code(), tenant_id))


def mark_activated(tenant_id: str) -> None:
    """Someone can log in to the tenant now, so it can't be invited to again."""
    with _central_session() as connection:
        connection.execute(
            "UPDATE tenants SET activated_at = ? WHERE id = ? AND activated_at IS NULL", (_now(), tenant_id)
        )


def _insert_login(connection: sqlite3.Connection, email: str, tenant_id: str) -> None:
    try:
        connection.execute(
            "INSERT INTO tenant_logins (email, tenant_id) VALUES (?, ?)", (_email_key(email), tenant_id)
        )
    except sqlite3.IntegrityError:
        raise ValueError("That email is already registered.") from None


def reserve_login(email: str, tenant_id: str) -> None:
    """Raises ValueError if the email already belongs to a tenant, this one included."""
    with _central_session() as connection:
        _insert_login(connection, email, tenant_id)


def release_login(email: str, tenant_id: str) -> None:
    with _central_session() as connection:
        connection.execute(
            "DELETE FROM tenant_logins WHERE email = ? AND tenant_id = ?", (_email_key(email), tenant_id)
        )


def sync_logins(tenant_id: str, emails: Iterable[str]) -> list[str]:
    """Make the tenant's logins match its accounts. Returns the emails that belong
    to another tenant already, which can't log in to this one."""
    wanted = {_email_key(email) for email in emails}
    with _central_session() as connection:
        existing = {
            row["email"]
            for row in connection.execute("SELECT email FROM tenant_logins WHERE tenant_id = ?", (tenant_id,))
        }
        connection.executemany("DELETE FROM tenant_logins WHERE email = ?", [(e,) for e in existing - wanted])
        conflicts = []
        for email in sorted(wanted - existing):
            cursor = connection.execute(
                "INSERT INTO tenant_logins (email, tenant_id) VALUES (?, ?) ON CONFLICT (email) DO NOTHING",
                (email, tenant_id),
            )
            if cursor.rowcount == 0:
                conflicts.append(email)
        return conflicts
