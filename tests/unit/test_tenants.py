"""Tenants: no data crosses between them, and how they are created, joined and suspended.

Most tests send real requests through the whole app, middleware included, because
choosing the tenant is part of handling a request.
"""

from __future__ import annotations

import asyncio
import re
import sqlite3
import threading
from dataclasses import dataclass
from urllib.parse import urlencode

import pytest

from app import db, main, tenancy
from app.repositories import auth_repository
from app.repositories import tenants_repository as tenants_repo
from app.services import auth_service, email_service, tenant_service

PLATFORM_ADMIN = "admin@example.com"


@dataclass
class Reply:
    status: int
    headers: dict[str, str]
    content: bytes

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", "replace")


def request(method: str, path: str, token: str | None = None, form: dict | None = None) -> Reply:
    """One HTTP request to the app, without a server."""
    path, _, query = path.partition("?")
    body = urlencode(form or {}, doseq=True).encode()
    headers = [(b"host", b"testserver"), (b"content-type", b"application/x-www-form-urlencoded"),
               (b"content-length", str(len(body)).encode())]
    if token:
        headers.append((b"cookie", f"session_token={token}".encode()))
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "http",
             "path": path, "raw_path": path.encode(), "query_string": query.encode(), "root_path": "",
             "headers": headers, "server": ("testserver", 80), "client": ("127.0.0.1", 1)}
    sent: list[dict] = []
    incoming = [{"type": "http.request", "body": body, "more_body": False}]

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


@pytest.fixture
def platform_token() -> str:
    with tenancy.use(tenancy.require()):
        return auth_service.login_user(PLATFORM_ADMIN, "password123")[1]


def _tenant(name: str, email: str) -> tuple[tenancy.Tenant, str]:
    """(tenant, login token of its administrator), through the invitation link."""
    tenant, path = tenant_service.create_tenant(name, email, PLATFORM_ADMIN)
    link_token = path.removeprefix("/reset-password/")
    with tenancy.use(tenant):
        user, error, _ = auth_service.reset_password(link_token, "secret", "secret")
        assert error is None
        return tenant, auth_service.login_after_reset(link_token, user)


def _fill(tenant: tenancy.Tenant, tag: str) -> dict[str, str]:
    """One of everything, with names that contain the tag."""
    with tenancy.use(tenant):
        category = db.create_fixed_asset_category(f"{tag}-category")["id"]
        location = db.create_location(f"{tag}-location")["id"]
        person = db.create_responsible_person(f"{tag}-person")["id"]
        image = "0123456789abcdef" * 2 + ".png"
        folder = tenancy.uploads_dir(tenant.id) / "fixed-assets"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / image).write_bytes(tag.encode())
        asset = db.create_fixed_asset(
            f"{tag}-asset", category, 1, 10.0, person, "2026-01-01", f"fixed-assets/{image}", location)["id"]
        session = db.create_inventory_session("2026-01-01", "2026-01-31", person, [(asset, 0)], None, f"{tag}-notes", location)["id"]
        db.update_inventory_session(session, "2026-01-01", "2026-01-31", "Active", notes=f"{tag}-notes")
    return {"category_id": category, "location_id": location, "person_id": person, "fixed_asset_id": asset,
            "session_id": session, "image": image}


@pytest.fixture
def two_tenants():
    alpha, alpha_token = _tenant("Alpha", "alpha@example.com")
    beta, beta_token = _tenant("Beta", "beta@example.com")
    return alpha, alpha_token, _fill(alpha, "ALPHADATA"), beta, beta_token, _fill(beta, "BETADATA")


def _paths(method: str, ids: dict[str, str]) -> list[str]:
    """Every route of the app for this method, with the ids filled in."""
    values = {**ids, "filename": ids["image"], "user_id": "1", "tenant_id": "default", "token": "x", "join_code": "x",
              "key_id": "x"}
    paths = [path for path, methods in main.app.openapi()["paths"].items() if method.lower() in methods]
    return sorted(re.sub(r"\{(\w+)\}", lambda match: values[match.group(1)], path) for path in paths)


# ---------------------------------------------------------------------------
# Isolation
# ---------------------------------------------------------------------------


