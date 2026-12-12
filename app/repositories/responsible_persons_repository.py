"""Data access for the people responsible for fixed assets."""

from __future__ import annotations

import sqlite3

from app.db import (
    create_responsible_person,
    delete_responsible_person,
    get_responsible_person_by_id,
    list_responsible_persons,
    list_responsible_persons_with_usage,
    update_responsible_person,
)


def list_all() -> list[sqlite3.Row]:
    return list_responsible_persons()


def list_with_usage() -> list[sqlite3.Row]:
    return list_responsible_persons_with_usage()


def get_by_id(person_id: str) -> sqlite3.Row | None:
    return get_responsible_person_by_id(person_id)


def create(name: str) -> sqlite3.Row:
    return create_responsible_person(name)


def update(person_id: str, name: str) -> sqlite3.Row | None:
    return update_responsible_person(person_id, name)


def delete(person_id: str) -> bool:
    return delete_responsible_person(person_id)
