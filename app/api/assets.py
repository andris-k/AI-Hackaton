"""/fixed-assets: list, read, create, update and delete fixed assets, one at a time or in bulk."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Query, Response

from app.api.auth import api_client, writer
from app.api.errors import ApiError, not_found
from app.api.schemas import (
    BulkResult,
    BulkUpsert,
    FixedAsset,
    FixedAssetCreate,
    FixedAssetPage,
    FixedAssetUpdate,
    Ref,
)
from app.api.sync import CHANGED_SINCE, INCLUDE_DELETED, changed_since_text
from app.logging_config import audit, audit_many, diff_fields
from app.repositories import fixed_assets_repository as assets_repo
from app.repositories import locations_repository as locations_repo
from app.repositories import responsible_persons_repository as persons_repo
from app.repositories.fixed_assets_repository import DuplicateExternalIdError
from app.services import fixed_assets_service as assets_service

router = APIRouter(prefix="/fixed-assets", tags=["Fixed assets"], dependencies=[Depends(api_client)])

MAX_PAGE_SIZE = 500
_REFERENCE_FIELDS = {"Category": "category_id", "Location": "location_id", "Responsible": "responsible_person_id"}


def to_asset(row: Mapping[str, Any]) -> FixedAsset:
    return FixedAsset(
        id=row["id"],
        name=row["name"],
        category=Ref(id=row["category_id"], name=row["category"]),
        location=Ref(id=row["location_id"], name=row["location"]) if row["location_id"] else None,
        responsible_person=Ref(id=row["responsible_person_id"] or "", name=row["responsible_person"] or ""),
        quantity=row["quantity"],
        initial_value=row["initial_value"],
        registration_date=row["registration_date"],
        external_id=row["external_id"],
        deleted=row["deleted_at"] is not None,
        updated_at=row["updated_at"],
    )


def _active_asset(fixed_asset_id: str) -> Mapping[str, Any]:
    row = assets_repo.get_asset_by_id(fixed_asset_id)
    if row is None or row["deleted_at"] is not None:
        raise not_found("Fixed asset")
    return row


def _invalid(details: list[dict[str, Any]]) -> ApiError:
    message = details[0]["message"] if len(details) == 1 else "The request is not valid."
    return ApiError(422, "invalid_request", message, details)


def _external_id_taken(error: DuplicateExternalIdError, field: str = "external_id") -> ApiError:
    return ApiError(409, "external_id_taken", str(error),
                    [{"field": field, "message": str(error), "existing_id": error.existing_id}])


def _reference_field(error: ValueError) -> str | None:
    """The field that holds the id the repository could not find ("Category not found." etc.)."""
    return next((field for prefix, field in _REFERENCE_FIELDS.items() if str(error).startswith(prefix)), None)


def _prepare(values: dict[str, Any], prefix: str = "") -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """(the values to save, errors), with the same checks as the pages. ``prefix``
    goes before field names, e.g. "items.3." in a bulk request."""
    values = {**values, "name": values["name"].strip(), "registration_date": str(values["registration_date"])}
    values["external_id"] = (values.get("external_id") or "").strip() or None
    if not values["name"]:
        return values, [{"field": prefix + "name", "message": "Name is required."}]
    error = assets_service.validate_asset_form(
        name=values["name"],
        category_id=values["category_id"],
        quantity=values["quantity"],
        responsible_person_id=values["responsible_person_id"],
        registration_date=values["registration_date"],
    )
    return values, [{"field": prefix.rstrip("."), "message": error}] if error else []


def _save(values: dict[str, Any], current: Mapping[str, Any] | None = None) -> Mapping[str, Any]:
    """Create (no ``current``) or update an asset."""
    values, errors = _prepare(values)
    if errors:
        raise _invalid([{**e, "field": e["field"] or None} for e in errors])
    try:
        if current is None:
            return assets_repo.create_asset(**values)
        saved = assets_repo.update_asset(fixed_asset_id=current["id"], image_path=current["image_path"], **values)
    except DuplicateExternalIdError as error:
        raise _external_id_taken(error) from None
    except ValueError as error:
        raise _invalid([{"field": _reference_field(error), "message": str(error)}]) from None
    if saved is None:
        raise not_found("Fixed asset")
    return saved


def _created_fields(row: Mapping[str, Any]) -> dict[str, Any]:
    """The fields of an asset.created audit event, as the pages record them."""
    return {
        "asset_id": row["id"],
        "name": row["name"],
        "category": row["category"],
        "location": row["location"],
        "quantity": row["quantity"],
        "initial_value": row["initial_value"],
        "responsible_person": row["responsible_person"],
        "has_image": False,
    }


def _updated_fields(before: Mapping[str, Any], after: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "asset_id": after["id"],
        "name": after["name"],
        "changes": diff_fields(before, after, assets_service.AUDITED_ASSET_FIELDS + ("external_id",)),
        "image_replaced": False,
    }


@router.get("", response_model=FixedAssetPage, summary="List fixed assets")
def list_assets(
    name: str = Query(default="", description="Part of the name, any case."),
    category: list[str] = Query(default=[], description="Category names; repeat for several."),
    location: list[str] = Query(default=[], description="Location names; repeat for several. `(none)`: no location."),
    responsible_person: str = Query(default="", description="The person's exact name."),
    initial_value_from: str = Query(default=""),
    initial_value_to: str = Query(default=""),
    registration_date_from: str = Query(default="", description="YYYY-MM-DD"),
    registration_date_to: str = Query(default="", description="YYYY-MM-DD"),
    external_id: str = Query(default="", description="The asset with this external ID."),
    changed_since: datetime | None = CHANGED_SINCE,
    include_deleted: bool = INCLUDE_DELETED,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=100, ge=1, le=MAX_PAGE_SIZE),
) -> FixedAssetPage:
    """Assets that are not deleted, newest registration date first. The filters
    are the same as on the Fixed assets page. With `changed_since`, oldest change first."""
    filters = assets_service.build_filters(
        name=name, category=category, location=location, responsible_person=responsible_person,
        initial_value_from=initial_value_from, initial_value_to=initial_value_to,
        registration_date_from=registration_date_from, registration_date_to=registration_date_to,
    )
    error = assets_service.validate_list_filters(filters)
    if error:
        raise ApiError(400, "invalid_filter", error)
    filters.update(
        external_id=external_id.strip(),
        changed_since=changed_since_text(changed_since),
        include_deleted=include_deleted,
    )
    total = assets_repo.count_assets(filters)
    rows = assets_repo.list_assets(page, page_size, filters)
    return FixedAssetPage(items=[to_asset(row) for row in rows], total=total, page=page, page_size=page_size)


@router.get("/{fixed_asset_id}", response_model=FixedAsset, summary="Get a fixed asset")
def get_asset(fixed_asset_id: str) -> FixedAsset:
    return to_asset(_active_asset(fixed_asset_id))


@router.post("", response_model=FixedAsset, status_code=201, summary="Create a fixed asset",
             dependencies=[Depends(writer)])
def create_asset(body: FixedAssetCreate, response: Response) -> FixedAsset:
    """With an `external_id` that another asset already has, nothing is created and the
    answer is `409` with that asset's id, so a request sent twice creates one asset."""
    created = _save(body.model_dump())
    audit("asset.created", **_created_fields(created))
    response.headers["Location"] = f"/api/v1/fixed-assets/{created['id']}"
    return to_asset(created)


