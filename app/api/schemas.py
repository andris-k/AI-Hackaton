"""Request and response bodies of the API."""

from __future__ import annotations

import datetime as dt
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.services.fixed_assets_service import MAX_TEXT_LEN

Name = Field(min_length=1, max_length=MAX_TEXT_LEN)
ExternalId = Field(
    default=None,
    max_length=MAX_TEXT_LEN,
    description="Your own id for the asset, e.g. its number in your accounting system. Unique among assets "
    "that are not deleted. Empty means none.",
)
UpdatedAt = Field(description="When the record last changed, UTC, e.g. 2026-12-20T18:04:05.123Z. Use it with changed_since.")


class Ref(BaseModel):
    """A linked record."""

    id: str
    name: str


class Me(BaseModel):
    key_name: str = Field(description="The key's name, or the device name of a sign-in.")
    access: Literal["read", "write"]
    organization: str
    user_email: str | None = Field(default=None, description="The signed-in user, for a device sign-in; else null.")


class SignInIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=1, max_length=320)
    password: str = Field(min_length=1, max_length=1000)
    device_name: str = Field(
        default="", max_length=100, description="Shown to administrators, e.g. \"Anna's phone\"."
    )


class SignInResult(BaseModel):
    key: str = Field(description="Send it as `Authorization: Bearer <key>`. Keep it safe on the device.")
    user_email: str
    organization: str
    access: Literal["read", "write"]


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
    external_id: str | None
    deleted: bool = Field(description="Only true in lists with include_deleted=true.")
    updated_at: str = UpdatedAt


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
    external_id: str | None = ExternalId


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
    external_id: str | None = ExternalId


class BulkUpsert(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[FixedAssetCreate] = Field(min_length=1, max_length=1000)


class BulkResult(BaseModel):
    created: int
    updated: int
    items: list[FixedAsset] = Field(description="The saved assets, in the order they were sent.")


# --- Categories, locations, responsible persons -----------------------------------


class NameIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Name


class Category(BaseModel):
    id: str
    name: str
    assets_count: int
    deleted: bool = Field(description="Only true in lists with include_deleted=true.")
    updated_at: str = UpdatedAt


class Location(BaseModel):
    id: str
    name: str
    assets_count: int
    sessions_count: int
    deleted: bool = Field(description="Only true in lists with include_deleted=true.")
    updated_at: str = UpdatedAt


class ResponsiblePerson(BaseModel):
    id: str
    name: str
    assets_count: int
    sessions_count: int
    deleted: bool = Field(description="Only true in lists with include_deleted=true.")
    updated_at: str = UpdatedAt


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
    unknown_codes: int = Field(description="Codes scanned that matched no asset (see unknown_codes).")


# --- Counting --------------------------------------------------------------------

CountStatus = Literal["notcounted", "matched", "missing", "extra", "notfound"]


class SessionAsset(BaseModel):
    """An asset in a session, as the counting page shows it."""

    asset_id: str
    name: str
    category: str
    registered_location: Ref | None
    registered_here: bool = Field(description="Registered at the session's active location.")
    status: CountStatus = Field(description="notfound: marked as not found on purpose.")
    expected: int = Field(description="Quantity on the asset when the session started.")
    counted: int = Field(description="Counted at all locations together.")
    counted_here: int = Field(description="Counted at the session's active location.")
    counts: list[Count] = Field(description="How many were counted at each location.")
    asset_deleted: bool


class SessionAssets(BaseModel):
    session: InventorySession
    items: list[SessionAsset] = Field(description="Assets registered at the active location first, then by name.")


class CountIn(BaseModel):
    """Send `delta` to add to the count (1 by default, negative to take away),
    `quantity` to set it, or `not_found: true` to record that it isn't there."""

    model_config = ConfigDict(extra="forbid")

    code: str = Field(
        min_length=1, max_length=200,
        description="The asset: its id, what its label's QR code contains, or the first 8 characters of its id. "
        "A location label's QR code instead makes that location the active one.",
    )
    delta: int | None = Field(default=None, ge=-1000, le=1000)
    quantity: int | None = Field(default=None, ge=0, le=1_000_000)
    not_found: bool = False


class CountResult(BaseModel):
    result: Literal["counted", "added", "location_changed"] = Field(
        description="added: the asset was not in the session yet and was added with this count. "
        "location_changed: the code was a location label; that location is now active and nothing was counted."
    )
    found_elsewhere: bool = Field(
        description="Counted at the active location, but registered at another one."
    )
    message: str
    asset: SessionAsset | None = Field(description="The counted asset; null for location_changed.")
    location: Ref | None = Field(default=None, description="The location now active, for location_changed.")


class ActiveLocationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    location_id: str | None = Field(description="null: count without a location.")


class ReasonIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=1000)


class UnknownCodeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1, max_length=200, description="The code as scanned or typed.")
    note: str = Field(default="", max_length=1000, description="What the counter saw, e.g. \"Grey desk, no label\".")


class UnknownCode(BaseModel):
    """A code scanned during the session that matches no asset, kept for an
    admin to follow up. It doesn't change the counts or the register."""

    id: int
    code: str
    location: Ref | None = Field(description="The active location when it was noted.")
    times: int = Field(description="How often it was noted at this location.")
    note: str
    noted_by: str
    created_at: str
    updated_at: str


class UnknownCodeList(BaseModel):
    items: list[UnknownCode] = Field(description="Most recently noted first.")


class InventoryResults(BaseModel):
    session: InventorySession
    summary: ResultSummary
    items: list[ResultRow] = Field(description="Largest differences by value first.")
    unknown_codes: list[UnknownCode] = Field(description="Most recently noted first.")
