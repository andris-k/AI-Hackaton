from __future__ import annotations

from fastapi import APIRouter, Cookie, Form
from fastapi.responses import HTMLResponse

from app.logging_config import audit
from app.repositories import responsible_persons_repository as persons_repo
from app.services import auth_service
from app.services import fixed_assets_service as assets_service
from app.views.pages import (
    render_edit_responsible_person_page,
    render_responsible_persons_page,
    render_login_page,
    render_page,
)

router = APIRouter()
_LOGIN_MESSAGE = "Please log in to manage responsible persons."


def _not_found(current_email: str) -> HTMLResponse:
    return render_page(
        "AI Hackaton Edit Responsible Person",
        "Responsible Person Not Found",
        "The requested responsible person does not exist.",
        '<div class="links"><a href="/responsible-persons">Back to responsible persons</a></div>',
        message="Responsible person not found.",
        message_kind="error",
        current_email=current_email,
        active_nav="responsible-persons",
    )


@router.get("/responsible-persons", response_class=HTMLResponse)
def responsible_persons_page(session_token: str | None = Cookie(default=None)) -> HTMLResponse:
    user = auth_service.current_user(session_token)
    if user is None:
        return render_login_page(_LOGIN_MESSAGE)
    return render_responsible_persons_page(user["email"])


@router.post("/responsible-persons", response_class=HTMLResponse)
def create_responsible_person_route(
    session_token: str | None = Cookie(default=None),
    name: str = Form(...),
) -> HTMLResponse:
    user = auth_service.current_user(session_token)
    if user is None:
        return render_login_page(_LOGIN_MESSAGE)

    normalized_name, name_error = assets_service.validate_responsible_person_name(name)
    if name_error:
        return render_responsible_persons_page(user["email"], message=name_error, message_kind="error")
    try:
        created = persons_repo.create(normalized_name)
    except ValueError as error:
        return render_responsible_persons_page(user["email"], message=str(error), message_kind="error")

    audit("responsible_person.created", responsible_person_id=created["id"], name=created["name"])
    return render_responsible_persons_page(user["email"], message="Responsible person created successfully.", message_kind="success")


@router.get("/responsible-persons/{person_id}/edit", response_class=HTMLResponse)
def edit_responsible_person_page(
    person_id: str,
    session_token: str | None = Cookie(default=None),
) -> HTMLResponse:
    user = auth_service.current_user(session_token)
    if user is None:
        return render_login_page(_LOGIN_MESSAGE)
    person = persons_repo.get_by_id(person_id)
    if person is None:
        return _not_found(user["email"])
    return render_edit_responsible_person_page(user["email"], person)


@router.post("/responsible-persons/{person_id}/edit", response_class=HTMLResponse)
def edit_responsible_person_route(
    person_id: str,
    session_token: str | None = Cookie(default=None),
    name: str = Form(...),
) -> HTMLResponse:
    user = auth_service.current_user(session_token)
    if user is None:
        return render_login_page(_LOGIN_MESSAGE)
    person = persons_repo.get_by_id(person_id)
    if person is None:
        return _not_found(user["email"])

    normalized_name, name_error = assets_service.validate_responsible_person_name(name)
    if name_error:
        return render_edit_responsible_person_page(user["email"], person, message=name_error, message_kind="error")
    try:
        updated = persons_repo.update(person_id, normalized_name)
    except ValueError as error:
        return render_edit_responsible_person_page(user["email"], person, message=str(error), message_kind="error")
    if updated is None:
        return _not_found(user["email"])

    if person["name"] != updated["name"]:
        audit("responsible_person.renamed", responsible_person_id=person_id, changes={"name": [person["name"], updated["name"]]})
    return render_edit_responsible_person_page(
        user["email"], updated, message="Responsible person updated successfully.", message_kind="success"
    )


@router.post("/responsible-persons/{person_id}/delete", response_class=HTMLResponse)
def delete_responsible_person_route(
    person_id: str,
    session_token: str | None = Cookie(default=None),
) -> HTMLResponse:
    user = auth_service.current_user(session_token)
    if user is None:
        return render_login_page(_LOGIN_MESSAGE)

    person = persons_repo.get_by_id(person_id)
    if person is None:
        return render_responsible_persons_page(
            user["email"], message="Responsible person not found or already deleted.", message_kind="error"
        )
    if not persons_repo.delete(person_id):
        return render_responsible_persons_page(
            user["email"],
            message=(
                "Cannot delete a responsible person while they have fixed assets or a new or active inventory "
                "session. Assign those to someone else first."
            ),
            message_kind="error",
        )

    audit("responsible_person.deleted", responsible_person_id=person_id, name=person["name"])
    return render_responsible_persons_page(user["email"], message="Responsible person deleted successfully.", message_kind="success")