@router.post("/bulk", response_model=BulkResult, summary="Create or update many fixed assets",
             dependencies=[Depends(writer)])
def upsert_assets(body: BulkUpsert) -> BulkResult:
    """Up to 1000 assets in one request, saved all together or not at all.

    An item whose `external_id` belongs to an asset that is not deleted updates
    that asset with all the item's fields; any other item creates an asset. If
    any item is not valid, nothing is saved and the answer lists the problems,
    with fields like `items.3.category_id`. Fields of the wrong form (a missing
    name, a negative quantity) are reported first; what items refer to, and
    external IDs sent twice, once those are right.
    """
    prepared: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    categories = {row["id"] for row in assets_repo.list_categories()}
    locations = {row["id"] for row in locations_repo.list_all()}
    persons = {row["id"] for row in persons_repo.list_all()}
    external_ids = Counter(
        (item.external_id or "").strip() for item in body.items if (item.external_id or "").strip()
    )
    for index, item in enumerate(body.items):
        prefix = f"items.{index}."
        values, item_errors = _prepare(item.model_dump(), prefix)
        if values["category_id"] not in categories:
            item_errors.append({"field": prefix + "category_id", "message": "Category not found."})
        if values["location_id"] is not None and values["location_id"] not in locations:
            item_errors.append({"field": prefix + "location_id", "message": "Location not found."})
        if values["responsible_person_id"] not in persons:
            item_errors.append({"field": prefix + "responsible_person_id", "message": "Responsible person not found."})
        if values["external_id"] and external_ids[values["external_id"]] > 1:
            item_errors.append({"field": prefix + "external_id", "message": "Sent more than once in this request."})
        errors += item_errors
        prepared.append(values)
    if errors:
        raise _invalid(errors)

    try:
        results = assets_repo.upsert_assets(prepared)
    except DuplicateExternalIdError as error:  # Only if another request saved it meanwhile.
        raise _external_id_taken(error, f"items.{getattr(error, 'index', 0)}.external_id") from None
    except ValueError as error:
        field = _reference_field(error)
        raise _invalid([{"field": f"items.{getattr(error, 'index', 0)}.{field}" if field else None,
                         "message": str(error)}]) from None

    created = [after for before, after in results if before is None]
    updated = [(before, after) for before, after in results if before is not None]
    if created:
        audit_many("asset.created", [_created_fields(row) for row in created])
    if updated:
        audit_many("asset.updated", [_updated_fields(before, after) for before, after in updated])
    return BulkResult(created=len(created), updated=len(updated), items=[to_asset(after) for _, after in results])


