"""Shared helpers for tests that use the database."""

from __future__ import annotations

from app import db


def person_id(name: str = "Jane") -> str:
    """The id of a responsible person, created on first use."""
    for row in db.list_responsible_persons():
        if row["name"] == name:
            return str(row["id"])
    return str(db.create_responsible_person(name)["id"])
