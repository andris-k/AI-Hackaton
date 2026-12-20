# Database

The app stores each tenant's data in its own SQLite file, described below, plus a small central file with the list of tenants. Uploaded asset images are stored on disk in a separate folder. The database only holds their paths.

| | |
|---|---|
| Main tenant | `app.db` in the project folder, or the path in `DATABASE_PATH` |
| Other tenants | `tenants/<tenant id>.db` in the same folder |
| List of tenants | `tenants.db` in the same folder |
| Images | `app/uploads/fixed-assets/`, or `UPLOADS_DIR/fixed-assets/`; other tenants `UPLOADS_DIR/tenants/<tenant id>/fixed-assets/` |
| Schema code | `app/db.py`, plus `app/repositories/audit_repository.py` for `audit_events` and `app/repositories/api_keys_repository.py` for `api_keys` |
| Access | Raw `sqlite3` with parameterized SQL. No ORM |

To back up the app, copy all the database files and the uploads folder.

## Tenants

Every tenant's database has the same tables, its own users included. No table has a tenant column: which tenant a row belongs to follows from the file it is in.

* `app/tenancy.py` holds the active tenant of the current request. `get_connection()` in `app/db.py` opens that tenant's file, and raises `NoActiveTenantError` when no tenant is active.
* `auth_service.current_user` makes a tenant active, after finding the login token in that tenant's database. Every request starts without one.
* The login cookie and password reset links are `<tenant id>.<token>`. The first part only says which database to look in. Cookies from before tenants have no tenant part and mean the main tenant.
* Code outside a request, such as scripts and startup, chooses a tenant with `with tenancy.use(tenant):` or `tenant_service.each_tenant()`.
* If a tenant's file is missing, the app logs an error and refuses to open it, instead of starting an empty one.

The central file, `tenants.db` (`app/repositories/tenants_repository.py`), has two tables:

| `tenants` | Type | Notes |
|---|---|---|
| `id` | TEXT PK | `default` for the main tenant, otherwise a random hex string |
| `name` | TEXT | Max 100 characters. The Tenants page refuses a name that is taken, but a tenant can give itself any name |
| `status` | TEXT | `active` or `suspended` |
| `join_code` | TEXT | Unique, random. The secret part of the join link |
| `created_at` | TEXT | |
| `activated_at` | TEXT | When the first administrator chose a password. Until then a new invitation can be created |

| `tenant_logins` | Type | Notes |
|---|---|---|
| `email` | TEXT PK | Lower case. The primary key keeps an email in one tenant |
| `tenant_id` | TEXT | → `tenants.id`, `ON DELETE CASCADE` |

`tenant_logins` tells the login form which database to check; the accounts themselves are in the tenants' databases. It is brought in line with them at every start.

## Tables