@router.patch("/{fixed_asset_id}", response_model=FixedAsset, summary="Update a fixed asset",
              dependencies=[Depends(writer)])
def update_asset(fixed_asset_id: str, body: FixedAssetUpdate) -> FixedAsset:
    current = _active_asset(fixed_asset_id)
    values = {
        "name": current["name"],
        "category_id": current["category_id"],
        "responsible_person_id": current["responsible_person_id"] or "",
        "location_id": current["location_id"],
        "quantity": current["quantity"],
        "initial_value": current["initial_value"],
        "registration_date": current["registration_date"],
        "external_id": current["external_id"],
    }
    for field in body.model_fields_set:
        value = getattr(body, field)
        if value is None and field not in ("location_id", "external_id"):
            raise _invalid([{"field": field, "message": "May not be null."}])
        values[field] = value
    updated = _save(values, current)
    audit("asset.updated", **_updated_fields(current, updated))
    return to_asset(updated)


@router.delete("/{fixed_asset_id}", status_code=204, summary="Delete a fixed asset",
               dependencies=[Depends(writer)])
def delete_asset(fixed_asset_id: str) -> Response:
    """Deleted assets disappear from the list but stay in the inventory sessions they were part of.
    Their external ID can then be used by another asset."""
    current = _active_asset(fixed_asset_id)
    if not assets_repo.delete_asset(fixed_asset_id):
        raise not_found("Fixed asset")
    audit(
        "asset.deleted",
        asset_id=fixed_asset_id,
        name=current["name"],
        category=current["category"],
        quantity=current["quantity"],
        initial_value=current["initial_value"],
    )
    return Response(status_code=204)
