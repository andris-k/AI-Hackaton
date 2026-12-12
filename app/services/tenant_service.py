"""Tenants: setting up their storage, and what platform administrators can do with them.

Platform administrators are the accounts named in ADMIN_EMAIL / ADMIN_EMAILS that
belong to the default tenant. They create, rename and suspend tenants, but have no
access to the data of any tenant other than their own.
"""

from __future__ import annotations

import dataclasses
import logging
import secrets
from collections.abc import Iterator

from app import config, tenancy
from app.logging_config import audit
from app.repositories import auth_repository
from app.repositories import tenants_repository as tenants_repo
from app.services import email_service

MAX_NAME_LEN = 100
INVITATION_HOURS = 7 * 24
SUSPENDED_MESSAGE = "Your organization's access is suspended. Contact the administrator of this service."

_logger = logging.getLogger("app")


def each_tenant() -> Iterator[tenancy.Tenant]:
    """Every tenant in turn, active while the loop body runs. Tenants whose
    database is missing are skipped with an error in the log."""
    for row in tenants_repo.list_all():
        tenant = tenants_repo.to_tenant(row)
        if not tenant.is_default and not tenancy.database_path(tenant.id).exists():
            _logger.error("Tenant database is missing", extra={"tenant_id": tenant.id})
            continue
        with tenancy.use(tenant):
            yield tenant


def initialize_storage() -> None:
    """At startup: create or upgrade every tenant's database."""
    tenants_repo.initialize()
    for tenant in each_tenant():
        auth_repository.initialize_tenant_storage()
        if tenant.is_default:
            auth_repository.ensure_platform_accounts()
        conflicts = tenants_repo.sync_logins(
            tenant.id, [str(user["email"]) for user in auth_repository.list_registered_users()]
        )
        if conflicts:
            _logger.error(
                "Accounts use an email that belongs to another tenant",
                extra={"tenant_id": tenant.id, "accounts": len(conflicts)},
            )


def is_platform_admin(email: str | None) -> bool:
    """For the signed-in user, with their tenant active."""
    tenant = tenancy.current()
    return bool(
        email
        and tenant is not None
        and tenant.is_default
        and email.strip().lower() in config.admin_emails()
        and auth_repository.is_admin(email)
    )


def validate_name(name: str, label: str = "Tenant name") -> tuple[str, str | None]:
    normalized = " ".join(name.split())
    if not normalized or len(normalized) > MAX_NAME_LEN:
        return normalized, f"{label} is required and must be {MAX_NAME_LEN} characters or less."
    return normalized, None


def create_tenant(name: str, admin_email: str, actor: str) -> tuple[tenancy.Tenant, str]:
    """Create a tenant with its first administrator. Returns the tenant and the
    path of the link where that administrator chooses a password. Raises
    ValueError with a message for the user."""
    normalized_name, name_error = validate_name(name)
    if name_error:
        raise ValueError(name_error)
    email = admin_email.strip()
    if "@" not in email or any(character.isspace() for character in email):
        raise ValueError("Enter the email of the tenant's first administrator.")
    if email.lower() in config.admin_emails():
        raise ValueError("Platform administrators can't belong to another tenant. Use a different email.")

    tenant = tenants_repo.to_tenant(tenants_repo.create(normalized_name, email))
    path = tenancy.database_path(tenant.id)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
        with tenancy.use(tenant):
            auth_repository.initialize_tenant_storage()
            # Nobody knows this password: the account is opened with the link.
            user = auth_repository.create_user_account(email, secrets.token_urlsafe(32), is_admin=True)
            audit("tenant.created", actor=actor, name=tenant.name, administrator=email)
            return tenant, _invitation_path(tenant, int(user["id"]))
    except Exception:
        tenants_repo.delete(tenant.id)
        path.unlink(missing_ok=True)
        raise


def _invitation_path(tenant: tenancy.Tenant, user_id: int) -> str:
    token, _ = auth_repository.create_reset_token(user_id, hours=INVITATION_HOURS)
    return f"/reset-password/{tenancy.seal_token(tenant, token)}"


def invite_again(tenant_id: str, actor: str) -> tuple[str, str]:
    """(email, link path) for the first administrator, as long as nobody has used
    the tenant. Later it would be a way into the tenant's data."""
    row = tenants_repo.get_by_id(tenant_id)
    if row is None:
        raise ValueError("Tenant not found.")
    if row["activated_at"]:
        raise ValueError("This tenant is already in use, so it can't be invited again.")
    tenant = tenants_repo.to_tenant(row)
    with tenancy.use(tenant):
        email = auth_repository.admin_emails()[0]
        user = auth_repository.find_user_by_email(email)
        audit("tenant.invited", actor=actor, administrator=email)
        return email, _invitation_path(tenant, int(user["id"]))


def send_invitation(tenant_name: str, email: str, link_path: str) -> bool:
    return email_service.send_tenant_invitation(email, tenant_name, link_path, INVITATION_HOURS // 24)


def rename_tenant(tenant_id: str, name: str, actor: str) -> None:
    row = tenants_repo.get_by_id(tenant_id)
    if row is None:
        raise ValueError("Tenant not found.")
    normalized_name, name_error = validate_name(name)
    if name_error:
        raise ValueError(name_error)
    tenants_repo.rename(tenant_id, normalized_name)
    if row["name"] != normalized_name:
        with tenancy.use(tenants_repo.to_tenant(row)):
            audit("tenant.renamed", actor=actor, changes={"name": [row["name"], normalized_name]})


def rename_own_tenant(name: str) -> None:
    """For the active tenant's administrators. Other tenants may have the same name:
    refusing it would tell that they exist."""
    tenant = tenancy.require()
    normalized_name, name_error = validate_name(name, "Organization name")
    if name_error:
        raise ValueError(name_error)
    if normalized_name == tenant.name:
        return
    tenants_repo.rename(tenant.id, normalized_name, unique=False)
    tenancy.activate(dataclasses.replace(tenant, name=normalized_name))
    audit("tenant.renamed", changes={"name": [tenant.name, normalized_name]})


def set_suspended(tenant_id: str, suspended: bool, actor: str) -> None:
    """Suspending blocks the tenant's logins at once and keeps its data."""
    row = tenants_repo.get_by_id(tenant_id)
    if row is None:
        raise ValueError("Tenant not found.")
    if tenant_id == tenancy.DEFAULT_TENANT_ID:
        raise ValueError("The main tenant can't be suspended.")
    tenants_repo.set_status(tenant_id, "suspended" if suspended else "active")
    with tenancy.use(tenants_repo.to_tenant(row)):
        audit("tenant.suspended" if suspended else "tenant.reactivated", actor=actor)


def join_code() -> str:
    """The active tenant's code for registering accounts."""
    return str(tenants_repo.get_by_id(tenancy.require().id)["join_code"])


def renew_join_link() -> None:
    tenants_repo.renew_join_code(tenancy.require().id)
    audit("tenant.join_link_renewed")
