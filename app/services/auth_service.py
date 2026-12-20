from __future__ import annotations

import sqlite3

from app import config, tenancy
from app.logging_config import audit, set_request_user
from app.repositories import auth_repository
from app.repositories import tenants_repository as tenants_repo
from app.services import email_service, tenant_service

PENDING_LOGIN_MESSAGE = (
    "Your account is waiting for an administrator's approval. You can log in once it has been approved."
)
DEACTIVATED_LOGIN_MESSAGE = "Your account has been deactivated. Contact your organization's administrator."


def initialize_defaults() -> None:
    tenant_service.initialize_storage()


def _active_tenant_of_token(token: str | None) -> tuple[tenancy.Tenant | None, str]:
    """(tenant, token stored in its database). None for an unknown or suspended tenant."""
    tenant_id, stored_token = tenancy.split_token(token or "")
    row = tenants_repo.get_by_id(tenant_id) if stored_token else None
    if row is None or row["status"] != "active":
        return None, stored_token
    return tenants_repo.to_tenant(row), stored_token


def current_user(session_token: str | None) -> sqlite3.Row | None:
    """The signed-in user. Makes their tenant the active one for the rest of the
    request; without a valid login no tenant is active, so no data can be read."""
    tenancy.activate(None)
    tenant, stored_token = _active_tenant_of_token(session_token)
    if tenant is None:
        return None
    with tenancy.use(tenant):
        user = auth_repository.find_user_by_session_token(stored_token)
    if user is not None:
        tenancy.activate(tenant)
        set_request_user(user["id"], user["email"])
    return user


def _start_session(tenant: tenancy.Tenant, user: sqlite3.Row) -> str:
    """Log the user in: their tenant becomes active. Returns the token for the cookie."""
    tenancy.activate(tenant)
    session_token, _ = auth_repository.create_user_session(user["id"])
    set_request_user(user["id"], user["email"])
    return tenancy.seal_token(tenant, session_token)


def check_credentials(
    email: str, password: str
) -> tuple[tenancy.Tenant | None, sqlite3.Row | None, str | None]:
    """(tenant, user, None) when the user may sign in, else (None, None, why not).
    Failures are audited. Used by the login page and by the API's device sign-in."""
    if not email or not password:
        return None, None, "Both email and password are required."

    row = tenants_repo.find_by_email(email)
    if row is None:
        audit("auth.login_failed", actor=email, reason="unknown email")
        return None, None, "Invalid email or password."

    tenant = tenants_repo.to_tenant(row)
    with tenancy.use(tenant):
        user = auth_repository.find_user_by_email(email)
        if user is None or not auth_repository.verify_user_password(password, user["password_hash"]):
            audit("auth.login_failed", actor=email, reason="unknown email" if user is None else "wrong password")
            return None, None, "Invalid email or password."
        # Only said after the password is checked, so the form doesn't reveal who has registered.
        if not tenant.is_active:
            audit("auth.login_failed", actor=email, reason="tenant suspended", user_id=user["id"])
            return None, None, tenant_service.SUSPENDED_MESSAGE
        if user["status"] != "active":
            audit("auth.login_failed", actor=email, reason="waiting for approval", user_id=user["id"])
            return None, None, PENDING_LOGIN_MESSAGE
        if user["deactivated_at"]:
            audit("auth.login_failed", actor=email, reason="deactivated", user_id=user["id"])
            return None, None, DEACTIVATED_LOGIN_MESSAGE
    return tenant, user, None


def login_user(email: str, password: str) -> tuple[sqlite3.Row | None, str | None, str | None]:
    tenant, user, error = check_credentials(email, password)
    if error:
        return None, None, error
    session_token = _start_session(tenant, user)
    audit("auth.login", user_id=user["id"])
    return user, session_token, None


def tenant_to_join(join_code: str) -> tenancy.Tenant | None:
    row = tenants_repo.find_by_join_code(join_code) if join_code.strip() else None
    return tenants_repo.to_tenant(row) if row is not None and row["status"] == "active" else None


def register_user(
    email: str,
    password: str,
    confirm_password: str,
    join_code: str = "",
) -> tuple[sqlite3.Row | None, str | None, str | None]:
    """Register an account with the tenant the join code belongs to."""
    if not email or not password or not confirm_password:
        return None, None, "All fields are required."

    if password != confirm_password:
        return None, None, "Passwords do not match."

    # Accounts named in ADMIN_EMAIL / ADMIN_EMAILS are trusted, so a new
    # installation can always get its first admin in. They belong to the default
    # tenant, whatever the join code. Everyone else waits for approval.
    is_configured_admin = email.strip().lower() in config.admin_emails()
    if is_configured_admin:
        tenant = tenants_repo.to_tenant(tenants_repo.get_by_id(tenancy.DEFAULT_TENANT_ID))
    else:
        tenant = tenant_to_join(join_code)
    if tenant is None:
        return None, None, (
            "That join link is not valid. Ask your administrator for a new one."
            if join_code.strip()
            else "Enter the join code of your organization. Your administrator can give you a link with it."
        )

    try:
        tenants_repo.reserve_login(email, tenant.id)
    except ValueError as error:
        return None, None, str(error)
    try:
        with tenancy.use(tenant):
            user = auth_repository.create_user_account(
                email, password, status="active" if is_configured_admin else "pending", is_admin=is_configured_admin
            )
    except Exception:
        tenants_repo.release_login(email, tenant.id)
        raise

    if is_configured_admin:
        session_token = _start_session(tenant, user)
        audit("auth.registered", user_id=user["id"], status="active")
        return user, session_token, None

    with tenancy.use(tenant):
        audit("auth.registered", actor=user["email"], user_id=user["id"], status="pending")
        email_service.send_new_account_notice(auth_repository.admin_emails(), user["email"])
    return user, None, None


