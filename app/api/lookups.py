"""/categories, /locations and /responsible-persons: the lists that fixed assets refer to.

All three work the same way and follow the rules of their pages: names are
unique (ignoring case), renaming one renames it on its assets too, and one that
is still in use can't be deleted.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from datetime import datetime

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel

from app.api.auth import api_client, writer
from app.api.errors import ApiError, not_found
from app.api.schemas import (
    Category,
    CategoryList,
    Location,
    LocationList,
    NameIn,
    ResponsiblePerson,
    ResponsiblePersonList,
)
from app.api.sync import CHANGED_SINCE, INCLUDE_DELETED, changed_since_text
from app.logging_config import audit
from app.repositories import fixed_assets_repository as assets_repo
from app.repositories import locations_repository as locations_repo
from app.repositories import responsible_persons_repository as persons_repo
from app.services import fixed_assets_service as assets_service


@dataclass(frozen=True)
class _Kind:
    path: str
    label: str  # "Category"
    tag: str  # "Categories", the group in the documentation
    table: str
    event: str  # audit event prefix
    id_field: str  # audit field with the id
    model: type[BaseModel]
    list_model: type[BaseModel]
    list_with_usage: Callable[[], list[Mapping[str, Any]]]
    validate: Callable[[str], tuple[str, str | None]]
    create: Callable[[str], Mapping[str, Any]]
    update: Callable[[str, str], Mapping[str, Any] | None]
    delete: Callable[[str], bool]
    in_use: str


def _create_category(name: str) -> Mapping[str, Any]:
    # The repository returns the existing category for a name that is taken;
    # the API reports it, like the other two lists.
    if any(row["name"].casefold() == name.casefold() for row in assets_repo.list_categories()):
        raise ValueError("Category name already exists.")
    return assets_repo.create_category(name)


_KINDS = (
    _Kind("/categories", "Category", "Categories", "fixed_asset_categories", "category", "category_id", Category, CategoryList,
          assets_repo.list_categories_with_usage, assets_service.validate_category_name,
          _create_category, assets_repo.update_category, assets_repo.delete_category,
          "Cannot delete a category while fixed assets use it."),
    _Kind("/locations", "Location", "Locations", "locations", "location", "location_id", Location, LocationList,
          locations_repo.list_with_usage, assets_service.validate_location_name,
          locations_repo.create, locations_repo.update, locations_repo.delete,
          "Cannot delete a location while fixed assets are at it. Move them first."),
    _Kind("/responsible-persons", "Responsible person", "Responsible persons", "responsible_persons", "responsible_person", "responsible_person_id",
          ResponsiblePerson, ResponsiblePersonList,
          persons_repo.list_with_usage, assets_service.validate_responsible_person_name,
          persons_repo.create, persons_repo.update, persons_repo.delete,
          "Cannot delete a responsible person while they have fixed assets or a new or active "
          "inventory session. Assign those to someone else first."),
)


def _router(kind: _Kind) -> APIRouter:
    router = APIRouter(prefix=kind.path, tags=[kind.tag], dependencies=[Depends(api_client)])
    plural = kind.tag.lower()

    def rows(*, include_deleted: bool = False, changed_since: str | None = None) -> list[dict[str, Any]]:
        """The items with their change times and usage counts; deleted ones count 0."""
        usage = {row["id"]: dict(row) for row in kind.list_with_usage()}
        return [
            {"assets_count": 0, "sessions_count": 0, **usage.get(row["id"], {}), **dict(row),
             "deleted": row["deleted_at"] is not None}
            for row in assets_repo.list_changes(kind.table, include_deleted=include_deleted, changed_since=changed_since)
        ]

    def find(item_id: str) -> Mapping[str, Any]:
        row = next((row for row in rows() if row["id"] == item_id), None)
        if row is None:
            raise not_found(kind.label)
        return row

    def valid_name(body: NameIn) -> str:
        name, error = kind.validate(body.name)
        if error:
            raise ApiError(422, "invalid_request", error, [{"field": "name", "message": error}])
        return name

    def as_model(row: Mapping[str, Any]) -> BaseModel:
        return kind.model(**{field: row[field] for field in kind.model.model_fields})

    @router.get("", response_model=kind.list_model, summary=f"List {plural}")
    def list_items(changed_since: datetime | None = CHANGED_SINCE, include_deleted: bool = INCLUDE_DELETED) -> BaseModel:
        """By name; with `changed_since`, oldest change first."""
        items = rows(include_deleted=include_deleted, changed_since=changed_since_text(changed_since))
        if changed_since is None:
            items.sort(key=lambda row: row["name"].casefold())
        return kind.list_model(items=[as_model(row) for row in items])

    @router.get("/{item_id}", response_model=kind.model, summary=f"Get a {kind.label.lower()}")
    def get_item(item_id: str) -> BaseModel:
        return as_model(find(item_id))

    @router.post("", response_model=kind.model, status_code=201, summary=f"Create a {kind.label.lower()}",
                 dependencies=[Depends(writer)])
    def create_item(body: NameIn, response: Response) -> BaseModel:
        try:
            created = kind.create(valid_name(body))
        except ValueError as error:
            raise ApiError(409, "name_taken", str(error)) from None
        audit(f"{kind.event}.created", **{kind.id_field: created["id"]}, name=created["name"])
        response.headers["Location"] = f"/api/v1{kind.path}/{created['id']}"
        return as_model(find(created["id"]))

    @router.patch("/{item_id}", response_model=kind.model, summary=f"Rename a {kind.label.lower()}",
                  dependencies=[Depends(writer)])
    def rename_item(item_id: str, body: NameIn) -> BaseModel:
        current = find(item_id)
        try:
            updated = kind.update(item_id, valid_name(body))
        except ValueError as error:
            raise ApiError(409, "name_taken", str(error)) from None
        if updated is None:
            raise not_found(kind.label)
        if current["name"] != updated["name"]:
            audit(f"{kind.event}.renamed", **{kind.id_field: item_id},
                  changes={"name": [current["name"], updated["name"]]})
        return as_model(find(item_id))

    @router.delete("/{item_id}", status_code=204, summary=f"Delete a {kind.label.lower()}",
                   dependencies=[Depends(writer)])
    def delete_item(item_id: str) -> Response:
        current = find(item_id)
        if not kind.delete(item_id):
            raise ApiError(409, "in_use", kind.in_use)
        audit(f"{kind.event}.deleted", **{kind.id_field: item_id}, name=current["name"])
        return Response(status_code=204)

    return router


routers = [_router(kind) for kind in _KINDS]
