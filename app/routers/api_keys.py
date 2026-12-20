"""The API keys page: a tenant's administrators create and revoke keys for the public API."""

from __future__ import annotations

import json
import sqlite3

from fastapi import APIRouter, Cookie, Form, Request
from fastapi.responses import HTMLResponse
from markupsafe import Markup

from app import config
from app.api import PREFIX as API_PREFIX
from app.routers.access import require_admin
from app.services import api_keys_service
from app.services import asset_labels_service as labels_svc
from app.views.pages import render_api_keys_page

router = APIRouter()


def _admin(session_token: str | None) -> tuple[sqlite3.Row | None, HTMLResponse | None]:
    return require_admin(
        session_token,
        login_message="Please log in to manage API keys.",
        page_title="API keys",
        denied_message="Only administrators can manage API keys.",
    )


def _api_url(request: Request) -> str:
    base_url = config.app_base_url() or str(request.base_url).rstrip("/")
    return base_url + API_PREFIX


def connect_code(api_url: str, full_key: str) -> str:
    """What a new key's QR code holds, for a phone app to connect without typing:
    {"api_url": ..., "key": ...} as JSON."""
    return json.dumps({"api_url": api_url, "key": full_key}, separators=(",", ":"))


def _page(request: Request, user: sqlite3.Row, **kwargs: object) -> HTMLResponse:
    return render_api_keys_page(
        user["email"], keys=api_keys_service.list_keys(), devices=api_keys_service.list_devices(),
        api_url=_api_url(request), **kwargs,
    )


@router.get("/api-keys", response_class=HTMLResponse)
def api_keys_page(request: Request, session_token: str | None = Cookie(default=None)) -> HTMLResponse:
    user, denied = _admin(session_token)
    return denied or _page(request, user)


@router.post("/api-keys", response_class=HTMLResponse)
def create_api_key(
    request: Request,
    session_token: str | None = Cookie(default=None),
    name: str = Form(default=""),
    access: str = Form(default="read"),
) -> HTMLResponse:
    user, denied = _admin(session_token)
    if denied:
        return denied
    try:
        key, full_key = api_keys_service.create_key(name, access, user["email"])
    except ValueError as error:
        return _page(request, user, form={"name": name, "access": access}, message=str(error), message_kind="error")
    qr = Markup(labels_svc.qr_svg(connect_code(_api_url(request), full_key)))
    response = _page(request, user, new_key={"name": key["name"], "value": full_key, "qr": qr})
    # The page shows the key itself: don't keep it in any cache.
    response.headers["Cache-Control"] = "no-store"
    return response


@router.post("/api-keys/{key_id}/revoke", response_class=HTMLResponse)
def revoke_api_key(request: Request, key_id: str, session_token: str | None = Cookie(default=None)) -> HTMLResponse:
    user, denied = _admin(session_token)
    if denied:
        return denied
    if not api_keys_service.revoke_key(key_id):
        return _page(request, user, message="API key not found or already revoked.", message_kind="error")
    return _page(request, user, message="Revoked. It no longer works.", message_kind="success")
