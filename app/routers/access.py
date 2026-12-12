"""Checks shared by the pages that only administrators may use."""

from __future__ import annotations

import sqlite3

from fastapi.responses import HTMLResponse

from app.services import auth_service
from app.views.pages import render_login_page, render_page


def require_admin(
    session_token: str | None, *, login_message: str, page_title: str, denied_message: str
) -> tuple[sqlite3.Row | None, HTMLResponse | None]:
    """(user, None) for an administrator, otherwise (None, the page to show instead)."""
    user = auth_service.current_user(session_token)
    if user is None:
        return None, render_login_page(login_message)
    if not auth_service.is_admin(user["email"]):
        page = render_page(
            page_title,
            "Not available",
            denied_message,
            '<div class="links"><a href="/dashboard">Back to the dashboard</a></div>',
            current_email=user["email"],
        )
        page.status_code = 403
        return None, page
    return user, None
