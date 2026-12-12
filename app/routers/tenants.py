"""Tenants page, for platform administrators only."""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Cookie, Form, Request
from fastapi.responses import HTMLResponse

from app import config
from app.repositories import tenants_repository as tenants_repo
from app.services import auth_service, tenant_service
from app.views.pages import render_edit_tenant_page, render_login_page, render_page, render_tenants_page

router = APIRouter()


def _platform_admin(session_token: str | None) -> tuple[sqlite3.Row | None, HTMLResponse | None]:
    """(user, None), or (None, the page to show instead)."""
    user = auth_service.current_user(session_token)
    if user is None:
        return None, render_login_page("Please log in to manage tenants.")
    if not tenant_service.is_platform_admin(user["email"]):
        page = render_page(
            "AI Hackaton Tenants",
            "Not available",
            "Only platform administrators can manage tenants.",
            '<div class="links"><a href="/dashboard">Back to the dashboard</a></div>',
            current_email=user["email"],
        )
        page.status_code = 403
        return None, page
    return user, None


def _invitation_shown(request: Request, name: str, email: str, path: str) -> dict[str, str] | None:
    """Email the link, or return it for the page when it can't be emailed."""
    if tenant_service.send_invitation(name, email, path):
        return None
    base_url = config.app_base_url() or str(request.base_url).rstrip("/")
    return {"email": email, "link": base_url + path}


@router.get("/tenants", response_class=HTMLResponse)
def tenants_page(session_token: str | None = Cookie(default=None)) -> HTMLResponse:
    user, denied = _platform_admin(session_token)
    return denied or render_tenants_page(user["email"])


@router.post("/tenants", response_class=HTMLResponse)
def create_tenant_route(
    request: Request,
    session_token: str | None = Cookie(default=None),
    name: str = Form(default=""),
    admin_email: str = Form(default=""),
) -> HTMLResponse:
    user, denied = _platform_admin(session_token)
    if denied:
        return denied
    try:
        tenant, path = tenant_service.create_tenant(name, admin_email, user["email"])
    except ValueError as error:
        return render_tenants_page(
            user["email"], form={"name": name, "admin_email": admin_email}, message=str(error), message_kind="error"
        )
    invitation = _invitation_shown(request, tenant.name, admin_email.strip(), path)
    return render_tenants_page(
        user["email"],
        invitation=invitation,
        message=f"{tenant.name} was created."
        + ("" if invitation else f" An invitation was emailed to {admin_email.strip()}."),
        message_kind="success",
    )


@router.post("/tenants/{tenant_id}/invite", response_class=HTMLResponse)
def invite_again_route(
    tenant_id: str, request: Request, session_token: str | None = Cookie(default=None)
) -> HTMLResponse:
    user, denied = _platform_admin(session_token)
    if denied:
        return denied
    try:
        email, path = tenant_service.invite_again(tenant_id, user["email"])
    except ValueError as error:
        return render_tenants_page(user["email"], message=str(error), message_kind="error")
    invitation = _invitation_shown(request, str(tenants_repo.get_by_id(tenant_id)["name"]), email, path)
    return render_tenants_page(
        user["email"],
        invitation=invitation,
        message="A new invitation link was created." if invitation else f"A new invitation was emailed to {email}.",
        message_kind="success",
    )


@router.post("/tenants/{tenant_id}/status", response_class=HTMLResponse)
def set_tenant_status_route(
    tenant_id: str, session_token: str | None = Cookie(default=None), suspend: str = Form(default="")
) -> HTMLResponse:
    user, denied = _platform_admin(session_token)
    if denied:
        return denied
    try:
        tenant_service.set_suspended(tenant_id, suspend == "1", user["email"])
    except ValueError as error:
        return render_tenants_page(user["email"], message=str(error), message_kind="error")
    return render_tenants_page(
        user["email"],
        message="Tenant suspended. Its users can't log in." if suspend == "1" else "Tenant reactivated.",
        message_kind="success",
    )


@router.get("/tenants/{tenant_id}/edit", response_class=HTMLResponse)
def edit_tenant_page(tenant_id: str, session_token: str | None = Cookie(default=None)) -> HTMLResponse:
    user, denied = _platform_admin(session_token)
    if denied:
        return denied
    tenant = tenants_repo.get_by_id(tenant_id)
    if tenant is None:
        return render_tenants_page(user["email"], message="Tenant not found.", message_kind="error")
    return render_edit_tenant_page(user["email"], tenant)


@router.post("/tenants/{tenant_id}/edit", response_class=HTMLResponse)
def edit_tenant_route(
    tenant_id: str, session_token: str | None = Cookie(default=None), name: str = Form(default="")
) -> HTMLResponse:
    user, denied = _platform_admin(session_token)
    if denied:
        return denied
    tenant = tenants_repo.get_by_id(tenant_id)
    if tenant is None:
        return render_tenants_page(user["email"], message="Tenant not found.", message_kind="error")
    try:
        tenant_service.rename_tenant(tenant_id, name, user["email"])
    except ValueError as error:
        return render_edit_tenant_page(user["email"], tenant, message=str(error), message_kind="error")
    return render_tenants_page(user["email"], message="Tenant renamed.", message_kind="success")
