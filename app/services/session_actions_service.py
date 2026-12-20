"""What can be done to an inventory session, for the pages and the API alike:
count assets, change the active location (also by scanning a location label),
note unknown codes, start, complete and cancel.

Each function checks the rules, saves and records the audit event, so both
ways of doing it stay the same. ``actor_user_id`` is the signed-in user's id,
or None for an API key (the audit log names the key).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.logging_config import audit
from app.repositories import fixed_assets_repository as assets_repo
from app.repositories import inventory_sessions_repository as repo
from app.repositories import locations_repository as locations_repo
from app.services import inventory_sessions_service as svc

MAX_DELTA = 1000
MAX_QUANTITY = 1_000_000

_STATUS_EVENTS = {"Active": "started", "Completed": "completed", "Cancelled": "cancelled"}
_REASON_REQUIRED = {
    "Completed": "Completion reason is required when completing a session.",
    "Cancelled": "Cancellation reason is required when cancelling a session.",
}


def resolve_asset_code(code: str) -> tuple[str | None, str | None]:
    """(asset id, None), or (None, error result) for a scanned or typed code:
    a full id, a label's QR content, or the first characters of an id."""
    asset_id, prefix = svc.parse_asset_code(code)
    if asset_id:
        return asset_id, None
    if prefix:
        matches = assets_repo.find_ids_by_prefix(prefix)
        if len(matches) == 1:
            return matches[0], None
        return None, "ambiguous" if matches else "asset_not_found"
    return None, "asset_not_found"


def record_count(
    session_id: str, asset_id: str, *, delta: int = 1, set_to: int | None = None, not_found: bool = False
) -> dict[str, Any]:
    """Change an asset's count at the session's active location: add ``delta``,
    or set it to ``set_to``; ``not_found`` records a 0 on purpose. Returns the
    repository's outcome (see ``adjust_inventory_count``)."""
    delta = max(-MAX_DELTA, min(delta, MAX_DELTA))
    if not_found:
        set_to = 0
    if set_to is not None:
        set_to = max(0, min(set_to, MAX_QUANTITY))
        outcome = repo.set_count(session_id, asset_id, set_to, not_found=not_found)
    else:
        outcome = repo.adjust_count(session_id, asset_id, delta)
    if outcome.get("result") in {"counted", "added"}:
        change = {"set_to": set_to} if set_to is not None else {"delta": delta}
        audit(
            "inventory_session.count_changed",
            session_id=session_id,
            asset_id=asset_id,
            name=outcome.get("name"),
            **change,
            **({"not_found": True} if not_found else {}),
            location=outcome.get("location"),
            quantity=outcome.get("quantity"),
            added_to_session=outcome.get("result") == "added",
        )
    return outcome


def change_status(
    inv_session: Mapping[str, Any], target: str, reason: str = "", actor_user_id: int | None = None
) -> str | None:
    """Start (Active), complete or cancel a session. Returns why it can't, or None when done."""
    current = str(inv_session["status"])
    error = svc.transition_error(current, target)
    if error is None and target in _REASON_REQUIRED and not reason.strip():
        error = _REASON_REQUIRED[target]
    if error:
        return error
    repo.update_session(
        session_id=str(inv_session["id"]),
        date_from=str(inv_session["date_from"]),
        date_to=str(inv_session["date_to"]),
        status=target,
        notes=str(inv_session["notes"] or ""),
        completion_reason=reason if target == "Completed" else str(inv_session["completion_reason"] or ""),
        cancellation_reason=reason if target == "Cancelled" else str(inv_session["cancellation_reason"] or ""),
        actor_user_id=actor_user_id,
    )
    fields: dict[str, Any] = {"session_id": inv_session["id"], "from_status": current}
    if target in _REASON_REQUIRED:
        fields["reason"] = reason.strip()
    audit(f"inventory_session.{_STATUS_EVENTS[target]}", **fields)
    return None


