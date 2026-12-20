"""/fixed-assets: list, read, create, update and delete fixed assets."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from fastapi import APIRouter, Depends, Query, Response

from app.api.auth import api_client, writer
from app.api.errors import ApiError, not_found
from app.api.schemas import FixedAsset, FixedAssetCreate, FixedAssetPage, FixedAssetUpdate, Ref
from app.logging_config import audit, diff_fields
from app.repositories import fixed_assets_repository as assets_repo
from app.services import fixed_assets_service as assets_service

router = APIRouter(prefix="/fixed-assets", tags=["Fixed assets"], dependencies=[Depends(api_client)])

MAX_PAGE_SIZE = 500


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
    )


def _active_asset(fixed_asset_id: str) -> Mapping[str, Any]:
    row = assets_repo.get_asset_by_id(fixed_asset_id)
    if row is None or row["deleted_at"] is not None:
        raise not_found("Fixed asset")
    return row


def _invalid(message: str, field: str | None = None) -> ApiError:
    details = [{"field": field, "message": message}] if field else None
    return ApiError(422, "invalid_request", message, details)


def _missing_reference(error: ValueError) -> ApiError:
    """The repository's "Category not found." etc., as a 422 on the field that holds the id."""
    message = str(error)
    field = {"Category": "category_id", "Location": "location_id", "Responsible": "responsible_person_id"}
    return _invalid(message, next((f for prefix, f in field.items() if message.startswith(prefix)), None))


def _save(values: dict[str, Any], fixed_asset_id: str | None = None, image_path: str | None = None) -> Mapping[str, Any]:
    """Create (no id) or update an asset, with the same checks as the pages."""
    values["name"] = values["name"].strip()
    if not values["name"]:
        raise _invalid("Name is required.", "name")
    error = assets_service.validate_asset_form(
        name=values["name"],
        category_id=values["category_id"],
        quantity=values["quantity"],
        responsible_person_id=values["responsible_person_id"],
        registration_date=str(values["registration_date"]),
    )
    if error:
        raise _invalid(error)
    fields = {**values, "registration_date": str(values["registration_date"]), "image_path": image_path}
    try:
        if fixed_asset_id is None:
            return assets_repo.create_asset(**fields)
        saved = assets_repo.update_asset(fixed_asset_id=fixed_asset_id, **fields)
    except ValueError as error:
        raise _missing_reference(error) from None
    if saved is None:
        raise not_found("Fixed asset")
    return saved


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
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=100, ge=1, le=MAX_PAGE_SIZE),
) -> FixedAssetPage:
    """Assets that are not deleted, newest registration date first. The filters
    are the same as on the Fixed assets page."""
    filters = assets_service.build_filters(
        name=name, category=category, location=location, responsible_person=responsible_person,
        initial_value_from=initial_value_from, initial_value_to=initial_value_to,
        registration_date_from=registration_date_from, registration_date_to=registration_date_to,
    )
    error = assets_service.validate_list_filters(filters)
    if error:
        raise ApiError(400, "invalid_filter", error)
    total = assets_repo.count_assets(filters)
    rows = assets_repo.list_assets(page, page_size, filters)
    return FixedAssetPage(items=[to_asset(row) for row in rows], total=total, page=page, page_size=page_size)


@router.get("/{fixed_asset_id}", response_model=FixedAsset, summary="Get a fixed asset")
def get_asset(fixed_asset_id: str) -> FixedAsset:
    return to_asset(_active_asset(fixed_asset_id))


@router.post("", response_model=FixedAsset, status_code=201, summary="Create a fixed asset",
             dependencies=[Depends(writer)])
def create_asset(body: FixedAssetCreate, response: Response) -> FixedAsset:
    created = _save(body.model_dump())
    audit(
        "asset.created",
        asset_id=created["id"],
        name=created["name"],
        category=created["category"],
        location=created["location"],
        quantity=created["quantity"],
        initial_value=created["initial_value"],
        responsible_person=created["responsible_person"],
        has_image=False,
    )
    response.headers["Location"] = f"/api/v1/fixed-assets/{created['id']}"
    return to_asset(created)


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
    }
    for field in body.model_fields_set:
        value = getattr(body, field)
        if value is None and field != "location_id":
            raise _invalid("May not be null.", field)
        values[field] = value
    updated = _save(values, fixed_asset_id, image_path=current["image_path"])
    audit(
        "asset.updated",
        asset_id=fixed_asset_id,
        name=updated["name"],
        changes=diff_fields(current, updated, assets_service.AUDITED_ASSET_FIELDS),
        image_replaced=False,
    )
    return to_asset(updated)


@router.delete("/{fixed_asset_id}", status_code=204, summary="Delete a fixed asset",
               dependencies=[Depends(writer)])
def delete_asset(fixed_asset_id: str) -> Response:
    """Deleted assets disappear from the list but stay in the inventory sessions they were part of."""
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