def test_no_page_shows_another_tenants_data(two_tenants):
    _, alpha_token, alpha_ids, _, beta_token, _ = two_tenants
    paths = _paths("GET", alpha_ids)
    assert len(paths) > 30
    own_hits = 0
    for path in paths:
        if path == "/logout":
            continue
        own_hits += "ALPHADATA" in request("GET", path, alpha_token).text
        other = request("GET", path, beta_token)
        assert other.status < 500, path
        assert "ALPHADATA" not in other.text and "alpha@example.com" not in other.text, path
        anonymous = request("GET", path)
        assert "ALPHADATA" not in anonymous.text and "BETADATA" not in anonymous.text, path
    assert own_hits > 15  # the owner does see the data on those same pages


def _dump(tenant: tenancy.Tenant) -> list[str]:
    """The tenant's data, without logins and the audit log."""
    connection = sqlite3.connect(tenancy.database_path(tenant.id))
    lines = [line for line in connection.iterdump()
             if not re.match(r'INSERT INTO "(sessions|audit_events|sqlite_sequence)"', line)]
    connection.close()
    return lines


def test_no_action_changes_another_tenants_data(two_tenants):
    alpha, _, alpha_ids, _, beta_token, _ = two_tenants
    before = _dump(alpha)
    central_before = tuple(tenants_repo.get_by_id(alpha.id))
    ids = alpha_ids
    form = {
        "name": "HACKED", "code": ids["fixed_asset_id"], "asset_id": ids["fixed_asset_id"], "quantity": "7", "delta": "5",
        "category_id": ids["category_id"], "location_id": ids["location_id"], "responsible_person_id": ids["person_id"],
        "initial_value": "1", "registration_date": "2026-01-01", "date_from": "2026-02-01", "date_to": "2026-02-02",
        "status": "Completed", "completion_reason": "x", "cancellation_reason": "x", "reason": "x", "counts": "[]",
        "fixed_asset_ids": [ids["fixed_asset_id"]], "fixed_asset_quantities": ["9"], "make_admin": "1",
        "email": "someone@example.com", "password": "a", "confirm_password": "b",
    }
    paths = _paths("POST", alpha_ids)
    assert len(paths) > 25
    for path in paths:
        assert request("POST", path, beta_token, form).status < 500, path
    assert _dump(alpha) == before
    assert tuple(tenants_repo.get_by_id(alpha.id)) == central_before


def test_image_needs_a_login_of_its_own_tenant(two_tenants):
    _, alpha_token, ids, _, beta_token, _ = two_tenants
    path = f"/uploads/fixed-assets/{ids['image']}"
    own = request("GET", path, alpha_token)
    assert (own.content, own.headers["cache-control"]) == (b"ALPHADATA", "private, max-age=3600")
    assert request("GET", path, beta_token).content == b"BETADATA"  # same file name, own file
    assert request("GET", path).status == 404


def test_main_tenant_cannot_reach_other_tenants_images(two_tenants, platform_token):
    alpha, _, ids, *_ = two_tenants
    for path in (f"/uploads/fixed-assets/{ids['image']}", f"/uploads/tenants/{alpha.id}/fixed-assets/{ids['image']}",
                 f"/uploads/fixed-assets/../tenants/{alpha.id}/fixed-assets/{ids['image']}"):
        assert request("GET", path, platform_token).status == 404


def test_login_token_only_works_in_its_own_tenant(two_tenants):
    alpha, alpha_token, _, beta, beta_token, _ = two_tenants
    stolen = tenancy.seal_token(alpha, tenancy.split_token(beta_token)[1])
    for token in (stolen, "nope.nope", f"{alpha.id}.", f"../{beta.id}.x", "x"):
        assert "Log in" in request("GET", "/fixed-assets", token).text
    with tenancy.use(alpha):
        assert auth_service.current_user(stolen) is None
        assert tenancy.current() is None


def test_data_cannot_be_read_without_a_tenant():
    tenancy.activate(None)
    with pytest.raises(tenancy.NoActiveTenantError):
        db.list_fixed_assets()


def test_requests_at_the_same_time_stay_apart(two_tenants):
    _, alpha_token, _, _, beta_token, _ = two_tenants
    wrong: list[str] = []

    def browse(token: str, own: str, other: str) -> None:
        for _ in range(15):
            text = request("GET", "/fixed-assets", token).text
            if own not in text or other in text:
                wrong.append(own)

    threads = [threading.Thread(target=browse, args=args) for args in
               [(alpha_token, "ALPHADATA", "BETADATA"), (beta_token, "BETADATA", "ALPHADATA")] * 3]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert wrong == []


