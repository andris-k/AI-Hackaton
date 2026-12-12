"""Responsible persons: the list, assets assigned to a person, the filter, import and migration."""

from __future__ import annotations

import sqlite3

import pytest

from app import db
from app.routers import fixed_assets as assets_router
from app.routers import inventory_sessions as sessions_router
from app.routers import responsible_persons as router
from app.services import auth_service
from app.services.fixed_assets_service import build_filters, validate_asset_form


@pytest.fixture(autouse=True)
def temp_database(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "test.db"))
    auth_service.initialize_defaults()


@pytest.fixture
def logged_in(monkeypatch):
    user = {"id": 1, "email": "admin@example.com"}
    monkeypatch.setattr(auth_service, "current_user", lambda token: user)


def _person(name: str) -> str:
    return str(db.create_responsible_person(name)["id"])


def _asset(person_id: str, name: str = "Laptop") -> str:
    category_id = db.create_fixed_asset_category("IT")["id"]
    return str(db.create_fixed_asset(
        name=name, category_id=category_id, quantity=1, initial_value=10.0,
        responsible_person_id=person_id, registration_date="2026-01-01",
    )["id"])


def _names() -> list[str]:
    return [row["name"] for row in db.list_responsible_persons()]


def test_names_are_unique_ignoring_case_and_spacing():
    _person("Jānis  Bērziņš ")
    assert _names() == ["Jānis Bērziņš"]
    with pytest.raises(ValueError):
        _person("JĀNIS BĒRZIŅŠ")  # letters SQLite's lower() doesn't handle
    anna = _person("Anna")
    with pytest.raises(ValueError):
        db.update_responsible_person(anna, "jānis bērziņš")
    assert db.update_responsible_person(anna, "ANNA")["name"] == "ANNA"


def test_renaming_a_person_renames_them_on_their_assets():
    jane, anna = _person("Jane"), _person("Anna")
    laptop, desk = _asset(jane), _asset(anna, "Desk")

    db.update_responsible_person(jane, "Jane Doe")

    asset = db.get_fixed_asset_by_id(laptop)
    assert (asset["responsible_person_id"], asset["responsible_person"]) == (jane, "Jane Doe")
    assert db.get_fixed_asset_by_id(desk)["responsible_person"] == "Anna"


def test_person_with_assets_cannot_be_deleted():
    jane = _person("Jane")
    laptop = _asset(jane)
    (usage,) = db.list_responsible_persons_with_usage()
    assert usage["assets_count"] == 1
    assert db.delete_responsible_person(jane) is False

    db.delete_fixed_asset(laptop)
    assert db.delete_responsible_person(jane) is True
    assert _names() == []
    assert db.get_fixed_asset_by_id(laptop)["responsible_person"] == "Jane"
    assert _person("Jane") != jane  # the name is free again


def test_asset_needs_an_existing_person():
    with pytest.raises(ValueError, match="Responsible person"):
        _asset("no-such-person")
    jane = _person("Jane")
    db.delete_responsible_person(jane)
    with pytest.raises(ValueError, match="Responsible person"):
        _asset(jane)
    form = dict(name="Laptop", category_id="c", quantity=1, registration_date="2026-01-01")
    assert validate_asset_form(**form, responsible_person_id=" ") == "Responsible person is required."
    assert validate_asset_form(**form, responsible_person_id=jane) is None


def test_filter_matches_one_person_exactly():
    _asset(_person("Jane"), "Laptop")
    _asset(_person("Jane Doe"), "Desk")
    rows = db.list_fixed_assets(filters=build_filters(responsible_person="Jane"))
    assert [row["name"] for row in rows] == ["Laptop"]


def test_import_links_people_and_creates_missing_ones():
    anna = _person("Anna Ozola")
    row = {"name": "Laptop", "category": "IT", "location": "", "quantity": 1,
           "initial_value": 1.0, "registration_date": "2026-01-01"}

    result = db.import_fixed_assets([
        {**row, "responsible_person": "anna  ozola"},
        {**row, "responsible_person": "Jānis"},
        {**row, "responsible_person": "JĀNIS"},
    ])

    assert result["created_persons"] == ["Jānis"]
    assets = [db.get_fixed_asset_by_id(asset_id) for asset_id in result["asset_ids"]]
    assert [asset["responsible_person"] for asset in assets] == ["Anna Ozola", "Jānis", "Jānis"]
    assert assets[0]["responsible_person_id"] == anna
    assert assets[1]["responsible_person_id"] == assets[2]["responsible_person_id"]


