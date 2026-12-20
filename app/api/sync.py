"""Query parameters for syncing: fetch only what changed, deletions included."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import Query

from app.db import change_time_text

CHANGED_SINCE = Query(
    default=None,
    description=(
        "Only records changed at or after this time, oldest change first. Send the largest `updated_at` "
        "from your last sync; records changed at exactly that time come again, so match them by id. "
        "ISO 8601; without a time zone, UTC. Combine with include_deleted=true to see deletions."
    ),
)
INCLUDE_DELETED = Query(default=False, description="Also return deleted records, with `deleted: true`.")


def changed_since_text(value: datetime | None) -> str | None:
    """The time in the format of ``updated_at``, so the database can compare them as text."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return change_time_text(value)