def test_same_names_can_be_used_by_both_tenants(two_tenants):
    alpha, _, _, beta, _, _ = two_tenants
    for tenant in (alpha, beta):
        with tenancy.use(tenant):
            db.create_location("Warehouse")
            assert [row["name"] for row in db.list_locations()].count("Warehouse") == 1


# ---------------------------------------------------------------------------
# Managing tenants
# ---------------------------------------------------------------------------


def test_only_platform_admins_manage_tenants(two_tenants, platform_token):
    _, alpha_token, *_ = two_tenants
    assert "Beta" in request("GET", "/tenants", platform_token).text
    assert 'href="/tenants"' not in request("GET", "/dashboard", alpha_token).text
    for method, path in (("GET", "/tenants"), ("POST", "/tenants"), ("GET", "/tenants/default/edit"),
                         ("POST", "/tenants/default/edit"), ("POST", "/tenants/default/status"),
                         ("POST", "/tenants/default/invite")):
        reply = request(method, path, alpha_token, {"name": "X", "admin_email": "x@example.com"})
        assert reply.status == 403 and "Beta" not in reply.text
    # An administrator of the main tenant who is not in ADMIN_EMAILS isn't a platform administrator either.
    tenants_repo.reserve_login("second@example.com", tenancy.DEFAULT_TENANT_ID)
    with tenancy.use(tenancy.Tenant(tenancy.DEFAULT_TENANT_ID, "")):
        db.create_user("second@example.com", "pw", is_admin=True)
        token = auth_service.login_user("second@example.com", "pw")[1]
    assert request("GET", "/tenants", token).status == 403


def test_create_tenant_through_the_page(platform_token):
    page = request("POST", "/tenants", platform_token, {"name": " New  Org ", "admin_email": "Boss@new.example"}).text
    assert "New Org was created." in page
    link = re.search(r'value="http://testserver(/reset-password/[^"]+)"', page).group(1)
    assert link not in request("GET", "/tenants", platform_token).text  # shown once

    reply = request("POST", link, form={"password": "pw", "confirm_password": "pw"})
    token = re.search(r"session_token=([^;]+)", reply.headers["set-cookie"]).group(1)
    dashboard = request("GET", "/dashboard", token).text
    assert "New Org" in dashboard and "Audit log" in dashboard
    assert "cannot be used" in request("POST", link, form={"password": "x", "confirm_password": "x"}).text


@pytest.mark.parametrize("name, email, message", [
    ("", "a@b.example", "name is required"),
    ("Alpha", "a@b.example", "already exists"),
    ("ALPHA", "a@b.example", "already exists"),
    ("Gamma", "ALPHA@example.com", "already registered"),
    ("Gamma", PLATFORM_ADMIN, "Platform administrators"),
    ("Gamma", "nope", "Enter the email"),
])
def test_refused_tenants_leave_nothing_behind(two_tenants, name, email, message):
    before = [row["id"] for row in tenants_repo.list_all()]
    with pytest.raises(ValueError, match=message):
        tenant_service.create_tenant(name, email, PLATFORM_ADMIN)
    assert [row["id"] for row in tenants_repo.list_all()] == before


def test_failed_setup_is_undone(monkeypatch, tmp_path):
    def broken():
        raise OSError("disk full")

    monkeypatch.setattr(auth_repository, "initialize_tenant_storage", broken)
    with pytest.raises(OSError):
        tenant_service.create_tenant("Gamma", "gamma@example.com", PLATFORM_ADMIN)
    assert tenants_repo.find_by_email("gamma@example.com") is None
    assert list((tmp_path / "tenants").iterdir()) == []


def test_invitation_can_be_renewed_only_until_the_tenant_is_used():
    tenant, first = tenant_service.create_tenant("Gamma", "gamma@example.com", PLATFORM_ADMIN)
    _, second = tenant_service.invite_again(tenant.id, PLATFORM_ADMIN)
    auth_service.reset_password(second.removeprefix("/reset-password/"), "pw", "pw")

    assert not auth_service.is_reset_token_valid(first.removeprefix("/reset-password/"))
    with pytest.raises(ValueError, match="already in use"):
        tenant_service.invite_again(tenant.id, PLATFORM_ADMIN)