def change_active_location(
    inv_session: Mapping[str, Any], location_id: str | None, actor_user_id: int | None = None
) -> str:
    """Make another location active: counts from then on are recorded there. Returns
    ``changed``, ``unchanged``, ``closed`` (not New or Active) or ``location_not_found``."""
    session_id = str(inv_session["id"])
    try:
        result = repo.set_active_location(session_id, location_id, actor_user_id)
    except ValueError:
        return "location_not_found"
    if result == "changed":
        new_location = locations_repo.get_by_id(location_id) if location_id else None
        audit(
            "inventory_session.location_changed",
            session_id=session_id,
            changes={"location": [inv_session["location"], new_location["name"] if new_location else None]},
        )
    return result


def change_location_by_code(
    inv_session: Mapping[str, Any], code: str, actor_user_id: int | None = None
) -> dict[str, Any] | None:
    """When ``code`` is a scanned location label, make that location active, as the
    counter has just walked into it. None for any other code, which is then an asset's.

    Returns ``{"result": ..., "location_id", "location"}`` with result
    ``location_changed`` (also when it already was the active one),
    ``not_active`` or ``location_not_found``.
    """
    location_id = svc.parse_location_code(code)
    if location_id is None:
        return None
    location = locations_repo.get_by_id(location_id)
    outcome: dict[str, Any] = {
        "location_id": location_id, "location": location["name"] if location else None,
    }
    if str(inv_session["status"]) != "Active":
        return {**outcome, "result": "not_active"}
    if location is None:
        return {**outcome, "result": "location_not_found"}
    result = change_active_location(inv_session, location_id, actor_user_id)
    if result in ("changed", "unchanged"):
        return {**outcome, "result": "location_changed"}
    return {**outcome, "result": "location_not_found" if result == "location_not_found" else "not_active"}


def location_message(outcome: Mapping[str, Any]) -> tuple[str, str]:
    """(message, kind) after scanning a location label."""
    result = outcome.get("result")
    if result == "location_changed":
        return f"Now counting at {outcome['location']}.", "success"
    if result == "location_not_found":
        return "This location label is for a location that no longer exists.", "error"
    return "Counting is only possible while the session is Active.", "error"


MAX_CODE_LEN = 200
MAX_NOTE_LEN = 1000


def note_unknown_code(session_id: str, code: str, note: str = "", noted_by: str = "") -> dict[str, Any]:
    """Keep a scanned code that matches no asset, so an admin can follow it up
    after the count. Returns the repository's outcome, or ``invalid_code`` for an
    empty or too long code, or ``known_code`` (with ``asset_id``) for a code that
    does match an asset: count that instead."""
    code = code.strip()
    note = " ".join(note.split())[:MAX_NOTE_LEN]
    if not code or len(code) > MAX_CODE_LEN:
        return {"result": "invalid_code"}
    asset_id, _ = resolve_asset_code(code)
    if asset_id is not None and assets_repo.get_asset_by_id(asset_id) is not None:
        return {"result": "known_code", "asset_id": asset_id}
    if svc.parse_location_code(code):
        return {"result": "known_code"}
    outcome = repo.note_unknown_code(session_id, code, note, noted_by)
    if outcome["result"] == "noted":
        row = outcome["code"]
        audit(
            "inventory_session.unknown_code_noted",
            session_id=session_id, code=code, location=row["location"], times=row["times"],
            **({"note": note} if note else {}),
        )
    return outcome


def remove_unknown_code(session_id: str, code_id: int) -> str:
    """Take back a noted code: ``deleted``, ``not_found`` or ``not_active``."""
    codes = {int(row["id"]): row for row in repo.unknown_codes(session_id)}
    result = repo.delete_unknown_code(session_id, code_id)
    if result == "deleted":
        audit("inventory_session.unknown_code_removed", session_id=session_id, code=codes[code_id]["code"])
    return result