```mermaid
erDiagram
    users ||--o{ sessions : "logs in with"
    users ||--o{ password_reset_tokens : "requests"
    users |o--o{ inventory_sessions : "created / started / completed / cancelled / last edited by"
    fixed_asset_categories ||--o{ fixed_assets : "classifies"
    locations |o--o{ fixed_assets : "holds"
    responsible_persons |o--o{ fixed_assets : "responsible for"
    responsible_persons |o--o{ inventory_sessions : "responsible for"
    locations |o--o{ inventory_sessions : "active in"
    inventory_sessions ||--o{ inventory_session_locations : "location history"
    inventory_sessions ||--o{ inventory_session_unknown_codes : "unknown codes"
    inventory_session_fixed_assets ||--o{ inventory_session_counts : "counted per location"
    locations |o--o{ inventory_session_counts : "counted at"
    inventory_sessions ||--o{ inventory_session_fixed_assets : "includes"
    fixed_assets ||--o{ inventory_session_fixed_assets : "counted in"

    users {
        INTEGER id PK
        TEXT email UK
        TEXT password_hash
        TEXT created_at
    }
    sessions {
        INTEGER id PK
        INTEGER user_id FK
        TEXT token UK
        TEXT created_at
        TEXT expires_at
    }
    password_reset_tokens {
        INTEGER id PK
        INTEGER user_id FK
        TEXT token UK
        TEXT created_at
        TEXT expires_at
        TEXT used_at
    }
    fixed_asset_categories {
        TEXT id PK "UUID"
        TEXT name
        TEXT deleted_at
    }
    fixed_assets {
        TEXT id PK "UUID"
        TEXT category_id FK
        TEXT name
        TEXT category "copy of category name"
        INTEGER quantity
        REAL initial_value
        TEXT responsible_person "copy of person's name"
        TEXT responsible_person_id FK
        TEXT registration_date
        TEXT image_path
        TEXT deleted_at
        TEXT location_id FK
        TEXT external_id
        TEXT updated_at
    }
    responsible_persons {
        TEXT id PK "UUID"
        TEXT name
        TEXT deleted_at
    }
    locations {
        TEXT id PK "UUID"
        TEXT name
        TEXT deleted_at
    }
    inventory_sessions {
        TEXT id PK "UUID"
        TEXT date_from
        TEXT date_to
        TEXT status
        TEXT responsible_person "copy of person's name"
        TEXT responsible_person_id FK
        TEXT notes
        TEXT location_id FK
    }
    inventory_session_fixed_assets {
        TEXT inventory_session_id PK, FK
        TEXT fixed_asset_id PK, FK
        INTEGER quantity "counted, total"
        INTEGER expected_quantity
    }
    inventory_session_counts {
        INTEGER id PK
        TEXT inventory_session_id FK
        TEXT fixed_asset_id FK
        TEXT location_id FK
        INTEGER quantity
        TEXT updated_at
    }
    inventory_session_locations {
        INTEGER id PK
        TEXT inventory_session_id FK
        TEXT location_id FK
        TEXT activated_at
        INTEGER activated_by_user_id FK
    }
    inventory_session_unknown_codes {
        INTEGER id PK
        TEXT inventory_session_id FK
        TEXT code
        TEXT location_id FK
        INTEGER times
        TEXT note
        TEXT noted_by
        TEXT created_at
        TEXT updated_at
    }
    audit_events {
        INTEGER id PK
        TEXT created_at
        TEXT event
        TEXT actor
        TEXT entity_type
        TEXT entity_id
        TEXT request_id
        TEXT details "JSON"
    }
    api_keys {
        TEXT id PK
        TEXT name
        TEXT access
        TEXT key_hash UK
        TEXT prefix
        TEXT created_at
        TEXT created_by
        TEXT last_used_at
        TEXT revoked_at
        INTEGER user_id FK
    }
    api_idempotency {
        TEXT key_id PK
        TEXT idempotency_key PK
        TEXT fingerprint
        INTEGER status
        TEXT content_type
        BLOB body
        TEXT created_at
    }
```

`audit_events` has no foreign keys. It refers to records by `entity_type` and `entity_id`, so it keeps working after a record is deleted. `api_keys` has one: `user_id` → `users.id` (`ON DELETE CASCADE`) for device sign-ins; `created_by` is an email, kept as text. `api_idempotency.key_id` is the `api_keys.id` that sent the request, without a foreign key.

### `users`

Accounts that can log in.

| Column | Type | Notes |
|---|---|---|
| `id` | INTEGER PK | Auto-increment |
| `email` | TEXT | Required, unique |
| `password_hash` | TEXT | `pbkdf2_sha256$<iterations>$<salt hex>$<hash hex>`, 210,000 iterations |
| `created_at` | TEXT | Defaults to `CURRENT_TIMESTAMP` |
| `status` | TEXT | `pending` (registered, waiting for approval) or `active`. Default `active` |
| `is_admin` | INTEGER | 1 for administrators, otherwise 0 |
| `approved_at` | TEXT | When an administrator approved the account |
| `approved_by_user_id` | INTEGER | → `users.id`, `ON DELETE SET NULL` |
| `deactivated_at` | TEXT | When an administrator deactivated the account, otherwise `NULL`. Deactivated accounts can't log in, like pending ones |

New registrations are `pending`, except for emails in `ADMIN_EMAIL` / `ADMIN_EMAILS`. Pending accounts can't log in: `get_session` only accepts sessions of active users, so no route can log one in by accident. Rejecting a request deletes the row. `is_admin` only counts for active accounts. `ensure_configured_admins()` runs at startup and makes the configured emails active administrators. Accounts that existed before approval was added stay active.

### `sessions`

Login sessions. The `token` is the value of the `session_token` cookie.

