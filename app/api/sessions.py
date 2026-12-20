"""/inventory-sessions: read inventory sessions and their results, count assets (and switch
location by its label), note unknown codes, and start, complete or cancel a session."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from fastapi import APIRouter, Depends, Query, Response

from app.api.auth import api_client, writer
from app.api.errors import ApiError, not_found
from app.api.schemas import (
    ActiveLocationIn,
    Count,
    CountIn,
    CountResult,
    InventoryResults,
    InventorySession,
    InventorySessionList,
    Ref,
    ReasonIn,
    ResultRow,
    ResultSummary,
    SessionAsset,
    SessionAssets,
    SessionStatus,
    UnknownCode,
    UnknownCodeIn,
    UnknownCodeList,
)
from app.repositories import inventory_sessions_repository as sessions_repo
from app.services import counting_workspace_service as workspace
from app.services import inventory_sessions_service
from app.services import session_actions_service as actions
from app.services import session_results_service as results_svc
from app.services.api_keys_service import ApiClient

router = APIRouter(prefix="/inventory-sessions", tags=["Inventory sessions"], dependencies=[Depends(api_client)])


def to_session(row: Mapping[str, Any]) -> InventorySession:
    person_id = row["responsible_person_id"]
    return InventorySession(
        id=row["id"],
        date_from=row["date_from"],
        date_to=row["date_to"],
        status=row["status"],
        responsible_person=Ref(id=person_id, name=row["responsible_person"] or "") if person_id else None,
        location=Ref(id=row["location_id"], name=row["location"] or "") if row["location_id"] else None,
        notes=row["notes"] or "",
        assets_count=row["linked_assets_count"],
        created_at=row["created_at"],
        started_at=row["started_at"],
        completed_at=row["completed_at"],
        cancelled_at=row["cancelled_at"],
    )


def _session(session_id: str) -> Mapping[str, Any]:
    row = sessions_repo.get_session_by_id(session_id)
    if row is None:
        raise not_found("Inventory session")
    return row


@router.get("", response_model=InventorySessionList, summary="List inventory sessions")
def list_sessions(
    status: SessionStatus | None = Query(default=None),
    date_from: str | None = Query(default=None, description="Sessions starting on or after this date, YYYY-MM-DD."),
    date_to: str | None = Query(default=None, description="Sessions ending on or before this date, YYYY-MM-DD."),
) -> InventorySessionList:
    """Newest first."""
    rows = sessions_repo.list_sessions(status=status, date_from=date_from, date_to=date_to)
    return InventorySessionList(items=[to_session(row) for row in rows])


@router.get("/{session_id}", response_model=InventorySession, summary="Get an inventory session")
def get_session(session_id: str) -> InventorySession:
    return to_session(_session(session_id))


@router.get("/{session_id}/results", response_model=InventoryResults, summary="Get the results of a session")
def get_results(session_id: str) -> InventoryResults:
    """One row per asset in the session, with what was expected and what was
    counted where. For a session still being counted, the results so far."""
    inv_session = _session(session_id)
    rows = results_svc.result_rows(inv_session)
    unknown = [to_unknown_code(row) for row in sessions_repo.unknown_codes(session_id)]

    def count(status: str) -> int:
        return sum(1 for row in rows if row["status_key"] == status)

    return InventoryResults(
        session=to_session(inv_session),
        summary=ResultSummary(
            assets=len(rows), matched=count("matched"), missing=count("missing"), extra=count("extra"),
            not_found=count("notfound"), not_counted=count("notcounted"), unknown_codes=len(unknown),
        ),
        items=[
            ResultRow(
                asset_id=row["id"],
                name=row["name"],
                category=row["category"],
                registered_location=row["register_location"] or None,
                status=row["status_key"],
                expected=row["expected"],
                counted=row["total"],
                difference=row["difference"],
                unit_value=row["unit_value"],
                difference_value=row["difference_value"],
                counts=[
                    Count(location=Ref(id=location_id, name=location or "") if location_id else None, quantity=quantity)
                    for location_id, location, quantity in row["counts"]
                ],
                asset_deleted=row["deleted"],
            )
            for row in rows
        ],
        unknown_codes=unknown,
    )


# ---------------------------------------------------------------------------
# Counting
# ---------------------------------------------------------------------------

# Count outcomes that are not a count: (status, error code). Messages come from the counting page's.
_COUNT_ERRORS = {
    "session_not_found": (404, "not_found"),
    "not_active": (409, "session_not_active"),
    "asset_not_found": (422, "asset_not_found"),
    "ambiguous": (422, "ambiguous_code"),
    "asset_deleted": (409, "asset_deleted"),
    "not_linked": (409, "not_in_session"),
    "not_counted_here": (409, "nothing_counted_here"),
}
_CLOSED = "Only possible while the session is New or Active."


def to_session_asset(row: Mapping[str, Any]) -> SessionAsset:
    status = "notcounted" if row["status_key"] == "todo" else row["status_key"]
    location_id = row["register_location_id"]
    return SessionAsset(
        asset_id=row["id"],
        name=row["name"],
        category=row["category"],
        registered_location=Ref(id=location_id, name=row["register_location"]) if location_id else None,
        registered_here=row["at_location"],
        status=status,
        expected=row["expected"],
        counted=row["total"],
        counted_here=row["here"],
        counts=[
            Count(location=Ref(id=location_id, name=location or "") if location_id else None, quantity=quantity)
            for location_id, location, quantity in row["counts"]
        ],
        asset_deleted=row["deleted"],
    )


@router.get("/{session_id}/assets", response_model=SessionAssets, summary="Get the assets to count")
def get_session_assets(session_id: str) -> SessionAssets:
    """Every asset in the session with what is expected and what was counted, at the
    active location and everywhere. What a scanner app shows while counting."""
    inv_session = _session(session_id)
    rows = workspace.build_rows(inv_session)
    return SessionAssets(session=to_session(inv_session), items=[to_session_asset(row) for row in rows])


@router.post("/{session_id}/counts", response_model=CountResult, summary="Count an asset")
def count_asset(session_id: str, body: CountIn, client: ApiClient = Depends(writer)) -> CountResult:
    """Record a count at the session's active location, like scanning a label on the
    counting page. The session must be Active. An asset that is not in the session
    yet is added to it, also when it is registered somewhere else."""
    modes = sum((body.delta is not None, body.quantity is not None, body.not_found))
    if modes > 1:
        raise ApiError(422, "invalid_request", "Send only one of delta, quantity and not_found.")
    if body.delta == 0:
        raise ApiError(422, "invalid_request", "delta may not be 0.", [{"field": "delta", "message": "May not be 0."}])
    inv_session = _session(session_id)

    location_outcome = actions.change_location_by_code(inv_session, body.code, client.user_id)
    if location_outcome is not None:
        message, _ = actions.location_message(location_outcome)
        if location_outcome["result"] == "not_active":
            raise ApiError(409, "session_not_active", message)
        if location_outcome["result"] == "location_not_found":
            raise ApiError(422, "location_not_found", message, [{"field": "code", "message": message}])
        return CountResult(
            result="location_changed", found_elsewhere=False, message=message, asset=None,
            location=Ref(id=location_outcome["location_id"], name=location_outcome["location"]),
        )

    asset_id, error_result = actions.resolve_asset_code(body.code)
    if asset_id is None:
        outcome: dict[str, Any] = {"result": error_result}
    else:
        outcome = actions.record_count(
            session_id, asset_id, delta=body.delta if body.delta is not None else 1,
            set_to=body.quantity, not_found=body.not_found,
        )
    result = outcome.get("result")
    message, _ = inventory_sessions_service.count_message(outcome)
    if result not in ("counted", "added"):
        status, code = _COUNT_ERRORS.get(str(result), (422, "asset_not_found"))
        details = [{"field": "code", "message": message}] if code in ("asset_not_found", "ambiguous_code") else None
        raise ApiError(status, code, message, details)

    row = next(r for r in workspace.build_rows(_session(session_id)) if r["id"] == asset_id)
    return CountResult(
        result=result, found_elsewhere=bool(outcome.get("other_location")),
        message=message, asset=to_session_asset(row),
    )


@router.put("/{session_id}/active-location", response_model=InventorySession,
            summary="Change the active location")
def set_active_location(session_id: str, body: ActiveLocationIn, client: ApiClient = Depends(writer)) -> InventorySession:
    """Counts from now on are recorded at this location. Each change is kept in the
    session's location history. Possible while the session is New or Active."""
    inv_session = _session(session_id)
    result = actions.change_active_location(inv_session, body.location_id, client.user_id)
    if result == "location_not_found":
        raise ApiError(422, "invalid_request", "Location not found.",
                       [{"field": "location_id", "message": "Location not found."}])
    if result == "closed":
        raise ApiError(409, "session_closed", _CLOSED)
    if result == "session_not_found":
        raise not_found("Inventory session")
    return to_session(_session(session_id))


