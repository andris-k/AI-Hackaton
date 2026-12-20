# Fixed assets inventory solution

[![CI](https://github.com/andris-k/AI-Hackaton/actions/workflows/ci.yml/badge.svg)](https://github.com/andris-k/AI-Hackaton/actions/workflows/ci.yml)

A minimal FastAPI web project with SQLite-backed authentication.

## Architecture

The project now uses a modular monolith layering:

* `app/main.py` - app bootstrap and router registration
* `app/routers/auth.py` - auth, dashboard, and users HTTP routes
* `app/routers/analytics.py` - analytics page (`/analytics`)
* `app/services/dashboard_service.py` - what the dashboard and analytics page show
* `app/repositories/reporting_repository.py` - read-only figures for them
* `app/routers/fixed_assets.py` - fixed asset HTTP routes
* `app/routers/categories.py` - fixed asset category HTTP routes
* `app/routers/locations.py` - location HTTP routes (`/locations`)
* `app/routers/responsible_persons.py` - responsible person HTTP routes (`/responsible-persons`)
* `app/routers/organization.py` - organization settings for a tenant's administrators (`/organization`)
* `app/routers/access.py` - the check for pages that only administrators may use
* `app/routers/tenants.py` - tenant management for platform administrators (`/tenants`)
* `app/tenancy.py` - which tenant a request works for, and where its database and images are
* `app/services/tenant_service.py` - creating, renaming and suspending tenants, and setting up their storage
* `app/routers/asset_import.py` - CSV import of fixed assets (`/fixed-assets/import`)
* `app/services/asset_import_service.py` - reading and checking import files
* `app/views/pages.py` - server-rendered HTML page helpers
* `app/views/templates/` - Jinja2 templates for auth, users, fixed assets, and category pages
* `app/static/app.css` - shared stylesheet (sidebar layout, design tokens, tables, forms), served at `/static/app.css`
* `app/services/auth_service.py` - auth/session business logic
* `app/services/fixed_assets_service.py` - fixed asset business rules (validation, filters, pagination normalization)
* `app/repositories/auth_repository.py` - auth/session data access abstraction
* `app/repositories/fixed_assets_repository.py` - fixed asset and category data access abstraction
* `app/repositories/locations_repository.py` - location data access abstraction
* `app/repositories/responsible_persons_repository.py` - responsible person data access abstraction
* `app/repositories/tenants_repository.py` - the central database: tenants, and which tenant each email logs in to
* `app/db.py` - SQLite schema management and lower-level DB operations
* `app/config.py` - environment-based settings (production mode, storage paths, admin account, email)
* `app/services/email_service.py` - sends password reset emails over SMTP
* `app/logging_config.py` - logging setup, request context and the `audit()` helper
* `app/repositories/audit_repository.py` - `audit_events` table: storing, filtering and retention
* `app/services/audit_view_service.py` - readable event names and details for the audit log UI
* `app/routers/audit.py` - audit log page (`/audit-log`)

Layering rule:

* Routes call services/repositories.
* Services contain business logic and input normalization.
* Repositories isolate persistence calls.

## How it works

Every page is rendered on the server. A request goes through the same layers each time: the router checks the session cookie, a service validates the input, a repository reads or writes SQLite, the action is recorded in the audit log, and a Jinja2 template is rendered back to the browser.

The diagram shows this for deleting a fixed asset. Deletion is logical: the row is kept with `deleted_at` set, so inventory sessions that include the asset still show it.

```mermaid
sequenceDiagram
    autonumber
    actor User
    participant Browser
    participant Router as Router<br/>app/routers/fixed_assets.py
    participant Auth as auth_service
    participant Repo as fixed_assets_repository
    participant DB as SQLite<br/>app/db.py
    participant Audit as audit()
    participant View as views/pages.py

    User->>Browser: Click "Delete fixed asset"
    Browser->>Router: POST /fixed-assets/id/{id}/delete<br/>with session_token cookie
    Router->>Auth: current_user(session_token)
    Auth->>DB: Look up session and user
    DB-->>Auth: User row, or none
    alt Not logged in
        Auth-->>Router: None
        Router->>View: render_login_page()
        View-->>Browser: Login page
    else Logged in
        Auth-->>Router: User
        Router->>Repo: get_asset_by_id(id)
        Repo->>DB: SELECT asset
        DB-->>Repo: Asset row
        Router->>Repo: delete_asset(id)
        Repo->>DB: UPDATE fixed_assets SET deleted_at = now
        DB-->>Repo: Rows changed
        Repo-->>Router: True or False
        Router->>Audit: asset.deleted
        Audit->>DB: INSERT INTO audit_events
        Router->>Repo: count_assets() and list_assets()
        Repo->>DB: SELECT assets WHERE deleted_at IS NULL
        DB-->>Repo: Remaining assets
        Router->>View: render_fixed_assets_page()
        View-->>Browser: Fixed assets page with a success message
    end
    Browser-->>User: Updated list
```

## Run

1. Create and activate a virtual environment.
2. Install dependencies:

```bash
pip install -r requirements.txt
```

   For the tests, install `requirements-dev.txt` instead, and run them with `python -m pytest`.

3. Start the development server:

```bash
uvicorn app.main:app --reload
```

4. Open `http://127.0.0.1:8000/` in your browser.

## Login flow

The home page checks the current session cookie first. If the user is authenticated, the protected dashboard opens; otherwise the login form is shown.

Submitted credentials are checked against the SQLite database, and successful logins create a session record in the database plus an HTTP-only cookie.

## Auth routes

* `/` - login or dashboard, depending on session state
* `/join/{join_code}` - create an account with the tenant that shared this link
* `/register` - the same form, asking for the join code
* `/tenants` - platform administrators create, rename and suspend tenants
* `/uploads/fixed-assets/{filename}` - an asset image, only for logged-in users of the tenant it belongs to
* `/forgot-password` - generate a local password reset link
* `/reset-password/{token}` - set a new password using a reset token
* `/dashboard` - key numbers, active inventory sessions with progress and a Count button, a "Needs attention" list (accounts waiting for approval, sessions completed with differences in the last 30 days, assets without a location, sessions not started) and, for administrators, recent activity
* `/analytics` - asset value or number of assets by category and by location, assets registered per month, and how many assets matched in completed sessions; each chart can be shown as a table
* `/users` - user accounts, administrators only: approve, give administrator rights, deactivate
* `/organization` - organization settings, administrators only: the name and the join link
* `/api-keys` - API keys, administrators only: create read-only or read and write keys, see when each was last used, revoke them
* `/fixed-assets` - protected fixed assets management page
* `/fixed-assets/add` - separate page for adding a fixed asset
* `/fixed-assets/id/{fixed_asset_id}` - fixed asset details page, with the asset's QR label
* `/fixed-assets/id/{fixed_asset_id}/edit` - fixed asset edit page
* `/fixed-asset-categories` - fixed asset category management page
* `/fixed-asset-categories/{category_id}/edit` - fixed asset category edit page
* `/fixed-assets/import` - import fixed assets from a CSV file: upload, preview, confirm (administrators only)
* `/fixed-assets/import/template.csv` - CSV template for the import
* `/fixed-assets/report.pdf` - PDF report of the assets matching the list filters
* `/fixed-assets/labels.pdf` - QR labels for the assets matching the list filters (A4, 3 × 7 labels of 63.5 × 38.1 mm)
* `/fixed-assets/id/{fixed_asset_id}/label.pdf` - QR label for one asset
* `/inventory-sessions/id/{session_id}/count` - counting workspace of an Active session (desktop and phone): counting location, progress, scan or search to add, filter tabs (opens on what is left to count), and a compact list that saves every change at once
* `/inventory-sessions/id/{session_id}` - for a Completed or Cancelled session: its results (tiles, differences with their value, results per location, timeline, who counted what)
* `/inventory-sessions/id/{session_id}/results.csv` - the results as CSV; `report.pdf?only=differences` - a PDF of the differences only
* `/inventory-sessions/id/{session_id}/reopen` (POST) - administrators make a closed session Active again, with a reason
* `/inventory-sessions/id/{session_id}/finish` - review before completing: assets not counted yet, differences, locations used, completion reason
* `/inventory-sessions/id/{session_id}/search` - asset search for the workspace (JSON)
* `/inventory-sessions/id/{session_id}/remove` (POST), `/details` (POST) - take an asset out of a session; save dates, responsible person and notes
* `/inventory-sessions/id/{session_id}/active-location` (POST) - change the location where counts are recorded; each change is kept in the session's location history
* `/locations` - location management page
* `/locations/{location_id}/edit` - location edit page
* `/locations/labels.pdf`, `/locations/id/{location_id}/label.pdf` - QR labels for locations, to put up at their doors. Scanned on the counting page (or with `/counts` in the API), a location label makes that location the active one; opened with a phone camera, it shows the assets registered there (`/locations/id/{location_id}`)
* `/responsible-persons` - responsible persons management page: add, delete, and how many assets and inventory sessions each has
* `/responsible-persons/{person_id}/edit` - rename a responsible person, on all their assets and sessions too
* `/logout` - clear the active session

Fixed assets page supports paging query parameters:

* `page` (default `1`)
* `page_size` (default `20`, max `100`)

Fixed assets page also supports filtering by:

* `name`
* `category`
* `location` (location names; `(none)` matches assets without a location)
* `initial_value`
* `responsible_person` (the person's exact name)
* `registration_date_from`
* `registration_date_to`

`registration_date_from` and `registration_date_to` form a date interval filter.

## Public API

Other systems (accounting and ERP systems, reporting tools, scanner apps) use the data through a JSON API at `/api/v1`. Its interactive documentation, with every endpoint, field and error, is at `/api/v1/docs`; the OpenAPI description is at `/api/v1/openapi.json`. Both are on in production too.

**Keys.** A tenant's administrators create keys on the API keys page. Each key is read-only (for reporting tools) or read and write, works only for its own tenant, and is shown once when it is created; only a hash of it is stored. Revoking a key stops it at once, and so does suspending the tenant. Send the key in a header:

```bash
curl -H "Authorization: Bearer fais_..." https://assets.example.com/api/v1/fixed-assets
```

| Endpoint | Read | Write |
|---|---|---|
| `/fixed-assets` | list with the same filters as the page, paged (`page`, `page_size` up to 500); one asset | create, update the fields sent (`PATCH`), delete; `/bulk`: create or update up to 1000 at once |
| `/categories`, `/locations`, `/responsible-persons` | list with usage counts; one item | create, rename (`PATCH`), delete when unused |
| `/inventory-sessions` | list (filter by status and dates); one session; `/{id}/results`, the counted, expected and difference per asset, and the unknown codes; `/{id}/assets`, what to count, with counts at the active location; `/{id}/unknown-codes` | `/{id}/counts`: count an asset by its id, label or short id (add, set, or mark not found), or switch location by scanning a location label; `/{id}/active-location`; `/{id}/unknown-codes`: note a code that matches no asset, or remove one; `/{id}/start`, `/complete`, `/cancel` |
| `/me` | the key's name, access and organization | — |

Counting follows the counting page: counts are recorded at the session's active location, an asset that isn't in the session yet is added when it is counted, and the session must be Active. Completing a session never changes asset quantities in the register.

**Phone apps.** Users sign in with their own email and password (`POST /auth/sign-in`, with a device name) and get a key that acts as them: what they count carries their name. `POST /auth/sign-out` ends it; administrators see and revoke signed-in phones on the API keys page, and deactivating a user signs out all their phones. After 10 failed sign-ins for an email within 15 minutes, the API answers `429`. Alternatively, when an administrator creates a key, the page shows a QR code holding `{"api_url": ..., "key": ...}`, so a shared scanner can connect without typing the key.

**Retrying safely.** Send an `Idempotency-Key` header (e.g. a UUID) with a POST, PUT, PATCH or DELETE. A retry with the same key within 24 hours gets the first answer back (marked `Idempotent-Replayed: true`) and nothing is done twice, so a phone on a bad connection never counts an asset twice. In production the API answers only over HTTPS; set `API_ALLOW_HTTP=1` to allow plain HTTP on a closed network. Codes that match no asset (`/counts` answers `asset_not_found`) can be noted with `/unknown-codes` for an administrator to follow up; they appear on the results page and in `/results`, and don't change the counts or the register.

The API follows the pages' rules: the same validation, names unique ignoring case, deleted assets kept for the sessions they were in, and lists that are still in use can't be deleted. Changes made with a key appear in the audit log under the key's name, e.g. `API key "Accounting system"`. Errors are JSON, `{"error": {"code": ..., "message": ..., "details": [...]}}`, with `401` for a missing or invalid key, `403` for a read-only key that tries to change data, `404`, `409` for a name that is taken or a record in use, and `422` for an invalid request.

**Syncing.** Other systems can keep a copy up to date without reading everything again:

* **Only what changed.** Assets, categories, locations and responsible persons have an `updated_at` time (UTC, milliseconds). Lists take `changed_since`, return what changed at or after it, oldest first, and a sync keeps the largest `updated_at` it received for next time. Any change counts, whether made on the pages, through the API, by the CSV import or by renaming the category, location or person of an asset. Database triggers set the time, so no code path can forget it.
* **Deletions.** `include_deleted=true` also returns deleted records, with `"deleted": true`.
* **External IDs.** An asset can carry the other system's own id, `external_id`, unique among assets that are not deleted, and the list can be filtered by it. Creating an asset with an external ID that is taken answers `409` with the existing asset's id, so a request that is sent twice still creates one asset. The asset page shows it.
* **Bulk.** `POST /fixed-assets/bulk` saves up to 1000 assets in one transaction, all or none: an item whose `external_id` belongs to an asset updates it, any other item creates one. Errors name the item, e.g. `items.3.category_id`.

After upgrading, every existing record gets the time of the upgrade as its `updated_at`, so the first sync after it returns everything.

The code is in `app/api/`: a separate FastAPI app mounted at `/api/v1`, using the same repositories and services as the pages. Not in this version: images, creating and editing inventory sessions or taking assets out of them, and rate limits.

## Phone app

`mobile/` holds the phone app for counting: an Expo (React Native, TypeScript) app that signs users in with their own account and scans asset and location labels through the public API. See [mobile/README.md](mobile/README.md) to run it. After changing the API, run `python -m scripts.export_openapi` and `npm run api:types` in `mobile/`; a test fails until the app's copy of the API description is current.

## Database

The app creates `app.db` automatically on startup, and a database like it for every other tenant. Each stores:

* users
* hashed passwords
* sessions
* password reset tokens
* fixed assets
* fixed asset categories
* locations
* responsible persons
* inventory sessions and the assets linked to them
* audit events

See [docs/DATABASE.md](docs/DATABASE.md) for the tables, columns, relationships, logical deletion and how the schema is migrated.

## FixedAsset entity

The project now includes `FixedAsset` with these properties:

* `Id` - GUID
* `Name` - Text (max 100)
* `CategoryId` - GUID (linked to `FixedAssetCategory.Id`)
* `InitialValue` - Number
* `ResponsiblePersonId` - GUID (linked to `ResponsiblePerson.Id`)
* `RegistrationDate` - Date (`YYYY-MM-DD`)

`FixedAsset` create/edit forms use dropdowns populated from `FixedAssetCategory` and `ResponsiblePerson`.

## FixedAssetCategory entity

The project includes `FixedAssetCategory` with these properties:

* `Id` - GUID
* `Category name` - Text (max 100)

## ResponsiblePerson entity

The people responsible for fixed assets and inventory sessions:

* `Id` - GUID
* `Name` - Text (max 100), unique ignoring case

A person can't be deleted while they have fixed assets or a New or Active inventory session. When an older database is opened, people are created from the names already on its assets and sessions.

Default login credentials are created automatically for local testing:

* Email: `admin@example.com`
* Password: `password123`

Password reset links are shown on screen after you submit the email address, which keeps the project self-contained without an email service.

Both of these apply to local development only. With `APP_ENV=production` the demo account is not created and reset links are emailed instead (see below).

## Running in production

Set `APP_ENV=production` and run without `--reload`, behind HTTPS (most hosts provide it):

```bash
uvicorn app.main:app --host 0.0.0.0 --port $PORT --proxy-headers --forwarded-allow-ips="*"
```

In production the app:

* does not create the demo account `admin@example.com` / `password123`, and refuses to start if a database still contains that account with the demo password (for example a development `app.db` copied to the server);
* creates the first admin from `ADMIN_EMAIL` / `ADMIN_PASSWORD` if that user doesn't exist yet (an existing user's password is never overwritten);
* emails password reset links when SMTP is configured, answering the same way whether or not the email is registered; without SMTP, password reset is turned off;
* sets `Secure` and `SameSite=Strict` on the session cookie and sends HSTS and other security headers;
* turns off the internal API docs at `/docs`, `/redoc` and `/openapi.json` (the public API's documentation at `/api/v1/docs` stays on);
* hides the demo-credentials hint on the login page.

### Tenants

Several organizations (tenants) can use one installation. Each has its own users, fixed assets, categories, locations, responsible persons, inventory sessions, images and audit log, and can't see anything of the others.

* **Separate storage.** Every tenant has its own database file and images folder. A login opens only its own tenant's file, so a query can't return another tenant's data. Code that runs without a logged-in tenant gets an error instead of data. See [docs/DATABASE.md](docs/DATABASE.md#tenants).
* **The main tenant** is the database at `DATABASE_PATH`. An installation from before tenants continues as the main tenant, with nothing moved.
* **Platform administrators** are the accounts named in `ADMIN_EMAIL` / `ADMIN_EMAILS`. They belong to the main tenant and see the Tenants page, where they create, rename and suspend tenants. They see a tenant's name, status and number of users, not its data.
* **New tenant.** Enter its name and the first administrator's email. That person gets a link, valid for 7 days, to choose a password; it is emailed when SMTP is set up and otherwise shown once on the page to pass on. A new link can be created only until the tenant is first used.
* **Joining.** A tenant's administrators share the join link on their Organization page, where they can also change the organization's name. Two tenants may have the same name; the Tenants page shows a short id next to it. Accounts created with it wait for approval by that tenant's administrators. A new link can replace it at any time.
* **Suspending** logs the tenant's users out and blocks logins. The data is kept. There is no page for deleting a tenant.
* An email address can belong to one tenant only.

### Accounts and administrators

Anyone with a tenant's join link can request an account, but new accounts are **pending**: they can't log in until an administrator approves them on the Users page (`/users`). Administrators see the number of waiting accounts next to Users in the sidebar, and are emailed about each new request when SMTP and `APP_BASE_URL` are set. Rejecting a request deletes it. This applies in development too.

Administrators can approve accounts, import assets from CSV, see the audit log and History sections, and reopen closed inventory sessions. Admin rights are stored in the database and managed on the Users page: administrators can make other users administrators or remove that again. Nobody can change their own rights, and the last administrator can't be removed. Only administrators see the Users page.

When someone leaves, deactivate their account on the Users page. They are logged out at once and can't log in or reset their password. The account keeps its email and its place in the history, and can be reactivated, as an ordinary user. Accounts named in `ADMIN_EMAIL` / `ADMIN_EMAILS` can't be deactivated there, because the next start would activate them again.

Accounts named in `ADMIN_EMAIL` / `ADMIN_EMAILS` are made active administrators at every start, and can register without approval, so an installation always has a way in. Removing one of them as administrator on the Users page only lasts until the next restart; remove it from the setting to make it permanent.

### Configuration

All settings are environment variables. None are needed for local development.

| Variable | Purpose | Default |
|---|---|---|
| `APP_ENV` | `production` turns on the production behaviour above | development |
| `DATABASE_PATH` | SQLite file of the main tenant; put it on a persistent disk. `tenants.db` and the other tenants' databases (`tenants/`) are kept in the same folder | `app.db` in the project folder |
| `UPLOADS_DIR` | Folder for asset images; put it on a persistent disk | `app/uploads` |
| `ADMIN_EMAIL` | First admin account, created on startup if missing | — |
| `ADMIN_PASSWORD` | Its password, at least 12 characters | — |
| `ADMIN_EMAILS` | Comma-separated emails that are always administrators of the main tenant and manage the tenants (made admin at every start, no approval needed). More administrators can be added on the Users page | `ADMIN_EMAIL` in production, `admin@example.com` in development |
| `API_ALLOW_HTTP` | `1`: the API also answers over plain HTTP in production (keys then travel in clear text) | off: in production the API answers only over HTTPS (behind a proxy, as reported by `X-Forwarded-Proto`) |
| `APP_BASE_URL` | Public URL used in emailed links and in the QR codes on asset labels, e.g. `https://assets.example.com` | — (labels use the URL the page was opened on) |
| `SMTP_HOST` | Mail server for password reset emails | — (reset off in production) |
| `SMTP_PORT` | Mail server port | `587` |
| `SMTP_USERNAME`, `SMTP_PASSWORD` | Mail server login, if required | — |
| `SMTP_FROM` | Sender, e.g. `Fixed assets inventory solution <noreply@example.com>` | — |
| `SMTP_STARTTLS` | Use STARTTLS | `true` |
| `SESSION_COOKIE_SECURE` | Override the cookie `Secure` flag | `true` in production |
| `AUDIT_RETENTION_DAYS` | Delete stored audit events older than this many days, at startup; `0` keeps everything | `0` |
| `LOG_LEVEL` | `DEBUG`, `INFO`, `WARNING` or `ERROR` | `INFO` |
| `LOG_FORMAT` | `text` (readable) or `json` (one JSON object per line, for log services) | `text`, `json` in production |

Password reset by email needs `SMTP_HOST`, `SMTP_FROM` and `APP_BASE_URL`.

Set `APP_BASE_URL` before printing labels in production, so the QR codes keep working if the site is reached under another address. Scanning labels with a phone camera needs the site on HTTPS (or `localhost`) for the in-browser scanner; the camera app works with any address the phone can reach.

Back up the database file, `tenants.db` and the `tenants` folder next to it, and the uploads folder: together they hold all the data.

### Docker

Each merge to `master` that passes the tests publishes an image to GitHub Container Registry:

* `ghcr.io/andris-k/ai-hackaton:latest`, the newest version
* `ghcr.io/andris-k/ai-hackaton:sha-<commit>`, one per commit, to pin a version or roll back

The image runs in production mode (`APP_ENV=production`) and keeps everything under `/data`: the databases (`/data/app.db`, `/data/tenants.db` and `/data/tenants`) and uploaded images (`/data/uploads`). Mount a volume there, or the data is lost when the container is replaced:

```bash
docker run -d --name asset-registry -p 8000:8000 \
  -v asset-registry-data:/data \
  -e ADMIN_EMAIL=you@example.com \
  -e ADMIN_PASSWORD='at least 12 characters' \
  -e APP_BASE_URL=https://assets.example.com \
  ghcr.io/andris-k/ai-hackaton:latest
```

Without `ADMIN_EMAIL` and `ADMIN_PASSWORD` nobody can approve new accounts. The other settings in the table above work the same way, as `-e` options. Serve it behind HTTPS; the container trusts the proxy's `X-Forwarded-*` headers.

To update, pull the new image and replace the container; the volume keeps the data, and the database is migrated on start:

```bash
docker pull ghcr.io/andris-k/ai-hackaton:latest
docker rm -f asset-registry   # then the same docker run as above
```

### Docker Compose

`deploy/` has a ready setup: the app with [Caddy](https://caddyserver.com) in front, which gets and renews the HTTPS certificate by itself. The domain must point at the server, and ports 80 and 443 must be open.

```bash
cd deploy
cp .env.example .env    # set DOMAIN, ADMIN_EMAIL and ADMIN_PASSWORD
docker compose up -d
```

`APP_BASE_URL` is set from `DOMAIN`. Other settings from the table above go in `.env`. The data is in the `asset-registry-data` volume, the same as with `docker run` above, so an installation started that way keeps its data.

* Update: `docker compose pull && docker compose up -d`
* Pin or roll back: set `IMAGE_TAG=sha-<commit>` in `.env`, then `docker compose up -d`
* Logs: `docker compose logs -f app`
* Backup: `docker compose stop app`, then `docker run --rm -v asset-registry-data:/data -v "$PWD":/backup alpine tar czf /backup/asset-registry-$(date +%F).tgz -C /data .`, then `docker compose start app`

`/healthz` answers `{"status": "ok"}` while the database responds (503 otherwise); the image's health check uses it, and so can a host or load balancer. It needs no login and shows no data.

## CI/CD

`.github/workflows/ci.yml` runs on GitHub Actions:

| When | What |
|---|---|
| Every push and pull request | Install `requirements-dev.txt`, check that every module compiles, run the tests, build the Docker image |
| Every push and pull request | Phone app (`mobile/`): `npm ci`, type-check and lint |
| Push to `master` (a merged pull request) that passes | The same, then publish the image to `ghcr.io` as `latest` and `sha-<commit>` |

A failing test stops the image from being built or published. Dependencies are pinned in `requirements.txt`, so CI, the image and local installs use the same versions; to upgrade one, change its version, run the tests and commit.

## Logging

All logs go to the console (stdout); hosting platforms collect it automatically. Setup is in `app/logging_config.py`.

* **Requests** (`app.request`): one line per request with method, path, status, duration and user. Static files are skipped. Each request gets an ID, shown in every log line it produces and returned in the `X-Request-ID` response header.
* **Errors** (`app.error`): unhandled exceptions are logged with their traceback. The user sees a "Something went wrong" page with the request ID as a reference.
* **Audit** (`audit`): who did what. Covers logins (including failed ones), logout, registration, password reset requests and completions; asset create/update/delete (updates list changed fields as `[old, new]`); category create/rename/delete; and inventory session create/update/start/complete/cancel/reopen/delete and PDF report downloads.

Passwords, session cookies and password reset tokens are never logged; reset links appear as `/reset-password/***`. Audit lines contain user emails and responsible-person names, which are personal data: keep logs only as long as you need them.

Audit events are also stored in the `audit_events` database table, so administrators can review them in the app:

* **Audit log** page (`/audit-log`, in the sidebar for administrators): all events, newest first, 50 per page. Filter by area, event, user and date range. Field changes are shown as `old → new` and affected items are linked.
* **History** section on each fixed asset and inventory session page: the latest 20 events for that record, with a link to its full history in the audit log.

Only administrators can see the audit log and History sections, because they contain personal data. Set `AUDIT_RETENTION_DAYS` to delete old records automatically. If storing an event fails, the user's action still completes and the error is logged.

To add an audit event in new code:

```python
from app.logging_config import audit

audit("asset.transferred", asset_id=asset_id, to_person=new_person)
```

For the same event on many records at once, `audit_many("asset.created", [{...}, {...}])` stores them in one transaction.
