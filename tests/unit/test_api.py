"""The public API (/api/v1) and the API keys page.

Requests go through the whole app, middleware included, because the key
chooses the tenant while the request is handled.
"""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode

import pytest
from starlette.requests import Request

from app import db, main, tenancy
from app.repositories import audit_repository, tenants_repository
from app.api import account as account_api
from app.api import protection
from app.routers import api_keys as api_keys_router
from app.services import api_keys_service, auth_service, tenant_service
from app.services import session_results_service as results_svc
from tests.helpers import person_id

ADMIN = "admin@example.com"


@dataclass
class Reply:
    status: int
    headers: dict[str, str]
    content: bytes

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", "replace")

    def json(self) -> Any:
        return json.loads(self.content)


def call(method: str, path: str, key: str | None = None, body: Any = None, *,
         cookie: str | None = None, form: dict | None = None, headers: dict[str, str] | None = None) -> Reply:
    """One HTTP request to the app, without a server."""
    path, _, query = path.partition("?")
    extra_headers = headers or {}
    headers = [(b"host", b"testserver")]
    headers += [(name.lower().encode(), value.encode()) for name, value in extra_headers.items()]
    if form is not None:
        data = urlencode(form).encode()
        headers.append((b"content-type", b"application/x-www-form-urlencoded"))
    elif body is not None:
        data = json.dumps(body).encode()
        headers.append((b"content-type", b"application/json"))
    else:
        data = b""
    headers.append((b"content-length", str(len(data)).encode()))
    if key:
        headers.append((b"authorization", f"Bearer {key}".encode()))
    if cookie:
        headers.append((b"cookie", f"session_token={cookie}".encode()))
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "http",
             "path": path, "raw_path": path.encode(), "query_string": query.encode(), "root_path": "",
             "headers": headers, "server": ("testserver", 80), "client": ("127.0.0.1", 1)}
    sent: list[dict] = []
    incoming = [{"type": "http.request", "body": data, "more_body": False}]

    async def receive():
        if incoming:
            return incoming.pop(0)
        await asyncio.sleep(3600)

    async def send(message):
        sent.append(message)

    asyncio.run(main.app(scope, receive, send))
    start = next(m for m in sent if m["type"] == "http.response.start")
    return Reply(start["status"], {k.decode().lower(): v.decode() for k, v in start["headers"]},
                 b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body"))


@pytest.fixture(autouse=True)
def storage(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "app.db"))
    monkeypatch.setenv("UPLOADS_DIR", str(tmp_path / "uploads"))
    for name in ("ADMIN_EMAILS", "APP_ENV", "SMTP_HOST", "APP_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    auth_service.initialize_defaults()


def _key(access: str = "write", name: str = "ERP", tenant: tenancy.Tenant | None = None) -> str:
    with tenancy.use(tenant or tenancy.require()):
        return api_keys_service.create_key(name, access, ADMIN)[1]


@pytest.fixture
def key() -> str:
    return _key()


@pytest.fixture
def refs(key) -> dict[str, str]:
    """A category, a location and a person, created through the API."""
    return {
        "category_id": call("POST", "/api/v1/categories", key, {"name": "IT"}).json()["id"],
        "location_id": call("POST", "/api/v1/locations", key, {"name": "Riga office"}).json()["id"],
        "responsible_person_id": call("POST", "/api/v1/responsible-persons", key, {"name": "Anna"}).json()["id"],
    }


def _asset(key: str, refs: dict[str, str], **fields: Any) -> dict:
    body = {"name": "Laptop", "quantity": 2, "initial_value": 900.5, "registration_date": "2026-03-01", **refs, **fields}
    reply = call("POST", "/api/v1/fixed-assets", key, body)
    assert reply.status == 201, reply.text
    return reply.json()


# ---------------------------------------------------------------------------
# Keys
# ---------------------------------------------------------------------------


def test_requests_without_a_valid_key_are_refused(key) -> None:
    for sent in (None, "not-a-key", "fais_default.wrong", key[:-1]):
        reply = call("GET", "/api/v1/fixed-assets", sent)
        assert reply.status == 401
        assert reply.headers["www-authenticate"] == "Bearer"
        assert reply.json()["error"]["code"] in {"unauthorized", "invalid_key"}


def test_me_describes_the_key(key) -> None:
    assert call("GET", "/api/v1/me", key).json() == {"key_name": "ERP", "access": "write", "organization": "Main organization", "user_email": None}


def test_revoked_key_stops_working(key) -> None:
    with tenancy.use(tenancy.require()):
        key_id = api_keys_service.list_keys()[0]["id"]
        assert api_keys_service.revoke_key(key_id)
    assert call("GET", "/api/v1/me", key).status == 401


def test_only_a_hash_of_the_key_is_stored(key) -> None:
    secret = key.split(".", 1)[1]
    assert secret.encode() not in (tenancy.database_path(tenancy.DEFAULT_TENANT_ID)).read_bytes()


def test_read_only_key_can_read_but_not_change(refs) -> None:
    read_key = _key("read", "BI")
    assert call("GET", "/api/v1/categories", read_key).status == 200
    reply = call("POST", "/api/v1/categories", read_key, {"name": "Furniture"})
    assert reply.status == 403
    assert reply.json()["error"]["code"] == "read_only_key"


def test_key_of_a_suspended_tenant_stops_working() -> None:
    tenant, _ = tenant_service.create_tenant("Beta", "beta@example.com", ADMIN)
    beta_key = _key(tenant=tenant)
    assert call("GET", "/api/v1/me", beta_key).json()["organization"] == "Beta"
    tenant_service.set_suspended(tenant.id, True, ADMIN)
    assert call("GET", "/api/v1/me", beta_key).status == 401


def test_a_key_sees_only_its_own_tenant(key, refs) -> None:
    asset = _asset(key, refs, name="MAIN-ONLY asset")
    tenant, _ = tenant_service.create_tenant("Beta", "beta@example.com", ADMIN)
    beta_key = _key(tenant=tenant)
    assert call("GET", "/api/v1/fixed-assets", beta_key).json()["total"] == 0
    assert call("GET", f"/api/v1/fixed-assets/{asset['id']}", beta_key).status == 404
    assert call("GET", "/api/v1/categories", beta_key).json() == {"items": []}
    assert call("DELETE", f"/api/v1/fixed-assets/{asset['id']}", beta_key).status == 404
    assert call("GET", f"/api/v1/fixed-assets/{asset['id']}", key).status == 200


# ---------------------------------------------------------------------------
# Fixed assets
# ---------------------------------------------------------------------------


def test_create_read_update_and_delete_an_asset(key, refs) -> None:
    created = _asset(key, refs)
    assert created["category"] == {"id": refs["category_id"], "name": "IT"}
    assert created["location"]["name"] == "Riga office"
    assert created["responsible_person"]["name"] == "Anna"
    assert (created["quantity"], created["initial_value"], created["registration_date"]) == (2, 900.5, "2026-03-01")

    path = f"/api/v1/fixed-assets/{created['id']}"
    assert call("GET", path, key).json() == created

    updated = call("PATCH", path, key, {"quantity": 3, "location_id": None}).json()
    assert (updated["quantity"], updated["location"], updated["name"]) == (3, None, "Laptop")

    assert call("DELETE", path, key).status == 204
    assert call("GET", path, key).status == 404
    assert call("GET", "/api/v1/fixed-assets", key).json()["total"] == 0


def test_changes_are_in_the_audit_log_under_the_key(key, refs) -> None:
    created = _asset(key, refs)
    call("PATCH", f"/api/v1/fixed-assets/{created['id']}", key, {"quantity": 5})
    with tenancy.use(tenancy.require()):
        events = audit_repository.list_entity_events("asset", created["id"])
    assert [(e["event"], e["actor"]) for e in events] == [("asset.updated", 'API key "ERP"'), ("asset.created", 'API key "ERP"')]
    assert json.loads(events[0]["details"])["changes"] == {"quantity": [2, 5]}


def test_list_filters_and_pages(key, refs) -> None:
    other = call("POST", "/api/v1/categories", key, {"name": "Furniture"}).json()["id"]
    for i in range(5):
        _asset(key, refs, name=f"Laptop {i}")
    _asset(key, {**refs, "category_id": other}, name="Desk", initial_value=50)

    page = call("GET", "/api/v1/fixed-assets?page_size=2&page=3", key).json()
    assert (page["total"], page["page"], page["page_size"], len(page["items"])) == (6, 3, 2, 2)
    assert call("GET", "/api/v1/fixed-assets?category=Furniture", key).json()["total"] == 1
    assert call("GET", "/api/v1/fixed-assets?category=Furniture&category=IT", key).json()["total"] == 6
    assert call("GET", "/api/v1/fixed-assets?name=laptop%203", key).json()["items"][0]["name"] == "Laptop 3"
    assert call("GET", "/api/v1/fixed-assets?initial_value_to=100", key).json()["total"] == 1
    assert call("GET", "/api/v1/fixed-assets?location=(none)", key).json()["total"] == 0

    reply = call("GET", "/api/v1/fixed-assets?initial_value_from=abc", key)
    assert (reply.status, reply.json()["error"]["code"]) == (400, "invalid_filter")


@pytest.mark.parametrize(("change", "field"), [
    ({"name": ""}, "name"),
    ({"name": "x" * 101}, "name"),
    ({"quantity": -1}, "quantity"),
    ({"registration_date": "2026-02-30"}, "registration_date"),
    ({"category_id": "missing"}, "category_id"),
    ({"location_id": "missing"}, "location_id"),
    ({"responsible_person_id": "missing"}, "responsible_person_id"),
    ({"colour": "red"}, "colour"),
])
def test_invalid_assets_are_refused(key, refs, change, field) -> None:
    body = {"name": "Laptop", "quantity": 1, "initial_value": 1, "registration_date": "2026-03-01", **refs, **change}
    reply = call("POST", "/api/v1/fixed-assets", key, body)
    assert reply.status == 422, reply.text
    error = reply.json()["error"]
    assert error["code"] == "invalid_request"
    assert field in [detail["field"] for detail in error["details"]]
    assert call("GET", "/api/v1/fixed-assets", key).json()["total"] == 0


def test_update_refuses_null_for_required_fields(key, refs) -> None:
    created = _asset(key, refs)
    reply = call("PATCH", f"/api/v1/fixed-assets/{created['id']}", key, {"name": None})
    assert reply.status == 422
    assert reply.json()["error"]["details"] == [{"field": "name", "message": "May not be null."}]


# ---------------------------------------------------------------------------
# Categories, locations, responsible persons
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/api/v1/categories", "/api/v1/locations", "/api/v1/responsible-persons"])
def test_lookup_lists(key, path) -> None:
    created = call("POST", path, key, {"name": "First"})
    assert created.status == 201
    item = created.json()
    assert created.headers["location"] == f"{path}/{item['id']}"
    assert item["assets_count"] == 0

    duplicate = call("POST", path, key, {"name": "FIRST"})
    assert (duplicate.status, duplicate.json()["error"]["code"]) == (409, "name_taken")

    assert call("PATCH", f"{path}/{item['id']}", key, {"name": "Renamed"}).json()["name"] == "Renamed"
    assert [row["name"] for row in call("GET", path, key).json()["items"]] == ["Renamed"]
    assert call("POST", path, key, {"name": "  "}).status == 422

    assert call("DELETE", f"{path}/{item['id']}", key).status == 204
    assert call("GET", f"{path}/{item['id']}", key).status == 404


def test_lookups_in_use_cannot_be_deleted_and_renames_reach_assets(key, refs) -> None:
    asset = _asset(key, refs)
    for path, field in (("categories", "category_id"), ("locations", "location_id"),
                        ("responsible-persons", "responsible_person_id")):
        reply = call("DELETE", f"/api/v1/{path}/{refs[field]}", key)
        assert (reply.status, reply.json()["error"]["code"]) == (409, "in_use")
        assert call("GET", f"/api/v1/{path}/{refs[field]}", key).json()["assets_count"] == 1
    call("PATCH", f"/api/v1/responsible-persons/{refs['responsible_person_id']}", key, {"name": "Anna Bērziņa"})
    assert call("GET", f"/api/v1/fixed-assets/{asset['id']}", key).json()["responsible_person"]["name"] == "Anna Bērziņa"


# ---------------------------------------------------------------------------
# Inventory sessions
# ---------------------------------------------------------------------------


def test_sessions_and_results(key, refs) -> None:
    asset = _asset(key, refs)
    with tenancy.use(tenancy.require()):
        session_id = db.create_inventory_session(
            "2026-04-01", "2026-04-30", refs["responsible_person_id"], [(asset["id"], 0)], None, "Spring", None
        )["id"]
        db.update_inventory_session(session_id, "2026-04-01", "2026-04-30", "Active", notes="Spring")
        db.adjust_inventory_count(session_id, asset["id"], 1)

    listed = call("GET", "/api/v1/inventory-sessions?status=Active", key).json()["items"]
    assert [(s["id"], s["status"], s["notes"], s["assets_count"]) for s in listed] == [(session_id, "Active", "Spring", 1)]
    assert call("GET", "/api/v1/inventory-sessions?status=Completed", key).json()["items"] == []

    results = call("GET", f"/api/v1/inventory-sessions/{session_id}/results", key).json()
    assert results["session"]["id"] == session_id
    assert results["summary"] == {"assets": 1, "matched": 0, "missing": 1, "extra": 0, "not_found": 0, "not_counted": 0, "unknown_codes": 0}
    assert results["unknown_codes"] == []
    row = results["items"][0]
    assert (row["asset_id"], row["status"], row["expected"], row["counted"], row["difference"]) == (asset["id"], "missing", 2, 1, -1)
    assert row["difference_value"] == -900.5
    assert call("GET", "/api/v1/inventory-sessions/missing/results", key).status == 404
    assert call("POST", "/api/v1/inventory-sessions", key, {}).status == 405


# ---------------------------------------------------------------------------
# Errors and documentation
# ---------------------------------------------------------------------------


def test_unexpected_errors_are_json(key, monkeypatch) -> None:
    from app.api import assets

    def broken(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(assets.assets_repo, "count_assets", broken)
    reply = call("GET", "/api/v1/fixed-assets", key)
    assert reply.status == 500
    assert reply.json()["error"]["code"] == "server_error"
    assert "boom" not in reply.text


def test_documentation_is_public() -> None:
    spec = call("GET", "/api/v1/openapi.json").json()
    assert "/fixed-assets/{fixed_asset_id}" in spec["paths"]
    assert spec["components"]["securitySchemes"]["HTTPBearer"]["scheme"] == "bearer"
    assert call("GET", "/api/v1/docs").status == 200


# ---------------------------------------------------------------------------
# API keys page
# ---------------------------------------------------------------------------


def _login(email: str, password: str = "password123") -> str:
    with tenancy.use(tenancy.require()):
        return auth_service.login_user(email, password)[1]


def test_admins_create_and_revoke_keys_on_the_page() -> None:
    token = _login(ADMIN)
    page = call("POST", "/api-keys", cookie=token, form={"name": "Power BI", "access": "read"})
    assert page.status == 200
    assert page.headers["cache-control"] == "no-store"
    full_key = re.search(r'value="(fais_[^"]+)"', page.text).group(1)
    assert call("GET", "/api/v1/me", full_key).json()["access"] == "read"

    listing = call("GET", "/api-keys", cookie=token).text
    assert "Power BI" in listing and full_key not in listing

    key_id = re.search(r'/api-keys/([0-9a-f-]+)/revoke', listing).group(1)
    call("POST", f"/api-keys/{key_id}/revoke", cookie=token, form={})
    assert call("GET", "/api/v1/me", full_key).status == 401


def test_only_admins_see_the_keys_page() -> None:
    code = tenants_repository.get_by_id(tenancy.DEFAULT_TENANT_ID)["join_code"]
    user, _, error = auth_service.register_user("user@example.com", "password123", "password123", code)
    assert error is None
    with tenancy.use(tenancy.require()):
        db.approve_user(user["id"], db.get_user_by_email(ADMIN)["id"])
    reply = call("GET", "/api-keys", cookie=_login("user@example.com"))
    assert reply.status == 403
    assert call("POST", "/api-keys", cookie=_login("user@example.com"), form={"name": "x", "access": "write"}).status == 403


# ---------------------------------------------------------------------------
# Syncing: changed_since, deletions, external ids, bulk
# ---------------------------------------------------------------------------


def _tick() -> None:
    """Change times have millisecond precision: make the next change later."""
    time.sleep(0.01)


def _changed(key: str, path: str, since: str, **params: str) -> list[dict]:
    query = urlencode({"changed_since": since, **params})
    return call("GET", f"/api/v1/{path}?{query}", key).json()["items"]


def test_changed_since_returns_only_changes_oldest_first(key, refs) -> None:
    first, second, third = (_asset(key, refs, name=name) for name in ("First", "Second", "Third"))
    _tick()
    since = datetime.now(timezone.utc).isoformat()
    _tick()
    call("PATCH", f"/api/v1/fixed-assets/{third['id']}", key, {"quantity": 9})
    _tick()
    call("PATCH", f"/api/v1/fixed-assets/{first['id']}", key, {"quantity": 9})

    changed = _changed(key, "fixed-assets", since)
    assert [a["name"] for a in changed] == ["Third", "First"]
    assert changed[0]["updated_at"] < changed[1]["updated_at"]
    # The last updated_at as the next starting point: that record comes again, nothing older.
    assert [a["name"] for a in _changed(key, "fixed-assets", changed[-1]["updated_at"])] == ["First"]
    # A time without a zone is UTC; another zone is converted.
    local = datetime.fromisoformat(since).astimezone(timezone(timedelta(hours=2))).isoformat()
    assert len(_changed(key, "fixed-assets", local)) == 2
    assert len(_changed(key, "fixed-assets", since.replace("+00:00", ""))) == 2
    assert call("GET", "/api/v1/fixed-assets?changed_since=yesterday", key).status == 422


def test_deletions_are_visible_when_asked_for(key, refs) -> None:
    asset = _asset(key, refs)
    since = asset["updated_at"]
    _tick()
    call("DELETE", f"/api/v1/fixed-assets/{asset['id']}", key)

    assert _changed(key, "fixed-assets", since) == []
    [deleted] = _changed(key, "fixed-assets", since, include_deleted="true")
    assert (deleted["id"], deleted["deleted"]) == (asset["id"], True)
    assert deleted["updated_at"] > since
    assert call("GET", "/api/v1/fixed-assets?include_deleted=true", key).json()["total"] == 1


def test_renames_and_page_edits_count_as_changes(key, refs) -> None:
    asset = _asset(key, refs)
    for path, field in (("locations", "location_id"), ("categories", "category_id"),
                        ("responsible-persons", "responsible_person_id")):
        before = call("GET", f"/api/v1/fixed-assets/{asset['id']}", key).json()["updated_at"]
        _tick()
        call("PATCH", f"/api/v1/{path}/{refs[field]}", key, {"name": f"Renamed {path}"})
        after = call("GET", f"/api/v1/fixed-assets/{asset['id']}", key).json()
        assert after["updated_at"] > before, path

    _tick()
    with tenancy.use(tenancy.require()):
        row = db.get_fixed_asset_by_id(asset["id"])
        db.update_fixed_asset(asset["id"], "Edited on the page", row["category_id"], 1, 1.0,
                              row["responsible_person_id"], "2026-03-01", location_id=row["location_id"])
        edited = db.get_fixed_asset_by_id(asset["id"])
        assert edited["updated_at"] > after["updated_at"]
        assert edited["external_id"] == row["external_id"]  # the pages leave it alone
        # Starting the app again changes nothing.
        db.initialize_database()
        assert db.get_fixed_asset_by_id(asset["id"])["updated_at"] == edited["updated_at"]


def test_lookup_lists_show_changes_and_deletions(key) -> None:
    kept = call("POST", "/api/v1/locations", key, {"name": "Kept"}).json()
    gone = call("POST", "/api/v1/locations", key, {"name": "Gone"}).json()
    _tick()
    call("DELETE", f"/api/v1/locations/{gone['id']}", key)

    assert [row["name"] for row in call("GET", "/api/v1/locations", key).json()["items"]] == ["Kept"]
    changed = _changed(key, "locations", kept["updated_at"], include_deleted="true")
    assert [(row["name"], row["deleted"]) for row in changed] == [("Kept", False), ("Gone", True)]
    assert changed[1]["assets_count"] == 0


def test_external_ids(key, refs) -> None:
    asset = _asset(key, refs, external_id=" INV-001 ")
    assert asset["external_id"] == "INV-001"
    found = call("GET", "/api/v1/fixed-assets?external_id=INV-001", key).json()["items"]
    assert [a["id"] for a in found] == [asset["id"]]

    # Sending the same create again makes no second asset, and says which one has it.
    again = call("POST", "/api/v1/fixed-assets", key, {**refs, "name": "Laptop", "quantity": 2, "initial_value": 1,
                                                        "registration_date": "2026-03-01", "external_id": "INV-001"})
    assert again.status == 409
    assert again.json()["error"]["code"] == "external_id_taken"
    assert again.json()["error"]["details"][0]["existing_id"] == asset["id"]
    assert call("GET", "/api/v1/fixed-assets", key).json()["total"] == 1

    other = _asset(key, refs, name="Other", external_id="INV-002")
    assert call("PATCH", f"/api/v1/fixed-assets/{other['id']}", key, {"external_id": "INV-001"}).status == 409
    assert call("PATCH", f"/api/v1/fixed-assets/{other['id']}", key, {"external_id": None}).json()["external_id"] is None
    assert call("PATCH", f"/api/v1/fixed-assets/{other['id']}", key, {"name": "Renamed"}).json()["external_id"] is None

    # A deleted asset's id can be used again.
    call("DELETE", f"/api/v1/fixed-assets/{asset['id']}", key)
    assert call("PATCH", f"/api/v1/fixed-assets/{other['id']}", key, {"external_id": "INV-001"}).status == 200

    page = call("GET", f"/fixed-assets/id/{other['id']}", cookie=_login(ADMIN)).text
    assert "External ID" in page and "INV-001" in page


def _bulk_item(refs: dict[str, str], name: str, external_id: str | None = None, **fields: Any) -> dict:
    return {"name": name, "quantity": 1, "initial_value": 10, "registration_date": "2026-05-01",
            "external_id": external_id, **refs, **fields}


def test_bulk_creates_and_updates_by_external_id(key, refs) -> None:
    existing = _asset(key, refs, name="Old name", external_id="ERP-1", quantity=1)
    reply = call("POST", "/api/v1/fixed-assets/bulk", key, {"items": [
        _bulk_item(refs, "New name", "ERP-1", quantity=7, initial_value=900.5, registration_date="2026-03-01"),
        _bulk_item(refs, "Brand new", "ERP-2"),
        _bulk_item(refs, "No external id"),
    ]})
    assert reply.status == 200, reply.text
    result = reply.json()
    assert (result["created"], result["updated"]) == (2, 1)
    assert [item["name"] for item in result["items"]] == ["New name", "Brand new", "No external id"]
    assert result["items"][0]["id"] == existing["id"]
    assert result["items"][0]["quantity"] == 7

    with tenancy.use(tenancy.require()):
        updated = audit_repository.list_entity_events("asset", existing["id"])[0]
        created = audit_repository.list_events({"event": "asset.created"}, limit=10)
    assert (updated["event"], updated["actor"]) == ("asset.updated", 'API key "ERP"')
    assert json.loads(updated["details"])["changes"] == {"name": ["Old name", "New name"], "quantity": [1, 7]}
    assert len(created) == 3


def test_bulk_saves_nothing_when_an_item_is_invalid(key, refs) -> None:
    reply = call("POST", "/api/v1/fixed-assets/bulk", key, {"items": [
        _bulk_item(refs, "Fine", "A"),
        _bulk_item(refs, "Bad category", category_id="missing"),
        _bulk_item(refs, "Twice", "A"),
    ]})
    assert reply.status == 422
    fields = {detail["field"] for detail in reply.json()["error"]["details"]}
    assert fields == {"items.1.category_id", "items.0.external_id", "items.2.external_id"}
    assert call("GET", "/api/v1/fixed-assets", key).json()["total"] == 0

    # Fields of the wrong form are reported first, before what they refer to is checked.
    reply = call("POST", "/api/v1/fixed-assets/bulk", key, {"items": [
        _bulk_item(refs, "Bad category", category_id="missing"), _bulk_item(refs, "", quantity=-1)]})
    assert {d["field"] for d in reply.json()["error"]["details"]} == {"items.1.name", "items.1.quantity"}

    assert call("POST", "/api/v1/fixed-assets/bulk", key, {"items": []}).status == 422
    too_many = {"items": [_bulk_item(refs, f"Asset {i}") for i in range(1001)]}
    assert call("POST", "/api/v1/fixed-assets/bulk", key, too_many).status == 422
    assert call("POST", "/api/v1/fixed-assets/bulk", _key("read", "BI"), {"items": [_bulk_item(refs, "x")]}).status == 403


def test_older_databases_get_change_times_and_external_ids(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "old.db"))
    with tenancy.use(tenancy.require()):
        db.initialize_database()
        category = db.create_fixed_asset_category("IT")["id"]
        asset = db.create_fixed_asset("Old asset", category, 1, 1.0, person_id("Jane"), "2026-01-01")["id"]
        connection = sqlite3.connect(tmp_path / "old.db")
        for table in db.CHANGE_TRACKED_TABLES:
            connection.execute(f"DROP TRIGGER trg_{table}_inserted")
            connection.execute(f"DROP TRIGGER trg_{table}_updated")
            connection.execute(f"DROP INDEX idx_{table}_updated_at")
            connection.execute(f"ALTER TABLE {table} DROP COLUMN updated_at")
        connection.execute("DROP TRIGGER trg_locations_renamed_touch_assets")
        connection.execute("DROP INDEX ux_fixed_assets_active_external_id")
        connection.execute("ALTER TABLE fixed_assets DROP COLUMN external_id")
        connection.commit()
        connection.close()

        db.initialize_database()
        row = db.get_fixed_asset_by_id(asset)
        assert row["updated_at"] and row["external_id"] is None
        _tick()
        db.update_fixed_asset_category(category, "Computers")
        assert db.get_fixed_asset_by_id(asset)["updated_at"] > row["updated_at"]
        assert all(r["updated_at"] for r in db.list_lookup_rows("fixed_asset_categories"))


# ---------------------------------------------------------------------------
# Counting
# ---------------------------------------------------------------------------


@pytest.fixture
def counting(key, refs) -> dict[str, Any]:
    """A New session with two assets at the Riga office, and a third asset elsewhere."""
    store = call("POST", "/api/v1/locations", key, {"name": "Store"}).json()["id"]
    laptop = _asset(key, refs, name="Laptop", quantity=2)
    chair = _asset(key, refs, name="Chair", quantity=1)
    desk = _asset(key, {**refs, "location_id": store}, name="Desk", quantity=1)
    with tenancy.use(tenancy.require()):
        session_id = db.create_inventory_session(
            "2026-06-01", "2026-06-30", refs["responsible_person_id"],
            [(laptop["id"], 0), (chair["id"], 0)], None, "", None,
        )["id"]
    return {"session": session_id, "laptop": laptop, "chair": chair, "desk": desk, "store": store, **refs}


def _count(key: str, session_id: str, **body: Any) -> Reply:
    return call("POST", f"/api/v1/inventory-sessions/{session_id}/counts", key, body)


def test_count_a_session_from_start_to_finish(key, counting) -> None:
    session_id, laptop = counting["session"], counting["laptop"]
    base = f"/api/v1/inventory-sessions/{session_id}"
    assert _count(key, session_id, code=laptop["id"]).json()["error"]["code"] == "session_not_active"

    assert call("POST", f"{base}/start", key).json()["status"] == "Active"
    located = call("PUT", f"{base}/active-location", key, {"location_id": counting["location_id"]}).json()
    assert located["location"]["name"] == "Riga office"

    items = call("GET", f"{base}/assets", key).json()["items"]
    assert [(a["name"], a["registered_here"], a["status"], a["expected"]) for a in items] == [
        ("Chair", True, "notcounted", 1), ("Laptop", True, "notcounted", 2)]

    # Scanning the label adds one; the short id works too; a quantity sets it.
    first = _count(key, session_id, code=f"https://assets.example.com/fixed-assets/id/{laptop['id']}").json()
    assert (first["result"], first["asset"]["counted"], first["asset"]["status"]) == ("counted", 1, "missing")
    second = _count(key, session_id, code=laptop["id"][:8]).json()
    assert (second["asset"]["counted_here"], second["asset"]["status"]) == (2, "matched")
    assert _count(key, session_id, code=laptop["id"], quantity=3).json()["asset"]["status"] == "extra"
    assert _count(key, session_id, code=laptop["id"], delta=-1).json()["asset"]["counted"] == 2

    marked = _count(key, session_id, code=counting["chair"]["id"], not_found=True).json()
    assert (marked["asset"]["counted"], marked["asset"]["status"]) == (0, "notfound")

    # An asset from another location is added where it was found.
    found = _count(key, session_id, code=counting["desk"]["id"]).json()
    assert (found["result"], found["found_elsewhere"], found["asset"]["counted_here"]) == ("added", True, 1)
    assert found["asset"]["counts"] == [{"location": {"id": counting["location_id"], "name": "Riga office"}, "quantity": 1}]

    completed = call("POST", f"{base}/complete", key, {"reason": "All rooms checked"}).json()
    assert completed["status"] == "Completed"
    assert _count(key, session_id, code=laptop["id"]).status == 409

    summary = call("GET", f"{base}/results", key).json()["summary"]
    assert summary == {"assets": 3, "matched": 2, "missing": 0, "extra": 0, "not_found": 1, "not_counted": 0, "unknown_codes": 0}
    # The register keeps its quantities.
    assert call("GET", f"/api/v1/fixed-assets/{laptop['id']}", key).json()["quantity"] == 2


def test_counting_is_audited_under_the_key(key, counting) -> None:
    session_id = counting["session"]
    base = f"/api/v1/inventory-sessions/{session_id}"
    call("POST", f"{base}/start", key)
    _count(key, session_id, code=counting["laptop"]["id"])
    call("POST", f"{base}/complete", key, {"reason": "Done"})

    with tenancy.use(tenancy.require()):
        events = audit_repository.list_entity_events("inventory_session", session_id)
        timeline = results_svc.build_results(db.get_inventory_session_by_id(session_id))["timeline"]
    assert [(e["event"], e["actor"]) for e in events] == [
        ("inventory_session.completed", 'API key "ERP"'),
        ("inventory_session.count_changed", 'API key "ERP"'),
        ("inventory_session.started", 'API key "ERP"'),
    ]
    details = {entry["what"]: entry["detail"] for entry in timeline}
    assert details["Started"] == 'by API key "ERP"'
    assert details["Completed"].startswith('by API key "ERP"')


@pytest.mark.parametrize(("body", "status", "code"), [
    ({"code": "no-such-asset"}, 422, "asset_not_found"),
    ({"code": "00000000-0000-0000-0000-000000000000"}, 422, "asset_not_found"),
    ({"code": "x", "delta": 1, "quantity": 2}, 422, "invalid_request"),
    ({"code": "x", "delta": 0}, 422, "invalid_request"),
    ({"code": "x", "quantity": -1}, 422, "invalid_request"),
    ({"code": ""}, 422, "invalid_request"),
])
def test_count_errors(key, counting, body, status, code) -> None:
    call("POST", f"/api/v1/inventory-sessions/{counting['session']}/start", key)
    reply = _count(key, counting["session"], **body)
    assert (reply.status, reply.json()["error"]["code"]) == (status, code)


def test_count_errors_about_the_session_and_its_assets(key, counting) -> None:
    session_id = counting["session"]
    call("POST", f"/api/v1/inventory-sessions/{session_id}/start", key)
    assert _count(key, session_id, code=counting["desk"]["id"], delta=-1).json()["error"]["code"] == "not_in_session"
    assert _count(key, session_id, code=counting["laptop"]["id"], delta=-1).json()["error"]["code"] == "nothing_counted_here"
    call("DELETE", f"/api/v1/fixed-assets/{counting['desk']['id']}", key)
    assert _count(key, session_id, code=counting["desk"]["id"]).json()["error"]["code"] == "asset_deleted"
    assert _count(key, "missing", code=counting["laptop"]["id"]).status == 404
    assert _count(_key("read", "BI"), session_id, code=counting["laptop"]["id"]).status == 403


def test_status_changes_follow_the_rules(key, counting) -> None:
    base = f"/api/v1/inventory-sessions/{counting['session']}"
    reply = call("POST", f"{base}/complete", key, {"reason": "Too early"})
    assert (reply.status, reply.json()["error"]["code"]) == (409, "invalid_transition")
    assert call("POST", f"{base}/cancel", key, {}).status == 422
    assert call("POST", f"{base}/cancel", key, {"reason": " "}).status == 409  # blank after trimming
    assert call("POST", f"{base}/cancel", key, {"reason": "Wrong dates"}).json()["status"] == "Cancelled"
    assert call("POST", f"{base}/start", key).status == 409
    assert call("PUT", f"{base}/active-location", key, {"location_id": None}).json()["error"]["code"] == "session_closed"
    assert call("POST", "/api/v1/inventory-sessions/missing/start", key).status == 404


def test_active_location_must_exist(key, counting) -> None:
    base = f"/api/v1/inventory-sessions/{counting['session']}"
    reply = call("PUT", f"{base}/active-location", key, {"location_id": "missing"})
    assert (reply.status, reply.json()["error"]["details"][0]["field"]) == (422, "location_id")
    assert call("PUT", f"{base}/active-location", key, {"location_id": counting["store"]}).json()["location"]["name"] == "Store"
    assert call("PUT", f"{base}/active-location", key, {"location_id": None}).json()["location"] is None


# ---------------------------------------------------------------------------
# For a phone app: connect by QR code, location labels, unknown codes
# ---------------------------------------------------------------------------


def test_a_new_key_comes_with_a_qr_code_to_connect_a_phone() -> None:
    page = call("POST", "/api-keys", cookie=_login(ADMIN), form={"name": "Scanner", "access": "write"})
    assert 'class="new-key-qr-code"' in page.text and "<svg" in page.text
    assert json.loads(api_keys_router.connect_code("https://x.example/api/v1", "fais_t.s")) == {
        "api_url": "https://x.example/api/v1", "key": "fais_t.s"}
    # The QR code is shown with the key only, never again.
    assert "new-key-qr-code" not in call("GET", "/api-keys", cookie=_login(ADMIN)).text


def test_scanning_a_location_label_switches_the_active_location(key, counting) -> None:
    session_id, store = counting["session"], counting["store"]
    base = f"/api/v1/inventory-sessions/{session_id}"
    label = f"https://assets.example.com/locations/id/{store}"
    assert _count(key, session_id, code=label).json()["error"]["code"] == "session_not_active"

    call("POST", f"{base}/start", key)
    switched = _count(key, session_id, code=label).json()
    assert (switched["result"], switched["asset"], switched["location"]["name"]) == ("location_changed", None, "Store")
    assert switched["message"] == "Now counting at Store."
    assert call("GET", base, key).json()["location"]["id"] == store

    desk = _count(key, session_id, code=counting["desk"]["id"]).json()
    assert desk["asset"]["counts"][0]["location"]["name"] == "Store"

    gone = call("POST", "/api/v1/locations", key, {"name": "Basement"}).json()["id"]
    call("DELETE", f"/api/v1/locations/{gone}", key)
    reply = _count(key, session_id, code=f"https://assets.example.com/locations/id/{gone}")
    assert (reply.status, reply.json()["error"]["code"]) == (422, "location_not_found")


def test_unknown_codes_are_noted_and_reported(key, counting) -> None:
    session_id = counting["session"]
    base = f"/api/v1/inventory-sessions/{session_id}"
    note = {"code": "FA-09971", "note": "Grey desk, old label"}
    assert call("POST", f"{base}/unknown-codes", key, note).json()["error"]["code"] == "session_not_active"

    call("POST", f"{base}/start", key)
    call("PUT", f"{base}/active-location", key, {"location_id": counting["location_id"]})
    first = call("POST", f"{base}/unknown-codes", key, note)
    assert first.status == 201
    noted = first.json()
    assert (noted["code"], noted["times"], noted["location"]["name"], noted["noted_by"]) == (
        "FA-09971", 1, "Riga office", 'API key "ERP"')
    again = call("POST", f"{base}/unknown-codes", key, {"code": "FA-09971"}).json()
    assert (again["id"], again["times"], again["note"]) == (noted["id"], 2, "Grey desk, old label")

    known = call("POST", f"{base}/unknown-codes", key, {"code": counting["laptop"]["id"]})
    assert (known.status, known.json()["error"]["code"]) == (409, "known_code")
    assert known.json()["error"]["details"][0]["existing_id"] == counting["laptop"]["id"]
    assert call("POST", f"{base}/unknown-codes", _key("read", "BI"), note).status == 403

    other = call("POST", f"{base}/unknown-codes", key, {"code": "typo"}).json()
    assert [c["code"] for c in call("GET", f"{base}/unknown-codes", key).json()["items"]] == ["typo", "FA-09971"]
    assert call("DELETE", f"{base}/unknown-codes/{other['id']}", key).status == 204
    assert call("DELETE", f"{base}/unknown-codes/{other['id']}", key).status == 404

    results = call("GET", f"{base}/results", key).json()
    assert results["summary"]["unknown_codes"] == 1
    assert [c["code"] for c in results["unknown_codes"]] == ["FA-09971"]

    call("POST", f"{base}/complete", key, {"reason": "Done"})
    assert call("DELETE", f"{base}/unknown-codes/{noted['id']}", key).status == 409
    page = call("GET", f"/inventory-sessions/id/{session_id}", cookie=_login(ADMIN)).text
    assert "Unknown codes" in page and "FA-09971" in page and "Grey desk, old label" in page


def test_location_labels_on_the_pages(key, counting) -> None:
    token = _login(ADMIN)
    store = counting["store"]
    sheet = call("GET", "/locations/labels.pdf", cookie=token)
    assert (sheet.status, sheet.headers["content-type"]) == (200, "application/pdf")
    assert sheet.content.startswith(b"%PDF")
    assert call("GET", f"/locations/id/{store}/label.pdf", cookie=token).content.startswith(b"%PDF")
    assert 'href="/locations/labels.pdf"' in call("GET", "/locations", cookie=token).text

    opened = call("GET", f"/locations/id/{store}", cookie=token)
    assert (opened.status, opened.headers["location"]) == (303, "/fixed-assets?location=Store")

    # On the counting page, scanning the label switches the location.
    session_id = counting["session"]
    call("POST", f"/api/v1/inventory-sessions/{session_id}/start", key)
    reply = call("POST", f"/inventory-sessions/id/{session_id}/count", cookie=token,
                 form={"code": f"http://testserver/locations/id/{store}"})
    assert reply.status == 303 and reply.headers["location"].endswith("/count?notice=location")
    assert call("GET", f"/api/v1/inventory-sessions/{session_id}", key).json()["location"]["name"] == "Store"


# ---------------------------------------------------------------------------
# Signing in from a phone, safe retries, HTTPS
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _no_failed_sign_ins():
    account_api.reset_failures()
    yield
    account_api.reset_failures()


def _counter() -> int:
    """An approved, ordinary user: counter@example.com."""
    code = tenants_repository.get_by_id(tenancy.DEFAULT_TENANT_ID)["join_code"]
    user, _, error = auth_service.register_user("counter@example.com", "password123", "password123", code)
    assert error is None
    with tenancy.use(tenancy.require()):
        db.approve_user(user["id"], db.get_user_by_email(ADMIN)["id"])
    return int(user["id"])


def _sign_in(email: str = "counter@example.com", password: str = "password123", device: str = "Anna's phone") -> Reply:
    return call("POST", "/api/v1/auth/sign-in", None, {"email": email, "password": password, "device_name": device})


def test_users_sign_in_from_a_phone_and_count_under_their_name(key, counting) -> None:
    _counter()
    signed_in = _sign_in()
    assert signed_in.status == 201, signed_in.text
    phone = signed_in.json()["key"]
    assert signed_in.json()["user_email"] == "counter@example.com"
    assert call("GET", "/api/v1/me", phone).json() == {
        "key_name": "Anna's phone", "access": "write", "organization": "Main organization",
        "user_email": "counter@example.com"}

    session_id = counting["session"]
    base = f"/api/v1/inventory-sessions/{session_id}"
    assert call("POST", f"{base}/start", phone).json()["status"] == "Active"
    _count(phone, session_id, code=counting["laptop"]["id"])
    with tenancy.use(tenancy.require()):
        people = results_svc.build_results(db.get_inventory_session_by_id(session_id))["counted_by"]
        started_by = db.get_inventory_session_by_id(session_id)["started_by_email"]
    assert [p["name"] for p in people] == ["counter@example.com"]
    assert started_by == "counter@example.com"

    page = call("GET", "/api-keys", cookie=_login(ADMIN)).text
    assert "Anna&#39;s phone" in page and "counter@example.com" in page
    # Device sign-ins aren't listed as keys.
    with tenancy.use(tenancy.require()):
        assert [k["name"] for k in api_keys_service.list_keys()] == ["ERP"]

    assert call("POST", "/api/v1/auth/sign-out", phone).status == 204
    assert call("GET", "/api/v1/me", phone).status == 401
    assert call("POST", "/api/v1/auth/sign-out", key).json()["error"]["code"] == "not_a_sign_in"


def test_a_deactivated_users_phone_stops_working() -> None:
    user_id = _counter()
    phone = _sign_in().json()["key"]
    with tenancy.use(tenancy.require()):
        assert auth_service.deactivate_account(db.get_user_by_email(ADMIN), user_id) is None
    assert call("GET", "/api/v1/me", phone).status == 401
    assert _sign_in().json()["error"]["code"] == "sign_in_failed"


def test_failed_sign_ins_are_limited() -> None:
    _counter()
    for _ in range(account_api.MAX_FAILURES):
        reply = _sign_in(password="wrong-password")
        assert (reply.status, reply.json()["error"]["code"]) == (401, "sign_in_failed")
    blocked = _sign_in()
    assert (blocked.status, blocked.json()["error"]["code"]) == (429, "too_many_attempts")
    assert int(blocked.headers["retry-after"]) > 0


def test_a_retried_request_is_done_once(key, refs) -> None:
    body = {"name": "Printer", "quantity": 1, "initial_value": 100, "registration_date": "2026-03-01", **refs}
    retry = {"Idempotency-Key": "create-printer-1"}
    first = call("POST", "/api/v1/fixed-assets", key, body, headers=retry)
    again = call("POST", "/api/v1/fixed-assets", key, body, headers=retry)
    assert (first.status, again.status) == (201, 201)
    assert again.json()["id"] == first.json()["id"]
    assert again.headers["idempotent-replayed"] == "true" and "idempotent-replayed" not in first.headers
    assert call("GET", "/api/v1/fixed-assets?search=Printer", key).json()["total"] == 1

    other = call("POST", "/api/v1/fixed-assets", key, {**body, "name": "Scanner"}, headers=retry)
    assert (other.status, other.json()["error"]["code"]) == (422, "idempotency_key_reused")
    # Keys are per API key: another client may use the same one.
    assert call("POST", "/api/v1/fixed-assets", _key(name="Other"), body, headers=retry).json()["id"] != first.json()["id"]
    too_long = call("POST", "/api/v1/fixed-assets", key, body, headers={"Idempotency-Key": "x" * 256})
    assert too_long.status == 422


def test_a_retried_count_counts_once(key, counting) -> None:
    session_id = counting["session"]
    call("POST", f"/api/v1/inventory-sessions/{session_id}/start", key)
    path = f"/api/v1/inventory-sessions/{session_id}/counts"
    for _ in range(3):
        reply = call("POST", path, key, {"code": counting["laptop"]["id"]}, headers={"Idempotency-Key": "scan-1"})
        assert reply.json()["asset"]["counted"] == 1
    assert call("POST", path, key, {"code": counting["laptop"]["id"]}, headers={"Idempotency-Key": "scan-2"}).json()["asset"]["counted"] == 2


def test_production_needs_https(monkeypatch) -> None:
    def request(scheme: str, host: str) -> Request:
        return Request({"type": "http", "method": "GET", "path": "/me", "headers": [], "scheme": scheme,
                        "server": ("x", 443), "client": (host, 1), "query_string": b""})

    assert not protection.https_required(request("http", "203.0.113.5"))  # development
    monkeypatch.setenv("APP_ENV", "production")
    assert protection.https_required(request("http", "203.0.113.5"))
    assert not protection.https_required(request("https", "203.0.113.5"))
    assert not protection.https_required(request("http", "127.0.0.1"))  # health checks on the machine
    monkeypatch.setenv("API_ALLOW_HTTP", "1")
    assert not protection.https_required(request("http", "203.0.113.5"))