def test_pages_create_rename_and_delete(logged_in):
    assert "created successfully" in router.create_responsible_person_route(None, name="Jane").body.decode()
    assert "already exists" in router.create_responsible_person_route(None, name="jane").body.decode()
    assert "Name is required" in router.create_responsible_person_route(None, name="  ").body.decode()
    (row,) = db.list_responsible_persons()

    page = router.edit_responsible_person_route(row["id"], None, name="Jane Doe").body.decode()
    assert "updated successfully" in page and "Jane Doe" in page

    asset_id = _asset(row["id"])
    assert "Cannot delete" in router.delete_responsible_person_route(row["id"], None).body.decode()
    db.delete_fixed_asset(asset_id)
    assert "deleted successfully" in router.delete_responsible_person_route(row["id"], None).body.decode()
    assert "Not Found" in router.edit_responsible_person_page(row["id"], None).body.decode()


def test_wrong_person_message_names_the_field():
    assert assets_router._missing_reference(ValueError("Responsible person not found.")) == "responsible person"
    assert assets_router._missing_reference(ValueError("Location not found.")) == "location"


def test_existing_names_become_people(tmp_path, monkeypatch):
    path = tmp_path / "legacy.db"
    monkeypatch.setenv("DATABASE_PATH", str(path))
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        CREATE TABLE fixed_asset_categories (id TEXT PRIMARY KEY, name TEXT NOT NULL, deleted_at TEXT);
        CREATE TABLE fixed_assets (
            id TEXT PRIMARY KEY, category_id TEXT NOT NULL, name TEXT NOT NULL, category TEXT NOT NULL,
            quantity INTEGER NOT NULL DEFAULT 1, initial_value REAL NOT NULL, responsible_person TEXT NOT NULL,
            registration_date TEXT NOT NULL, image_path TEXT, deleted_at TEXT
        );
        INSERT INTO fixed_asset_categories (id, name) VALUES ('c1', 'IT');
        INSERT INTO fixed_assets VALUES
            ('a1', 'c1', 'A', 'IT', 1, 10, 'Jānis', '2026-01-01', NULL, NULL),
            ('a2', 'c1', 'B', 'IT', 1, 10, 'Jānis', '2026-01-01', NULL, NULL),
            ('a3', 'c1', 'C', 'IT', 1, 10, 'JĀNIS ', '2026-01-01', NULL, NULL),
            ('a4', 'c1', 'D', 'IT', 1, 10, 'Anna', '2026-01-01', NULL, NULL),
            ('a5', 'c1', 'E', 'IT', 1, 10, '', '2026-01-01', NULL, NULL),
            ('a6', 'c1', 'F', 'IT', 1, 10, 'Anna', '2026-01-01', NULL, '2026-02-01'),
            ('a7', 'c1', 'G', 'IT', 1, 10, 'Gone', '2026-01-01', NULL, '2026-02-01');
        """
    )
    connection.close()

    db.initialize_database()
    db.initialize_database()  # every start runs it again

    assert _names() == ["Anna", "Jānis"]
    assets = {f"a{i}": db.get_fixed_asset_by_id(f"a{i}") for i in range(1, 8)}
    assert len({assets[key]["responsible_person_id"] for key in ("a1", "a2", "a3")}) == 1
    assert assets["a3"]["responsible_person"] == "Jānis"
    assert assets["a4"]["responsible_person_id"] == assets["a6"]["responsible_person_id"]
    assert assets["a5"]["responsible_person_id"] is None
    assert (assets["a7"]["responsible_person_id"], assets["a7"]["responsible_person"]) == (None, "Gone")


# ---------------------------------------------------------------------------
# Inventory sessions
# ---------------------------------------------------------------------------


def _session(person_id: str, status: str = "New") -> str:
    session_id = str(db.create_inventory_session("2026-01-01", "2026-01-31", person_id)["id"])
    if status != "New":
        _set_status(session_id, status)
    return session_id


def _set_status(session_id: str, status: str, **kwargs) -> None:
    db.update_inventory_session(session_id, "2026-01-01", "2026-01-31", status, **kwargs)


def _session_person(session_id: str) -> tuple[str | None, str]:
    row = db.get_inventory_session_by_id(session_id)
    return row["responsible_person_id"], row["responsible_person"]


def test_session_is_linked_and_follows_a_rename():
    jane, anna = _person("Jane"), _person("Anna")
    session_id = _session(jane, "Active")
    assert _session_person(session_id) == (jane, "Jane")  # a status change keeps the person

    db.update_responsible_person(jane, "Jane Doe")
    assert _session_person(session_id) == (jane, "Jane Doe")

    _set_status(session_id, "Active", responsible_person_id=anna)
    assert _session_person(session_id) == (anna, "Anna")
    with pytest.raises(ValueError, match="Responsible person"):
        _set_status(session_id, "Active", responsible_person_id="no-such-person")


def test_person_with_an_open_session_cannot_be_deleted_but_a_closed_one_keeps_them():
    jane = _person("Jane")
    session_id = _session(jane)
    assert db.list_responsible_persons_with_usage()[0]["sessions_count"] == 1
    for status in ("New", "Active"):
        _set_status(session_id, status)
        assert db.delete_responsible_person(jane) is False

    _set_status(session_id, "Completed")
    assert db.delete_responsible_person(jane) is True
    assert _session_person(session_id) == (jane, "Jane")
    _set_status(session_id, "Active", responsible_person_id=jane)  # reopened and saved
    assert _session_person(session_id) == (jane, "Jane")
    with pytest.raises(ValueError):
        _session(jane)


def test_sessions_filter_matches_one_person_exactly():
    jane = _session(_person("Jane"))
    _session(_person("Jane Doe"))
    assert [row["id"] for row in db.list_inventory_sessions(responsible_person="Jane")] == [jane]


def test_session_pages_use_the_list(logged_in):
    jane, anna = _person("Jane"), _person("Anna")

    def add(person_id: str):
        return sessions_router.add_inventory_session(
            None, date_from="2026-01-01", date_to="2026-01-31", responsible_person_id=person_id,
            notes="", location_id="", fixed_asset_ids=[], fixed_asset_quantities=[],
        )

    assert "Responsible person is required." in add(" ").body.decode()
    assert "Selected responsible person does not exist." in add("nobody").body.decode()
    assert add(jane).status_code == 303
    (row,) = db.list_inventory_sessions()
    _set_status(row["id"], "Active")

    def save(person_id: str):
        return sessions_router.save_session_details(
            row["id"], None, date_from="2026-01-01", date_to="2026-01-31",
            responsible_person_id=person_id, notes="",
        )

    assert "does not exist" in save("nobody").body.decode()
    assert save(anna).status_code == 303
    assert _session_person(row["id"]) == (anna, "Anna")

    _set_status(row["id"], "Completed")
    db.delete_responsible_person(anna)
    _set_status(row["id"], "Active")
    page = sessions_router.count_inventory_session_page(
        row["id"], None, asset="", result="", tab="", notice="").body.decode()
    assert f'<option value="{anna}" selected>Anna (deleted)</option>' in page
    assert save(anna).status_code == 303
    listing = sessions_router.inventory_sessions_page(
        None, status="", responsible_person="", date_from="", date_to="", location_id="").body.decode()
    assert '<option value="Anna" >Anna</option>' in listing  # still possible to filter by


def test_names_on_existing_sessions_become_people():
    anna = _person("Anna")
    with db.db_session() as connection:
        for session_id, status, name in (("s1", "Completed", "ANNA"), ("s2", "Active", "Jānis"), ("s3", "Completed", "Marta")):
            connection.execute(
                "INSERT INTO inventory_sessions (id, date_from, date_to, status, responsible_person)"
                " VALUES (?, '2026-01-01', '2026-01-31', ?, ?)", (session_id, status, name))

    db.initialize_database()
    db.initialize_database()

    assert _names() == ["Anna", "Jānis", "Marta"]
    assert _session_person("s1") == (anna, "Anna")
    assert _session_person("s2")[0] is not None