| Column | Type | Notes |
|---|---|---|
| `id` | INTEGER PK | Auto-increment |
| `user_id` | INTEGER | → `users.id`, `ON DELETE CASCADE` |
| `token` | TEXT | Unique, random (`secrets.token_urlsafe(32)`), indexed |
| `created_at` | TEXT | Defaults to `CURRENT_TIMESTAMP` |
| `expires_at` | TEXT | 24 hours after creation, ISO 8601 UTC |

Expired sessions are ignored when looked up. They are not deleted. Logout deletes the session row, and a password reset deletes all of that user's sessions.

### `password_reset_tokens`

One-time password reset links.

| Column | Type | Notes |
|---|---|---|
| `id` | INTEGER PK | Auto-increment |
| `user_id` | INTEGER | → `users.id`, `ON DELETE CASCADE` |
| `token` | TEXT | Unique, random, indexed |
| `created_at` | TEXT | Defaults to `CURRENT_TIMESTAMP` |
| `expires_at` | TEXT | 1 hour after creation |
| `used_at` | TEXT | Set when the token is used. A used token is no longer valid |

### `fixed_asset_categories`

| Column | Type | Notes |
|---|---|---|
| `id` | TEXT PK | UUID |
| `name` | TEXT | Required, max 100 characters |
| `deleted_at` | TEXT | Set on logical delete, otherwise `NULL` |
| `updated_at` | TEXT | When the row last changed. See [Change times](#change-times) |

Category names are unique among categories that are not deleted, ignoring case. A partial unique index enforces this: `ux_fixed_asset_categories_active_name` on `lower(name) WHERE deleted_at IS NULL`. A deleted category's name can therefore be used again.

### `fixed_assets`

| Column | Type | Notes |
|---|---|---|
| `id` | TEXT PK | UUID |
| `category_id` | TEXT | → `fixed_asset_categories.id` |
| `name` | TEXT | Required, max 100 characters, indexed |
| `category` | TEXT | Copy of the category name, max 100 characters. See below |
| `quantity` | INTEGER | Default 1, must be ≥ 0 |
| `initial_value` | REAL | Required |
| `responsible_person` | TEXT | Copy of the responsible person's name, max 100 characters. See below |
| `responsible_person_id` | TEXT | → `responsible_persons.id`. Required by the app; `NULL` only on older assets that had no name, or on deleted ones. Indexed |
| `registration_date` | TEXT | `YYYY-MM-DD` |
| `image_path` | TEXT | Relative to the uploads folder, e.g. `fixed-assets/<uuid>.jpg`. Optional |
| `deleted_at` | TEXT | Set on logical delete, otherwise `NULL`. Indexed |
| `location_id` | TEXT | → `locations.id`. Optional. Indexed |
| `external_id` | TEXT | Another system's id for the asset, set through the API, max 100 characters. Optional. Unique among assets that are not deleted (`ux_fixed_assets_active_external_id`). The pages show it but don't change it: `update_fixed_asset` keeps it unless `external_id` is passed |
| `updated_at` | TEXT | When the row last changed. See [Change times](#change-times). Indexed |

`import_fixed_assets` adds many assets in one transaction, all or none. It matches categories, locations and responsible persons by name, ignoring case, and creates the missing ones. The CSV file is read and every row is checked first (`app/services/asset_import_service.py`). Between the preview and the confirmation, the upload waits in the system temp folder (`asset-registry-imports`), not in the public uploads folder, and is deleted after an hour.

The `category` column comes from an older version of the schema, where categories were free text. It is still filled on insert and update, and it is updated when a category is renamed. Queries read `COALESCE(fixed_asset_categories.name, fixed_assets.category)`, so the linked category's name wins.

`responsible_person` works the same way: it was free text in older versions, and is now a copy of the linked person's name, written on insert and update and whenever the person is renamed. Queries read the copy.

### `locations`

Where assets are kept, such as a room, building or site. Managed on the Locations page (`/locations`).

| Column | Type | Notes |
|---|---|---|
| `id` | TEXT PK | UUID |
| `name` | TEXT | Required, max 100 characters |
| `deleted_at` | TEXT | Set on logical delete, otherwise `NULL` |
| `updated_at` | TEXT | When the row last changed. See [Change times](#change-times) |

Like categories, names are unique among locations that are not deleted, ignoring case (`ux_locations_active_name` on `lower(name) WHERE deleted_at IS NULL`). Unlike categories, a location is optional on an asset.

The fixed assets list can be filtered by location names. The filter value `(none)` (`NO_LOCATION_FILTER` in `app/db.py`) matches assets without a location.

### `responsible_persons`

The people responsible for fixed assets and inventory sessions. Managed on the Responsible persons page (`/responsible-persons`).

| Column | Type | Notes |
|---|---|---|
| `id` | TEXT PK | UUID |
| `name` | TEXT | Required, max 100 characters |
| `deleted_at` | TEXT | Set on logical delete, otherwise `NULL` |
| `updated_at` | TEXT | When the row last changed. See [Change times](#change-times) |

Names are unique among people who are not deleted, ignoring case and extra spaces. The app compares them in Python (`_person_key` in `app/db.py`), because SQLite's `lower()` only handles ASCII and would treat "Jānis" and "JĀNIS" as two people. `ux_responsible_persons_active_name` on `lower(name) WHERE deleted_at IS NULL` is a second guard.

Renaming a person updates the copies of the name on their assets and sessions, closed sessions included. A closed session keeps a person who is deleted later, also when it is reopened. `update_inventory_session` keeps the responsible person unless `responsible_person_id` is passed.

### `inventory_sessions`

A stocktake over a date range, with the assets to be counted.

| Column | Type | Notes |
|---|---|---|
| `id` | TEXT PK | UUID |
| `date_from`, `date_to` | TEXT | `YYYY-MM-DD`. `date_from` is indexed |
| `status` | TEXT | `New`, `Active`, `Completed` or `Cancelled` (CHECK constraint). Indexed |
| `responsible_person` | TEXT | Copy of the responsible person's name, kept like on `fixed_assets` |
| `responsible_person_id` | TEXT | → `responsible_persons.id`. Required by the app. Indexed |
| `notes` | TEXT | Optional |
| `completion_reason`, `cancellation_reason` | TEXT | Optional |
| `started_at`, `completed_at`, `cancelled_at` | TEXT | Set on the first move into that status |
| `created_at`, `updated_at`, `last_edited_at` | TEXT | ISO 8601 UTC |
| `created_by_user_id`, `started_by_user_id`, `completed_by_user_id`, `cancelled_by_user_id`, `last_edited_by_user_id` | INTEGER | → `users.id`, nullable |
| `location_id` | TEXT | → `locations.id`. The **active location**: where counts are recorded now. `NULL`: counting with no location |

The active location can change any number of times while a session is New or Active (`set_active_location`, from the edit page and the counting page). Every change, and the starting location chosen when the session is created, is added to `inventory_session_locations`. Changing it sets `updated_at`, so an edit page opened before refuses to save its counts at the new location. Any asset in the register can be added to a session, wherever it is registered; "Add all assets registered at …" on the edit page is a shortcut for the active location. `update_inventory_session` keeps the active location unless `location_id` is passed, and then records the change in the history too.

How status changes affect the timestamps (`update_inventory_session` in `app/db.py`):

* Moving into `Active`, `Completed` or `Cancelled` sets that status's `*_at` and `*_by_user_id`, unless they are already set.
* Moving out of `Completed` or `Cancelled` (reopening) clears that status's `*_at` and `*_by_user_id`.
* `started_at` is never cleared.

Which transitions are allowed, and who may reopen a session, is decided in `app/services/inventory_sessions_service.py`.

Deleting an inventory session removes the row, and its asset links are removed with it.

### `inventory_session_fixed_assets`

Links assets to inventory sessions, with how many of each were expected and counted.

| Column | Type | Notes |
|---|---|---|
| `inventory_session_id` | TEXT | → `inventory_sessions.id`, `ON DELETE CASCADE` |
| `fixed_asset_id` | TEXT | → `fixed_assets.id`, `ON DELETE CASCADE` |
| `quantity` | INTEGER | Total counted over all locations: the sum of the asset's rows in `inventory_session_counts`, kept up to date by every write in the same transaction. Must be ≥ 0. 0 means the asset was not found |
| `expected_quantity` | INTEGER | The asset's quantity when the session started, must be ≥ 0. `NULL` while the session is New |

The primary key is (`inventory_session_id`, `fixed_asset_id`), and both columns are indexed. Saving the edit page updates the links in place: assets left out are removed (with their counts), new ones are added, and each submitted quantity is the count at the active location. Duplicate assets are merged by adding their quantities, and links with a negative quantity are dropped. A deleted asset cannot be newly linked, but an asset already linked to the session stays linked. Start, Complete and Cancel don't touch the links or counts.

Expected quantities are saved so that a session's results don't change when an asset is edited later:

* While a session is New, `expected_quantity` is `NULL`, and pages show the asset's current quantity.
* When a session is saved in any other status, each link keeps the expected quantity it already has. A link without one gets the asset's current quantity. This happens when the session starts, and when an asset is added to an Active session.
* Reopening a session keeps its expected quantities. An asset that is removed and added again gets the current quantity.
* Queries read `COALESCE(expected_quantity, fixed_assets.quantity) AS expected_quantity`.

Counting by scanning labels (`adjust_inventory_count`) changes one count at a time, only in Active sessions:

* It changes the asset's count at the active location and then the total. The first write is an UPDATE, which takes SQLite's write lock before a missing row is inserted, so two phones counting the same asset don't lose a count. Counts never go below 0, and a minus where nothing is counted at the active location changes nothing.
* Scanning an asset that is not in the session adds it, with its current quantity as expected, wherever it is registered. When the active location differs from the asset's location in the register, the result says so.
* It sets the session's `updated_at`. The edit page sends the `updated_at` it was loaded with, and a save is refused if the session changed since, because it would overwrite the counts.

### `inventory_session_counts`

What was counted of an asset at one location in a session.

| Column | Type | Notes |
|---|---|---|
| `id` | INTEGER PK | Auto-increment |
| `inventory_session_id`, `fixed_asset_id` | TEXT | → the link in `inventory_session_fixed_assets`, `ON DELETE CASCADE` (removing an asset from a session removes its counts) |
| `location_id` | TEXT | → `locations.id`. `NULL`: counted with no active location |
| `quantity` | INTEGER | Must be ≥ 0 |
| `updated_at` | TEXT | Last change |

One row per asset and location: `ux_inventory_session_counts_location` covers rows with a location and `ux_inventory_session_counts_no_location` the ones without, because SQLite treats NULLs as distinct in a unique index. A missing row means nothing was counted there. A row with 0 means the asset was counted and not found there: "Not found here" in the counting workspace stores it on purpose (`keep_zero`), and setting an existing count to 0 keeps its row. So an asset with no rows at all is "not counted yet", and one whose rows add up to 0 is "not found". Typing 0 where there was no count stores nothing. The session page and the PDF report list the counts as "Counted at", for example `Room A: 3 · Room B: 2`, next to the asset's location in the register.

### `inventory_session_locations`

The history of a session's active location, oldest first.

| Column | Type | Notes |
|---|---|---|
| `id` | INTEGER PK | Auto-increment |
| `inventory_session_id` | TEXT | → `inventory_sessions.id`, `ON DELETE CASCADE` |
| `location_id` | TEXT | → `locations.id`. `NULL`: counting with no location from then on |
| `activated_at` | TEXT | When it became active |
| `activated_by_user_id` | INTEGER | → `users.id`, `ON DELETE SET NULL` |

### `inventory_session_unknown_codes`

Codes scanned during a session that match no asset (an asset missing from the register, or a misprinted label), noted through the API (`POST /inventory-sessions/{id}/unknown-codes`) for an administrator to follow up. They don't change the counts or the register. One row per code and location: noting the same code again at the same location adds 1 to `times`. Shown on the results page and in the API's results.

| Column | Type | Notes |
|---|---|---|
| `id` | INTEGER PK | Auto-increment |
| `inventory_session_id` | TEXT | → `inventory_sessions.id`, `ON DELETE CASCADE` |
| `code` | TEXT | As scanned or typed, up to 200 characters |
| `location_id` | TEXT | → `locations.id`: the active location when noted. `NULL`: no location |
| `times` | INTEGER | How often it was noted there, ≥ 1 |
| `note` | TEXT | What the counter saw, e.g. "Grey desk, no label"; the latest one given |
| `noted_by` | TEXT | Who noted it last: a user's email or `API key "<name>"` |
| `created_at`, `updated_at` | TEXT | First and last time noted |

### `audit_events`

Who did what. Written through `audit()` in `app/logging_config.py`. See [Logging](../README.md#logging).

| Column | Type | Notes |
|---|---|---|
| `id` | INTEGER PK | Auto-increment. Newest events are listed first by `id` |
| `created_at` | TEXT | ISO 8601 UTC, seconds precision. Indexed |
| `event` | TEXT | E.g. `asset.deleted`, `auth.login_failed`. Indexed |
| `actor` | TEXT | Email of the user, or `API key "<name>"` for changes made through the API. Indexed |
| `entity_type` | TEXT | `asset`, `category`, `location`, `responsible_person`, `inventory_session`, `api_key` or `user`, taken from the event prefix |
| `entity_id` | TEXT | ID of the affected record. Indexed together with `entity_type` |
| `request_id` | TEXT | Matches the `X-Request-ID` header and the request's log lines |
| `details` | TEXT | JSON object with the event's fields. Defaults to `{}` |

When `AUDIT_RETENTION_DAYS` is set, events older than that are deleted at startup.

### `api_keys`

Keys for the public API (`app/repositories/api_keys_repository.py`). See [Public API](../README.md#public-api).

| Column | Type | Notes |
|---|---|---|
| `id` | TEXT PK | UUID |
| `name` | TEXT | Shown on the page and as the actor in the audit log. At most 100 characters |
| `access` | TEXT | `read` or `write` |
| `key_hash` | TEXT UNIQUE | SHA-256 of the secret part of the key. The key itself is shown once and never stored |
| `prefix` | TEXT | The start of the key, `fais_<tenant id>.` and 4 characters, to tell keys apart |
| `created_at`, `created_by` | TEXT | When, and the administrator's email |
| `last_used_at` | TEXT | Updated at most once a minute |
| `revoked_at` | TEXT | Set when revoked; a revoked key never works again. The row is kept |
| `user_id` | INTEGER | → `users.id`. Set for a device sign-in (a user signed in from a phone app, `POST /auth/sign-in`): the key acts as that user, has `write` access, and stops working while the user is deactivated or waiting for approval. `NULL` for keys administrators create. Added to existing databases at startup |

### `api_idempotency`

Answers to API requests sent with an `Idempotency-Key` header, so a retried request gets the first answer instead of being done twice. One row per API key and idempotency key; rows older than 24 hours are deleted when a new one is added.

| Column | Type | Notes |
|---|---|---|
| `key_id`, `idempotency_key` | TEXT PK | The calling key's `api_keys.id`, and the header's value (up to 255 characters) |
| `fingerprint` | TEXT | SHA-256 of the method, path, query and body. The same idempotency key with another request is refused |
| `status`, `content_type`, `body` | | The stored answer. `status` NULL: the first request is still running. Answers with a server error (5xx) are not kept, so they can be retried |
| `created_at` | TEXT | When the first request came in |

## Logical deletion

Fixed assets, categories, locations and responsible persons are never removed from the table. Deleting one sets `deleted_at` to the current UTC time. This keeps inventory sessions and their reports complete after one of them is deleted.

* Lists, counts, reports, filters and pickers only show rows where `deleted_at IS NULL`.
* `get_fixed_asset_by_id` also returns deleted assets, so inventory session pages can still show them. `get_fixed_asset_category_by_id` does not.
* A category, location or responsible person cannot be deleted while assets that are not deleted still use it. A responsible person also cannot be deleted while they have a New or Active inventory session.
* A deleted asset cannot be edited, and a deleted category, location or responsible person cannot be assigned to an asset or a new session. A session keeps a location that is deleted later.

Users and inventory sessions are deleted for real.

## Change times

`fixed_assets`, `fixed_asset_categories`, `locations` and `responsible_persons` have an `updated_at` column, so other systems can fetch only what changed (the API's `changed_since`). The format is `2026-12-20T18:04:05.123Z`: UTC with milliseconds, which sorts correctly as text. `change_time_text()` in `app/db.py` turns a Python time into it.

Triggers set it, not the Python code, so every write counts, including the CSV import, scripts, and renames that update other rows:

* `trg_<table>_inserted` and `trg_<table>_updated` set `updated_at` to the current time after an insert or update that doesn't set it itself. Their own update does set it, so they don't fire again. An update that changes nothing still counts as a change.
* `trg_locations_renamed_touch_assets` changes the time of a location's assets when it is renamed, because the location's name is part of an asset in the API. Renaming a category or person already updates the copies of the name on the assets, which changes their time.
* A logical delete is an update, so it changes the time too; `include_deleted` shows those rows.

## Conventions

* **IDs.** Domain records (categories, locations, responsible persons, assets, inventory sessions) use UUID strings. Auth tables and `audit_events` use integer auto-increment IDs.
* **Dates and times.** Stored as text. Dates are `YYYY-MM-DD`. Timestamps written by the app are ISO 8601 in UTC, e.g. `2026-11-20T09:15:00.123456+00:00`. Columns that default to `CURRENT_TIMESTAMP` use SQLite's format instead (`2026-11-20 09:15:00`, also UTC).
* **Foreign keys.** Turned on for every connection (`PRAGMA foreign_keys = ON`).
* **Transactions.** Every `app/db.py` function opens its own connection with `db_session()`, which commits on success, rolls back on error and closes the connection.
* **Rows.** Queries return `sqlite3.Row`, so columns can be read by name.

## Schema setup and migrations

There is no migration tool. On startup, `auth_service.initialize_defaults()` creates or upgrades `tenants.db` and then runs these steps for every tenant (3 and 4 only for the main one):

1. `initialize_database()` (`app/db.py`). Creates missing tables and indexes with `CREATE ... IF NOT EXISTS`, then brings older databases up to date:
   * adds missing columns with `ALTER TABLE ... ADD COLUMN` after checking `PRAGMA table_info`: the approval and admin columns of `users`; `fixed_assets.category_id`, `quantity`, `image_path`, `deleted_at`, `location_id`, `responsible_person_id`; the audit, reason, `location_id` and `responsible_person_id` columns of `inventory_sessions`;
   * creates `inventory_session_counts` and `inventory_session_locations` (`_create_session_location_tables`), after the links table's own migration below. On first creation each counted link gets one count at its session's location, and each session with a location gets it as the first history entry (dated when the session started);
   * rebuilds `inventory_session_fixed_assets` to add `expected_quantity` and allow a quantity of 0 (`_migrate_inventory_session_fixed_assets_for_counts`). Links in sessions that were already started get the asset's quantity at the time of the migration as their expected quantity, because the quantity when they started was never stored;
   * fills empty `created_at`, `updated_at` and `last_edited_at` on inventory sessions;
   * rebuilds `fixed_asset_categories` without its old `UNIQUE(name)` constraint, which SQLite cannot drop in place (`_migrate_fixed_asset_categories_for_soft_delete`);
   * links assets and inventory sessions that only have a responsible person's name to a person, creating the people from those names (`_link_responsible_persons`). Spellings that differ only in case or spacing become one person, with the most used spelling. People who are only on deleted assets are not created;
   * for assets that have no `category_id`, creates a category for each free-text `fixed_assets.category` value and links them. Other assets are left alone, so a deleted category is not created again from the name on a deleted asset;
   * adds `fixed_assets.external_id` and its unique index;
   * last, adds `updated_at` to the four tables in [Change times](#change-times), with their triggers and indexes (`_add_change_tracking`). Rows that have no time yet get the time of the migration. This runs after the migrations above because rebuilding a table drops its triggers.
2. `initialize_audit_storage()`. Creates `audit_events` and its indexes; `initialize_api_key_storage()` creates `api_keys` and `api_idempotency`.
3. `ensure_default_user()`. Creates the demo or bootstrap admin account. See [Running in production](../README.md#running-in-production).
4. `ensure_configured_admins()`. Makes the accounts in `ADMIN_EMAIL` / `ADMIN_EMAILS` active administrators.

All steps can run any number of times. To change the schema, update the `CREATE TABLE` statement for new databases and add a matching step for existing ones, as above. `tests/unit/test_soft_delete.py` and `tests/unit/test_locations.py` show how to test a migration against a database in the old format.

## Working with the database

* **Test data.** `python -m scripts.seed_fixed_assets [count] [--seed N]` adds generated fixed assets (1000 by default).
* **Tests.** Set `DATABASE_PATH` to a temporary file (see `tests/unit/test_soft_delete.py`). `tests/conftest.py` makes the main tenant active. `tests/unit/test_tenants.py` requests every page and action of the app as another tenant; new routes are included by themselves.
* **Inspecting.** `sqlite3 app.db` and then `.schema` shows the current schema.
* **Starting over.** Stop the app and delete `app.db`, `tenants.db` and the `tenants` folder. It is created again on the next start.
