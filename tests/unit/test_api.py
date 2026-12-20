"""The public API (/api/v1) and the API keys page.

Requests go through the whole app, middleware included, because the key
chooses the tenant while the request is handled.
"""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import pytest

from app import db, main, tenancy
from app.repositories import audit_repository, tenants_repository
from app.services import api_keys_service, auth_service, tenant_service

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
         cookie: str | None = None, form: dict | None = None) -> Reply:
    """One HTTP request to the app, without a server."""
    path, _, query = path.partition("?")
    headers = [(b"host", b"testserver")]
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
    assert call("GET", "/api/v1/me", key).json() == {"key_name": "ERP", "access": "write", "organization": "Main organization"}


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
    assert results["summary"] == {"assets": 1, "matched": 0, "missing": 1, "extra": 0, "not_found": 0, "not_counted": 0}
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
