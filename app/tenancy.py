"""Which tenant (organization) the current request works for.

Each tenant has its own SQLite file and its own uploads folder, so a query can't
reach another tenant's data, whatever it selects. ``app.db.get_connection`` opens
the file of the active tenant and fails when there is none: code that runs before
a user is known must choose a tenant explicitly with ``use``.

The active tenant is set by ``auth_service`` after it has checked the login
cookie, and cleared at the start of every request.
"""

from __future__ import annotations

import contextvars
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from app import config

# The tenant that owns the database at DATABASE_PATH: everything that existed
# before tenants were introduced. Platform administrators belong to it.
DEFAULT_TENANT_ID = "default"


class NoActiveTenantError(RuntimeError):
    """Tenant data was used before the tenant was known."""


@dataclass(frozen=True)
class Tenant:
    id: str
    name: str
    is_active: bool = True

    @property
    def is_default(self) -> bool:
        return self.id == DEFAULT_TENANT_ID


_active_tenant: contextvars.ContextVar[Tenant | None] = contextvars.ContextVar("active_tenant", default=None)


def current() -> Tenant | None:
    return _active_tenant.get()


def require() -> Tenant:
    tenant = _active_tenant.get()
    if tenant is None:
        raise NoActiveTenantError("No tenant is active.")
    return tenant


def activate(tenant: Tenant | None) -> None:
    """Work for this tenant for the rest of the request (None: no tenant)."""
    _active_tenant.set(tenant)


@contextmanager
def use(tenant: Tenant) -> Iterator[Tenant]:
    """Work for this tenant inside the block."""
    token = _active_tenant.set(tenant)
    try:
        yield tenant
    finally:
        _active_tenant.reset(token)


# ``tenant_id`` below always comes from the tenants table, never from a request.

def database_path(tenant_id: str) -> Path:
    if tenant_id == DEFAULT_TENANT_ID:
        return config.database_path()
    return config.tenants_dir() / f"{tenant_id}.db"


def uploads_dir(tenant_id: str) -> Path:
    if tenant_id == DEFAULT_TENANT_ID:
        return config.uploads_dir()
    return config.uploads_dir() / "tenants" / tenant_id


# --- Tokens --------------------------------------------------------------------
# Login and password reset tokens are stored in the tenant's own database, so the
# token given to the browser says which one to look in. The tenant part proves
# nothing: the rest must match a token stored in that database.

def seal_token(tenant: Tenant, token: str) -> str:
    return f"{tenant.id}.{token}"


def split_token(token: str) -> tuple[str, str]:
    """(tenant id, stored token). Tokens from before tenants have no tenant part."""
    tenant_id, separator, stored = token.partition(".")
    return (tenant_id, stored) if separator else (DEFAULT_TENANT_ID, token)