def approve_account(admin: sqlite3.Row, user_id: int) -> str | None:
    """Returns an error message, or None when the account was approved."""
    user = auth_repository.find_user_by_id(user_id)
    if user is None or not auth_repository.approve(user_id, int(admin["id"])):
        return "That account is not waiting for approval."
    audit("auth.account_approved", user_id=user_id, email=user["email"])
    return None


def reject_account(user_id: int) -> str | None:
    rejected = auth_repository.reject(user_id)
    if rejected is None:
        return "That account is not waiting for approval."
    tenants_repo.release_login(rejected["email"], tenancy.require().id)
    audit("auth.account_rejected", user_id=user_id, email=rejected["email"])
    return None


def set_admin_rights(admin: sqlite3.Row, user_id: int, make_admin: bool) -> str | None:
    if int(admin["id"]) == user_id:
        return "You can't change your own administrator rights. Ask another administrator."
    user = auth_repository.find_user_by_id(user_id)
    try:
        changed = auth_repository.set_admin(user_id, make_admin)
    except ValueError as error:
        return str(error)
    if user is None or not changed:
        return "That account does not exist or is not active."
    if bool(user["is_admin"]) != make_admin:
        audit("auth.admin_granted" if make_admin else "auth.admin_revoked", user_id=user_id, email=user["email"])
    return None


def deactivate_account(admin: sqlite3.Row, user_id: int) -> str | None:
    """Returns an error message, or None when the account was deactivated."""
    if int(admin["id"]) == user_id:
        return "You can't deactivate your own account. Ask another administrator."
    user = auth_repository.find_user_by_id(user_id)
    if user is not None and tenancy.require().is_default and user["email"].strip().lower() in config.admin_emails():
        return (
            "This account is named in ADMIN_EMAIL / ADMIN_EMAILS, so a restart would activate it again. "
            "Remove it from that setting first."
        )
    try:
        deactivated = auth_repository.deactivate(user_id)
    except ValueError as error:
        return str(error)
    if not deactivated:
        return "That account does not exist or is not active."
    audit("auth.account_deactivated", user_id=user_id, email=user["email"])
    return None


def reactivate_account(user_id: int) -> str | None:
    user = auth_repository.find_user_by_id(user_id)
    if user is None or not auth_repository.reactivate(user_id):
        return "That account is not deactivated."
    audit("auth.account_reactivated", user_id=user_id, email=user["email"])
    return None


def is_admin(email: str | None) -> bool:
    return auth_repository.is_admin(email)


def pending_account_count() -> int:
    return auth_repository.pending_count()


def create_password_reset_link(email: str) -> tuple[str | None, str | None]:
    if not email:
        return None, "Email is required."

    row = tenants_repo.find_by_email(email)
    if row is None or row["status"] != "active":
        audit("auth.password_reset_requested", actor=email, account_exists=row is not None)
        return None, None

    tenant = tenants_repo.to_tenant(row)
    with tenancy.use(tenant):
        user = auth_repository.find_user_by_email(email)
        if user is None or user["deactivated_at"]:
            audit("auth.password_reset_requested", actor=email, account_exists=user is not None)
            return None, None
        token, _ = auth_repository.create_reset_token(user["id"])
        audit("auth.password_reset_requested", actor=email, account_exists=True, user_id=user["id"])
    return tenancy.seal_token(tenant, token), None


def is_reset_token_valid(token: str) -> bool:
    tenant, stored_token = _active_tenant_of_token(token)
    if tenant is None:
        return False
    with tenancy.use(tenant):
        return auth_repository.find_reset_token(stored_token) is not None


def reset_password(
    token: str,
    password: str,
    confirm_password: str,
) -> tuple[sqlite3.Row | None, str | None, bool]:
    """(user, error, whether the link itself is invalid)."""
    if not is_reset_token_valid(token):
        return None, "That reset link cannot be used.", True

    if not password or not confirm_password:
        return None, "Both password fields are required.", False

    if password != confirm_password:
        return None, "Passwords do not match.", False

    tenant, stored_token = _active_tenant_of_token(token)
    with tenancy.use(tenant):
        user_id = auth_repository.find_reset_token(stored_token)["user_id"]
        auth_repository.update_password(user_id, password)
        auth_repository.delete_all_user_sessions(user_id)
        # All of them: an older link must not change the password again.
        auth_repository.expire_reset_tokens(user_id)
        user = auth_repository.find_user_by_id(user_id)
        audit("auth.password_reset_completed", actor=user["email"] if user else None, user_id=user_id)
    if user is None:
        return None, "Password updated, but the account could not be reloaded.", False

    tenants_repo.mark_activated(tenant.id)
    return user, None, False


def login_after_reset(token: str, user: sqlite3.Row) -> str:
    """Log in the user whose password was just set with this link."""
    tenant, _ = _active_tenant_of_token(token)
    return _start_session(tenant, user)


def logout_user(session_token: str | None) -> None:
    user = current_user(session_token)
    if user is not None:
        auth_repository.delete_user_session(tenancy.split_token(session_token)[1])
        audit("auth.logout", actor=user["email"], user_id=user["id"])
    tenancy.activate(None)


def list_users(email_filter: str = "") -> list[sqlite3.Row]:
    return auth_repository.list_registered_users(email_filter)