def test_suspending_blocks_logins_at_once_and_keeps_the_data(two_tenants, platform_token):
    alpha, alpha_token, ids, _, beta_token, _ = two_tenants
    request("POST", f"/tenants/{alpha.id}/status", platform_token, {"suspend": "1"})

    assert "ALPHADATA" not in request("GET", "/fixed-assets", alpha_token).text
    assert request("GET", f"/uploads/fixed-assets/{ids['image']}", alpha_token).status == 404
    assert "suspended" in request("POST", "/", form={"email": "alpha@example.com", "password": "secret"}).text
    assert "Invalid email" in request("POST", "/", form={"email": "alpha@example.com", "password": "wrong"}).text
    assert auth_service.create_password_reset_link("alpha@example.com") == (None, None)
    assert "BETADATA" in request("GET", "/fixed-assets", beta_token).text

    request("POST", f"/tenants/{alpha.id}/status", platform_token, {"suspend": ""})
    assert "ALPHADATA" in request("GET", "/fixed-assets", alpha_token).text
    with pytest.raises(ValueError):
        tenant_service.set_suspended(tenancy.DEFAULT_TENANT_ID, True, PLATFORM_ADMIN)


def _ordinary_user(tenant: tenancy.Tenant) -> str:
    """The login token of a user who is not an administrator."""
    tenants_repo.reserve_login("user@example.com", tenant.id)
    with tenancy.use(tenant):
        db.create_user("user@example.com", "pw")
        return auth_service.login_user("user@example.com", "pw")[1]


def test_only_administrators_import_from_csv(two_tenants, monkeypatch, tmp_path):
    from app.routers import asset_import

    monkeypatch.setattr(asset_import, "_PENDING_DIR", tmp_path / "pending")
    alpha, admin_token, *_ = two_tenants
    user_token = _ordinary_user(alpha)
    link = 'href="/fixed-assets/import"'

    for method, path in (("GET", "/fixed-assets/import"), ("GET", "/fixed-assets/import/template.csv"),
                         ("POST", "/fixed-assets/import"), ("POST", "/fixed-assets/import/confirm")):
        reply = request(method, path, user_token)
        assert reply.status == 403 and "Only administrators" in reply.text, path
        assert request(method, path, admin_token).status == 200, path
        assert "Log in" in request(method, path).text, path
    assert link not in request("GET", "/fixed-assets", user_token).text
    administration = request("GET", "/fixed-assets", admin_token).text.split(">Administration</p>")[1]
    assert administration.count(link) == 1  # in the menu, not on the page as well


def test_everyone_can_manage_the_shared_lists_in_the_administration_menu(two_tenants):
    alpha, *_ = two_tenants
    token = _ordinary_user(alpha)
    workspace, administration = request("GET", "/dashboard", token).text.split(">Administration</p>")
    for path in ("/fixed-asset-categories", "/locations", "/responsible-persons"):
        assert f'class="nav-link" href="{path}"' in administration
        assert f'class="nav-link" href="{path}"' not in workspace
        assert "created successfully" in request("POST", path, token, {"name": "New one"}).text
    assert 'href="/audit-log"' not in administration  # still for administrators


# ---------------------------------------------------------------------------
# Users and organization settings
# ---------------------------------------------------------------------------


def test_users_and_organization_pages_are_for_administrators(two_tenants):
    alpha, admin_token, *_ = two_tenants
    user_token = _ordinary_user(alpha)
    for method, path in (("GET", "/users"), ("POST", "/users/1/approve"), ("POST", "/users/1/reject"),
                         ("POST", "/users/1/admin"), ("POST", "/users/1/deactivate"), ("POST", "/users/1/reactivate"),
                         ("GET", "/organization"), ("POST", "/organization"), ("POST", "/organization/join-link")):
        reply = request(method, path, user_token, {"name": "Taken over"})
        assert reply.status == 403 and "alpha@example.com" not in reply.text, path
    assert tenants_repo.get_by_id(alpha.id)["name"] == "Alpha"
    menu = request("GET", "/dashboard", user_token).text
    assert 'href="/users"' not in menu and 'href="/organization"' not in menu
    assert "user@example.com" in request("GET", "/users", admin_token).text


