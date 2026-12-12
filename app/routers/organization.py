"""Organization settings: what a tenant's own administrators can change about it."""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Cookie, Form, Request
from fastapi.responses import HTMLResponse

from app import config
from app.routers.access import require_admin
from app.services import tenant_service
from app.views.pages import render_organization_page

router = APIRouter()


def _admin(session_token: str | None) -> tuple[sqlite3.Row | None, HTMLResponse | None]:
    return require_admin(
        session_token,
        login_message="Please log in to manage your organization.",
        page_title="AI Hackaton Organization",
        denied_message="Only administrators can change the organization's settings.",
    )


def _page(request: Request, user: sqlite3.Row, **kwargs: object) -> HTMLResponse:
    base_url = config.app_base_url() or str(request.base_url).rstrip("/")
    return render_organization_page(
        user["email"], join_link=f"{base_url}/join/{tenant_service.join_code()}", **kwargs
    )


@router.get("/organization", response_class=HTMLResponse)
def organization_page(request: Request, session_token: str | None = Cookie(default=None)) -> HTMLResponse:
    user, denied = _admin(session_token)
    return denied or _page(request, user)


@router.post("/organization", response_class=HTMLResponse)
def rename_organization(
    request: Request, session_token: str | None = Cookie(default=None), name: str = Form(default="")
) -> HTMLResponse:
    user, denied = _admin(session_token)
    if denied:
        return denied
    try:
        tenant_service.rename_own_tenant(name)
    except ValueError as error:
        return _page(request, user, name=name, message=str(error), message_kind="error")
    return _page(request, user, message="Organization renamed.", message_kind="success")


@router.post("/organization/join-link", response_class=HTMLResponse)
def renew_join_link(request: Request, session_token: str | None = Cookie(default=None)) -> HTMLResponse:
    user, denied = _admin(session_token)
    if denied:
        return denied
    tenant_service.renew_join_link()
    return _page(
        request, user, message="New join link created. The old one no longer works.", message_kind="success"
    )