def _change_status(client: ApiClient, session_id: str, target: str, reason: str = "") -> InventorySession:
    error = actions.change_status(_session(session_id), target, reason, client.user_id)
    if error:
        raise ApiError(409, "invalid_transition", error)
    return to_session(_session(session_id))


@router.post("/{session_id}/start", response_model=InventorySession, summary="Start a session")
def start_session(session_id: str, client: ApiClient = Depends(writer)) -> InventorySession:
    """New → Active. Saves each asset's current quantity as its expected quantity, and counting can begin."""
    return _change_status(client, session_id, "Active")


@router.post("/{session_id}/complete", response_model=InventorySession, summary="Complete a session")
def complete_session(session_id: str, body: ReasonIn, client: ApiClient = Depends(writer)) -> InventorySession:
    """Active → Completed, with a reason. The counts are final; assets never counted show as
    `notcounted` in the results. Asset quantities in the register are not changed."""
    return _change_status(client, session_id, "Completed", body.reason)


@router.post("/{session_id}/cancel", response_model=InventorySession, summary="Cancel a session")
def cancel_session(session_id: str, body: ReasonIn, client: ApiClient = Depends(writer)) -> InventorySession:
    """New or Active → Cancelled, with a reason."""
    return _change_status(client, session_id, "Cancelled", body.reason)


