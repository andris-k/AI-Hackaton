"""API keys: created by a tenant's administrators, used by other systems to call the API.

A key looks like ``fais_<tenant id>.<secret>``. The tenant part says which
database to look in, like a login token; it proves nothing, the secret must
match a key stored there. Each key works only for its own tenant.
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
from dataclasses import dataclass

from app import tenancy
from app.logging_config import audit
from app.repositories import api_keys_repository as repo
from app.repositories import tenants_repository as tenants_repo
from app.services import fixed_assets_service as assets_service

KEY_PREFIX = "fais_"
ACCESS_LEVELS = repo.ACCESS_LEVELS


@dataclass(frozen=True)
class ApiClient:
    """Who is calling the API: a key of one tenant."""

    tenant: tenancy.Tenant
    key_id: str
    name: str
    access: str

    @property
    def can_write(self) -> bool:
        return self.access == "write"

    @property
    def actor(self) -> str:
        """How the key appears in the audit log."""
        return f'API key "{self.name}"'


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def create_key(name: str, access: str, created_by: str) -> tuple[sqlite3.Row, str]:
    """(the stored key, the full key to show once). Raises ValueError for invalid input."""
    normalized_name = " ".join(name.split())
    if not normalized_name or len(normalized_name) > assets_service.MAX_TEXT_LEN:
        raise ValueError("Name is required and must be 100 characters or less.")
    if access not in ACCESS_LEVELS:
        raise ValueError("Choose read-only or read and write access.")
    secret = secrets.token_urlsafe(32)
    full_key = KEY_PREFIX + tenancy.seal_token(tenancy.require(), secret)
    row = repo.create(normalized_name, access, _hash(secret), full_key[: len(full_key) - len(secret) + 4], created_by)
    audit("api_key.created", api_key_id=row["id"], name=row["name"], access=access)
    return row, full_key


def list_keys() -> list[sqlite3.Row]:
    return repo.list_active()


def revoke_key(key_id: str) -> bool:
    key = repo.get_active(key_id)
    if key is None or not repo.revoke(key_id):
        return False
    audit("api_key.revoked", api_key_id=key_id, name=key["name"])
    return True


def authenticate(full_key: str) -> ApiClient | None:
    """The client of a key, or None for an unknown or revoked key, or a
    suspended tenant. Does not make the tenant active."""
    if not full_key.startswith(KEY_PREFIX):
        return None
    tenant_id, secret = tenancy.split_token(full_key.removeprefix(KEY_PREFIX))
    if not secret:
        return None
    row = tenants_repo.get_by_id(tenant_id)
    if row is None or row["status"] != "active":
        return None
    tenant = tenants_repo.to_tenant(row)
    with tenancy.use(tenant):
        key = repo.find_active_by_hash(_hash(secret))
        if key is None:
            return None
        repo.touch(key["id"])
    return ApiClient(tenant, str(key["id"]), str(key["name"]), str(key["access"]))