def test_deactivated_user_is_out_at_once_until_reactivated(two_tenants):
    alpha, admin_token, *_ = two_tenants
    user_token = _ordinary_user(alpha)
    reset_token, _ = auth_service.create_password_reset_link("user@example.com")
    with tenancy.use(alpha):
        user_id = db.get_user_by_email("user@example.com")["id"]
        db.set_user_admin(user_id, True)

    assert "Account deactivated" in request("POST", f"/users/{user_id}/deactivate", admin_token).text

    assert "Log in" in request("GET", "/fixed-assets", user_token).text
    login = {"email": "user@example.com", "password": "pw"}
    assert "has been deactivated" in request("POST", "/", form=login).text
    assert "Invalid email" in request("POST", "/", form={**login, "password": "wrong"}).text
    assert not auth_service.is_reset_token_valid(reset_token)
    assert auth_service.create_password_reset_link("user@example.com") == (None, None)
    assert "already registered" in auth_service.register_user("user@example.com", "pw", "pw", _join_code(alpha))[2]
    assert "Deactivated users" in request("GET", "/users", admin_token).text
    with tenancy.use(alpha):
        assert not auth_service.is_admin("user@example.com")
        assert db.list_admin_emails() == ["alpha@example.com"]
        assert db.set_user_admin(user_id, True) is False

    request("POST", f"/users/{user_id}/reactivate", admin_token)
    assert "session_token" in request("POST", "/", form=login).headers["set-cookie"]
    with tenancy.use(alpha):
        assert not auth_service.is_admin("user@example.com")  # rights have to be given again


def test_an_email_cannot_run_code_on_the_users_page(two_tenants):
    alpha, admin_token, *_ = two_tenants
    auth_service.register_user("x');alert(1);('@example.com", "pw", "pw", _join_code(alpha))
    with tenancy.use(alpha):
        db.create_user("y');alert(1);('@example.com", "pw")
    page = request("GET", "/users", admin_token).text
    assert page.count("alert(1)") >= 4
    assert not [handler for handler in re.findall(r'onsubmit="([^"]*)"', page) if "alert" in handler]


def test_accounts_that_cannot_be_deactivated(two_tenants, platform_token, monkeypatch):
    alpha, admin_token, *_ = two_tenants
    with tenancy.use(alpha):
        admin = db.get_user_by_email("alpha@example.com")
        pending = db.create_user("waiting@example.com", "pw", status="pending")
        with pytest.raises(ValueError, match="at least one"):
            db.deactivate_user(admin["id"])
    assert "your own account" in request("POST", f"/users/{admin['id']}/deactivate", admin_token).text.replace("&#x27;", "'")
    assert "not active" in request("POST", f"/users/{pending['id']}/deactivate", admin_token).text
    assert "not deactivated" in request("POST", f"/users/{pending['id']}/reactivate", admin_token).text

    monkeypatch.setenv("ADMIN_EMAILS", f"{PLATFORM_ADMIN},ops@example.com")
    with tenancy.use(tenancy.Tenant(tenancy.DEFAULT_TENANT_ID, "")):
        ops = db.create_user("ops@example.com", "pw", is_admin=True)
    assert "ADMIN_EMAILS" in request("POST", f"/users/{ops['id']}/deactivate", platform_token).text


def test_configured_admin_is_active_again_after_a_restart(monkeypatch):
    with tenancy.use(tenancy.Tenant(tenancy.DEFAULT_TENANT_ID, "")):
        ops = db.create_user("ops@example.com", "pw")
        db.deactivate_user(ops["id"])
        monkeypatch.setenv("ADMIN_EMAILS", "ops@example.com")
        auth_service.initialize_defaults()
        assert auth_service.is_admin("ops@example.com")


def test_administrator_renames_the_own_organization(two_tenants, platform_token):
    alpha, alpha_token, _, beta, *_ = two_tenants
    page = request("POST", "/organization", alpha_token, {"name": " Alpha  Group "}).text
    assert "Organization renamed." in page and "<span>Alpha Group</span>" in page
    assert tenants_repo.get_by_id(beta.id)["name"] == "Beta"
    assert "name is required" in request("POST", "/organization", alpha_token, {"name": " "}).text
    # The name of another tenant is accepted, so nothing is learned about it.
    assert "Organization renamed." in request("POST", "/organization", alpha_token, {"name": "Beta"}).text
    tenants = request("GET", "/tenants", platform_token).text
    assert alpha.id[:8] in tenants and beta.id[:8] in tenants