# ---------------------------------------------------------------------------
# Unknown codes
# ---------------------------------------------------------------------------

def to_unknown_code(row: Mapping[str, Any]) -> UnknownCode:
    location_id = row["location_id"]
    return UnknownCode(
        id=row["id"],
        code=row["code"],
        location=Ref(id=location_id, name=row["location"] or "") if location_id else None,
        times=row["times"],
        note=row["note"],
        noted_by=row["noted_by"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


@router.get("/{session_id}/unknown-codes", response_model=UnknownCodeList, summary="List unknown codes")
def list_unknown_codes(session_id: str) -> UnknownCodeList:
    """Codes scanned during the session that matched no asset."""
    _session(session_id)
    return UnknownCodeList(items=[to_unknown_code(row) for row in sessions_repo.unknown_codes(session_id)])


@router.post("/{session_id}/unknown-codes", response_model=UnknownCode, status_code=201,
             summary="Note an unknown code")
def note_unknown_code(session_id: str, body: UnknownCodeIn, client: ApiClient = Depends(writer)) -> UnknownCode:
    """Keep a code that matched no asset (POST /counts answered `asset_not_found`), at the
    active location, for an admin to follow up after the count: an asset missing from the
    register, or a misprinted label. Noting the same code at the same location again
    counts up `times`. The session must be Active. The counts and the register don't change."""
    _session(session_id)
    outcome = actions.note_unknown_code(session_id, body.code, body.note, client.actor)
    result = outcome["result"]
    if result == "invalid_code":
        raise ApiError(422, "invalid_request", "Code is required.", [{"field": "code", "message": "Code is required."}])
    if result == "known_code":
        details: list[dict[str, Any]] = [{"field": "code", "message": "Count it with POST /counts."}]
        if outcome.get("asset_id"):
            details[0]["existing_id"] = str(outcome["asset_id"])
        raise ApiError(409, "known_code", "This code matches an asset or a location, so it isn't unknown.", details)
    if result == "not_active":
        raise ApiError(409, "session_not_active", inventory_sessions_service.count_message({"result": "not_active"})[0])
    if result == "session_not_found":
        raise not_found("Inventory session")
    return to_unknown_code(outcome["code"])


@router.delete("/{session_id}/unknown-codes/{code_id}", status_code=204, summary="Remove an unknown code",
               dependencies=[Depends(writer)])
def remove_unknown_code(session_id: str, code_id: int) -> Response:
    """Take back a code noted by mistake. The session must be Active."""
    _session(session_id)
    result = actions.remove_unknown_code(session_id, code_id)
    if result == "not_active":
        raise ApiError(409, "session_not_active", inventory_sessions_service.count_message({"result": "not_active"})[0])
    if result == "not_found":
        raise not_found("Unknown code")
    return Response(status_code=204)
