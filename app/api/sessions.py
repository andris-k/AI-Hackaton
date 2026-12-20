"""/inventory-sessions: read inventory sessions and their results."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from fastapi import APIRouter, Depends, Query

from app.api.auth import api_client
from app.api.errors import not_found
from app.api.schemas import (
    Count,
    InventoryResults,
    InventorySession,
    InventorySessionList,
    Ref,
    ResultRow,
    ResultSummary,
    SessionStatus,
)
from app.repositories import inventory_sessions_repository as sessions_repo
from app.services import session_results_service as results_svc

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

    def count(status: str) -> int:
        return sum(1 for row in rows if row["status_key"] == status)

    return InventoryResults(
        session=to_session(inv_session),
        summary=ResultSummary(
            assets=len(rows), matched=count("matched"), missing=count("missing"), extra=count("extra"),
            not_found=count("notfound"), not_counted=count("notcounted"),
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
    )