# ---------------------------------------------------------------------------
# Joining
# ---------------------------------------------------------------------------


def _join_code(tenant: tenancy.Tenant) -> str:
    return tenants_repo.get_by_id(tenant.id)["join_code"]


def test_join_link_registers_with_its_tenant_after_approval(two_tenants, monkeypatch):
    alpha, alpha_token, _, beta, beta_token, _ = two_tenants
    notified: list[list[str]] = []
    monkeypatch.setattr(email_service, "send_new_account_notice", lambda admins, email: notified.append(admins))
    assert "Join Alpha" in request("GET", f"/join/{_join_code(alpha)}").text

    form = {"email": "new@example.com", "password": "pw", "confirm_password": "pw", "join_code": _join_code(alpha)}
    assert "waiting for an administrator" in request("POST", "/register", form=form).text
    assert notified == [["alpha@example.com"]]
    assert "new@example.com" in request("GET", "/users", alpha_token).text
    assert "new@example.com" not in request("GET", "/users", beta_token).text

    with tenancy.use(alpha):
        user_id = db.get_user_by_email("new@example.com")["id"]
    request("POST", f"/users/{user_id}/approve", alpha_token)
    reply = request("POST", "/", form={"email": "new@example.com", "password": "pw"})
    token = re.search(r"session_token=([^;]+)", reply.headers["set-cookie"]).group(1)
    assert "ALPHADATA" in request("GET", "/fixed-assets", token).text


def test_email_belongs_to_one_tenant_and_is_free_after_rejection(two_tenants):
    alpha, alpha_token, _, beta, _, _ = two_tenants
    assert auth_service.register_user("new@example.com", "pw", "pw", _join_code(alpha))[2] is None
    assert "already registered" in auth_service.register_user("NEW@example.com", "pw", "pw", _join_code(beta))[2]
    with tenancy.use(alpha):
        user_id = db.get_user_by_email("new@example.com")["id"]
    request("POST", f"/users/{user_id}/reject", alpha_token)
    assert auth_service.register_user("new@example.com", "pw", "pw", _join_code(beta))[2] is None


def test_new_join_link_replaces_the_old_one(two_tenants):
    alpha, alpha_token, *_ = two_tenants
    old = _join_code(alpha)
    assert old in request("GET", "/organization", alpha_token).text
    request("POST", "/organization/join-link", alpha_token)
    assert _join_code(alpha) != old
    assert "not valid" in request("GET", f"/join/{old}").text
    assert "not valid" in auth_service.register_user("new@example.com", "pw", "pw", old)[2]
    assert "Enter the join code" in auth_service.register_user("new@example.com", "pw", "pw")[2]


def test_configured_admin_cannot_end_up_in_another_tenant(two_tenants, monkeypatch):
    alpha, *_ = two_tenants
    monkeypatch.setenv("ADMIN_EMAILS", "ops@example.com")
    auth_service.register_user("ops@example.com", "pw", "pw", _join_code(alpha))
    assert tenants_repo.find_by_email("ops@example.com")["id"] == tenancy.DEFAULT_TENANT_ID


# ---------------------------------------------------------------------------
# Upgrade
# ---------------------------------------------------------------------------


def test_existing_installation_becomes_the_main_tenant(tmp_path):
    (tmp_path / "tenants.db").unlink()  # as before this version
    default = tenancy.Tenant(tenancy.DEFAULT_TENANT_ID, "")
    with tenancy.use(default):
        db.create_location("Old warehouse")
        user = db.create_user("old@example.com", "pw")
        old_cookie, _ = db.create_session(user["id"])  # no tenant in it

    auth_service.initialize_defaults()

    assert "Old warehouse" in request("GET", "/locations", old_cookie).text
    assert auth_service.login_user("old@example.com", "pw")[2] is None


def test_missing_tenant_database_is_not_replaced_by_an_empty_one(two_tenants, platform_token):
    alpha, alpha_token, _, _, beta_token, _ = two_tenants
    path = tenancy.database_path(alpha.id)
    path.unlink()
    auth_service.initialize_defaults()
    assert not path.exists()
    with pytest.raises(FileNotFoundError), tenancy.use(alpha):
        db.list_locations()
    assert "BETADATA" in request("GET", "/fixed-assets", beta_token).text
