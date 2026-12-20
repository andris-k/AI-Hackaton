"""The public API, version 1, served at /api/v1.

A separate FastAPI app, mounted by app.main, so it has its own documentation
(/api/v1/docs), which stays on in production, and JSON errors. The pages' own
routes are not part of it.
"""

from __future__ import annotations

import logging

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import config, tenancy
from app.api import account, assets, lookups, protection, sessions
from app.api.auth import api_client
from app.api.errors import ApiError, api_error_handler, error_response, http_error_handler, validation_error_handler
from app.api.schemas import Me
from app.logging_config import current_request_context, mask_path
from app.services.api_keys_service import ApiClient

PREFIX = "/api/v1"

_DESCRIPTION = f"""
Read and change the data of one organization in the {config.APP_NAME}.

**Authentication.** Every request needs an API key in the header
`Authorization: Bearer <key>`. Administrators create keys on the **API keys**
page. A key works only for its own organization, and is either read-only or
read and write. Changes made with a key appear in the audit log under its name.

**Phone apps** sign users in with their own account instead (`POST /auth/sign-in`):
the key they get acts as the user, so what they count carries their name.

**Retrying safely.** Send an `Idempotency-Key` header (any unique string, e.g. a
UUID, up to 255 characters) with a POST, PUT, PATCH or DELETE. If the request is
sent again with the same key within 24 hours, the first answer is returned
again (with `Idempotent-Replayed: true`) and nothing is done twice. Reusing a
key for a different request gives `422 idempotency_key_reused`; a retry while
the first request is still running gives `409 request_in_progress`.

**HTTPS.** In production the API answers only over HTTPS (`403 https_required`).

**Errors** are JSON: `{{"error": {{"code": "...", "message": "...", "details": [...]}}}}`.
`401` means the key is missing or not valid, `403` that a read-only key tried
to change data, `404` that the record doesn't exist, `409` that a name is
already taken or a record is still in use, `422` that the request is not valid,
and `429` that there were too many failed sign-ins.

**Ids** are the same as in the app's addresses, e.g. `/fixed-assets/id/<id>`.
"""

api = FastAPI(
    title=f"{config.APP_NAME} API",
    version="1",
    description=_DESCRIPTION,
    docs_url="/docs",
    redoc_url=None,
    openapi_url="/openapi.json",
)
api.add_exception_handler(ApiError, api_error_handler)
api.add_exception_handler(StarletteHTTPException, http_error_handler)
api.add_exception_handler(RequestValidationError, validation_error_handler)


@api.middleware("http")
async def json_server_errors(request: Request, call_next):
    """Unhandled errors: logged like the pages' errors, answered with JSON.

    Without this the API's own error handling would send plain text and pass
    the error on to the app around it, after the response had started.
    """
    try:
        return await call_next(request)
    except Exception:
        logging.getLogger("app.error").exception(
            "Unhandled error", extra={"method": request.method, "path": mask_path(request.url.path)}
        )
        reference = current_request_context().get("request_id", "")
        return error_response(500, "server_error", f"Something went wrong. Reference: {reference}")


# Added after json_server_errors, so it runs first: it sees the 500 that one makes.
api.middleware("http")(protection.protect)

api.include_router(account.router)
api.include_router(assets.router)
for router in lookups.routers:
    api.include_router(router)
api.include_router(sessions.router)


@api.get("/me", response_model=Me, tags=["API key"], summary="Check the API key")
def me(client: ApiClient = Depends(api_client)) -> Me:
    """Which key is calling, its access and its organization; for a device sign-in, also the user."""
    return Me(key_name=client.name, access=client.access, organization=tenancy.require().name,
              user_email=client.user_email)
