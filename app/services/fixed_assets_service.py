from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from app.db import NO_LOCATION_FILTER

MIN_PAGE_SIZE = 1
MAX_PAGE_SIZE = 100
MAX_TEXT_LEN = 100
MAX_IMAGE_SIZE_BYTES = 5 * 1024 * 1024
# Asset fields whose changes are recorded in the audit log.
AUDITED_ASSET_FIELDS = (
    "name", "category", "location", "quantity", "initial_value", "responsible_person", "registration_date",
)
ALLOWED_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp"}


def build_filters(
    *,
    name: str = "",
    category: str | list[str] = "",
    location: str | list[str] = "",
    initial_value_from: str = "",
    initial_value_to: str = "",
    responsible_person: str = "",
    registration_date_from: str = "",
    registration_date_to: str = "",
) -> dict[str, Any]:
    category_values = _split_values(category)
    location_values = _split_values(location)

    return {
        "name": name.strip(),
        "category": ",".join(category_values),
        "category_values": category_values,
        "location": ",".join(location_values),
        "location_values": location_values,
        "initial_value_from": initial_value_from.strip(),
        "initial_value_to": initial_value_to.strip(),
        "responsible_person": responsible_person.strip(),
        "registration_date_from": registration_date_from.strip(),
        "registration_date_to": registration_date_to.strip(),
    }


def _split_values(value: str | list[str]) -> list[str]:
    """A multi-value filter from a list (query string) or a comma-separated string."""
    values = value if isinstance(value, list) else value.split(",")
    return [item.strip() for item in values if item.strip()]


def describe_filters(filters: dict[str, Any]) -> list[dict[str, Any]]:
    """The active filters, one entry for each value that can be removed.

    ``label`` and ``value`` are for display; ``without`` is the same filters with
    this one removed. A from/to pair is a single entry.
    """
    entries: list[dict[str, Any]] = []

    def add(label: str, value: str, **changes: Any) -> None:
        entries.append({"label": label, "value": value, "without": {**filters, **changes}})

    if filters["name"]:
        add("Name", filters["name"], name="")
    for key, label in (("category", "Category"), ("location", "Location")):
        values = filters[f"{key}_values"]
        for value in values:
            rest = [other for other in values if other != value]
            shown = "No location" if key == "location" and value == NO_LOCATION_FILTER else value
            add(label, shown, **{key: ",".join(rest), f"{key}_values": rest})
    if filters["responsible_person"]:
        add("Person", filters["responsible_person"], responsible_person="")
    for key, label in (("initial_value", "Value"), ("registration_date", "Registered")):
        low, high = filters[f"{key}_from"], filters[f"{key}_to"]
        if low or high:
            text = f"{low} – {high}" if low and high else f"from {low}" if low else f"up to {high}"
            add(label, text, **{f"{key}_from": "", f"{key}_to": ""})
    return entries


def normalize_paging(page: int, page_size: int, total_items: int) -> tuple[int, int, int]:
    safe_page_size = max(MIN_PAGE_SIZE, min(page_size, MAX_PAGE_SIZE))
    total_pages = max((total_items + safe_page_size - 1) // safe_page_size, 1)
    current_page = min(max(page, 1), total_pages)
    return current_page, safe_page_size, total_pages


def validate_list_filters(filters: dict[str, Any]) -> str | None:
    try:
        if filters.get("initial_value_from"):
            float(filters["initial_value_from"])
        if filters.get("initial_value_to"):
            float(filters["initial_value_to"])
    except ValueError:
        filters["initial_value_from"] = ""
        filters["initial_value_to"] = ""
        return "InitialValue filters must be valid numbers."

    if (
        filters.get("initial_value_from")
        and filters.get("initial_value_to")
        and float(filters["initial_value_from"]) > float(filters["initial_value_to"])
    ):
        return "InitialValue From must be less than or equal to InitialValue To."

    try:
        if filters.get("registration_date_from"):
            datetime.strptime(filters["registration_date_from"], "%Y-%m-%d")
        if filters.get("registration_date_to"):
            datetime.strptime(filters["registration_date_to"], "%Y-%m-%d")
    except ValueError:
        return "RegistrationDate filters must be valid dates (YYYY-MM-DD)."

    if (
        filters.get("registration_date_from")
        and filters.get("registration_date_to")
        and filters["registration_date_from"] > filters["registration_date_to"]
    ):
        return "RegistrationDate From must be earlier than or equal to RegistrationDate To."

    return None


def validate_asset_form(
    *,
    name: str,
    category_id: str,
    quantity: int,
    responsible_person_id: str,
    registration_date: str,
) -> str | None:
    if len(name) > MAX_TEXT_LEN:
        return "Name must be 100 characters or less."

    if not category_id.strip():
        return "Category is required."

    if not responsible_person_id.strip():
        return "Responsible person is required."

    if quantity < 0:
        return "Quantity must be zero or greater."

    try:
        datetime.strptime(registration_date, "%Y-%m-%d")
    except ValueError:
        return "RegistrationDate must be a valid date in YYYY-MM-DD format."

    return None


def build_asset_form_data(
    *,
    name: str,
    category_id: str,
    quantity: int | str,
    initial_value: float,
    responsible_person_id: str,
    registration_date: str,
    location_id: str = "",
) -> dict[str, str]:
    return {
        "name": name,
        "category_id": category_id,
        "location_id": location_id,
        "quantity": str(quantity),
        "initial_value": str(initial_value),
        "responsible_person_id": responsible_person_id,
        "registration_date": registration_date,
    }


def validate_category_name(name: str) -> tuple[str, str | None]:
    normalized = name.strip()
    if not normalized or len(normalized) > MAX_TEXT_LEN:
        return normalized, "Category name is required and must be 100 characters or less."
    return normalized, None


def validate_location_name(name: str) -> tuple[str, str | None]:
    normalized = name.strip()
    if not normalized or len(normalized) > MAX_TEXT_LEN:
        return normalized, "Location name is required and must be 100 characters or less."
    return normalized, None


def validate_responsible_person_name(name: str) -> tuple[str, str | None]:
    normalized = " ".join(name.split())
    if not normalized or len(normalized) > MAX_TEXT_LEN:
        return normalized, "Name is required and must be 100 characters or less."
    return normalized, None


def optional_id(value: str | None) -> str | None:
    """A form's optional id field: blank means none."""
    return (value or "").strip() or None


def validate_image_upload(
    filename: str | None,
    content_type: str | None,
    size_bytes: int,
) -> str | None:
    if not filename:
        return "Image file must have a valid filename."

    extension = Path(filename).suffix.lower()
    if extension not in ALLOWED_IMAGE_EXTENSIONS:
        return "Allowed image types: .png, .jpg, .jpeg, .gif, .webp."

    if not (content_type or "").lower().startswith("image/"):
        return "Uploaded file must be an image."

    if size_bytes <= 0:
        return "Uploaded image file is empty."

    if size_bytes > MAX_IMAGE_SIZE_BYTES:
        return "Image exceeds maximum size of 5 MB."

    return None
