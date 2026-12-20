"""Request and response bodies of the API."""

from __future__ import annotations

import datetime as dt
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.services.fixed_assets_service import MAX_TEXT_LEN

Name = Field(min_length=1, max_length=MAX_TEXT_LEN)


class Ref(BaseModel):
    """A linked record."""

    id: str
    name: str


class Me(BaseModel):
    key_name: str
    access: Literal["read", "write"]
    organization: str


# --- Fixed assets ------------------------------------------------------------


class FixedAsset(BaseModel):
    id: str
    name: str
    category: Ref
    location: Ref | None = Field(description="Where the asset is registered; null if it has no location.")
    responsible_person: Ref
    quantity: int
    initial_value: float = Field(description="Value of one item.")
    registration_date: dt.date


class FixedAssetPage(BaseModel):
    items: list[FixedAsset]
    total: int = Field(description="Number of assets that match the filters, on all pages.")
    page: int
    page_size: int


class FixedAssetCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Name
    category_id: str
    responsible_person_id: str
    location_id: str | None = None
    quantity: int = Field(ge=0)
    initial_value: float = Field(ge=0, description="Value of one item.")
    registration_date: dt.date


class FixedAssetUpdate(BaseModel):
    """Only the fields that are sent are changed. Send "location_id": null to remove the location."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=MAX_TEXT_LEN)
    category_id: str | None = None
    responsible_person_id: str | None = None
    location_id: str | None = None
    quantity: int | None = Field(default=None, ge=0)
    initial_value: float | None = Field(default=None, ge=0)
    registration_date: dt.date | None = None


# --- Categories, locations, responsible persons -----------------------------------


class NameIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Name


class Category(BaseModel):
    id: str
    name: str
    assets_count: int


class Location(BaseModel):
    id: str
    name: str
    assets_count: int
    sessions_count: int


class ResponsiblePerson(BaseModel):
    id: str
    name: str
    assets_count: int
    sessions_count: int


class CategoryList(BaseModel):
    items: list[Category]


class LocationList(BaseModel):
    items: list[Location]


class ResponsiblePersonList(BaseModel):
    items: list[ResponsiblePerson]


# --- Inventory sessions --------------------------------------------------------

SessionStatus = Literal["New", "Active", "Completed", "Cancelled"]


class InventorySession(BaseModel):
    id: str
    date_from: dt.date
    date_to: dt.date
    status: SessionStatus
    responsible_person: Ref | None
    location: Ref | None = Field(description="The location where counts are recorded now.")
    notes: str
    assets_count: int
    created_at: str | None
    started_at: str | None
    completed_at: str | None
    cancelled_at: str | None


class InventorySessionList(BaseModel):
    items: list[InventorySession]


class Count(BaseModel):
    location: Ref | None
    quantity: int


class ResultRow(BaseModel):
    asset_id: str
    name: str
    category: str
    registered_location: str | None
    status: Literal["notcounted", "matched", "missing", "extra", "notfound"] = Field(
        description="notcounted: not counted yet (or never, in a closed session); notfound: marked as not found."
    )
    expected: int = Field(description="Quantity on the asset when the session started.")
    counted: int
    difference: int = Field(description="counted - expected")
    unit_value: float
    difference_value: float = Field(description="difference × unit_value")
    counts: list[Count] = Field(description="How many were counted at each location.")
    asset_deleted: bool


class ResultSummary(BaseModel):
    assets: int
    matched: int
    missing: int
    extra: int
    not_found: int
    not_counted: int


class InventoryResults(BaseModel):
    session: InventorySession
    summary: ResultSummary
    items: list[ResultRow] = Field(description="Largest differences by value first.")
