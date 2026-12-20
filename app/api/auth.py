"""Signing in to the API with a key: ``Authorization: Bearer <key>``."""

from __future__ import annotations

from fastapi import Depends, Security
from fastapi.concurrency import run_in_threadpool
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app import tenancy
from app.api.errors import ApiError
from app.logging_config import set_request_user
from app.services import api_keys_service
from app.services.api_keys_service import ApiClient

_bearer = HTTPBearer(
    auto_error=False,
    description="An API key, created by an administrator on the API keys page, or the key a user gets by "
    "signing in from a phone app (POST /auth/sign-in).",
)


async def api_client(credentials: HTTPAuthorizationCredentials | None = Security(_bearer)) -> ApiClient:
    """The calling key. Makes its tenant the active one for the rest of the request.

    Async on purpose: FastAPI runs sync dependencies in a worker thread, and a
    tenant activated there would not reach the endpoint. The database lookup
    still runs in a worker thread.
    """
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise ApiError(401, "unauthorized", "Send an API key in the header 'Authorization: Bearer <key>'.")
    client = await run_in_threadpool(api_keys_service.authenticate, credentials.credentials.strip())
    if client is None:
        raise ApiError(401, "invalid_key", "The API key is not valid. It may have been revoked.")
    tenancy.activate(client.tenant)
    if client.user_id is not None:
        set_request_user(client.user_id, client.actor)
    else:
        set_request_user(f"api-key:{client.key_id}", client.actor)
    return client


async def writer(client: ApiClient = Depends(api_client)) -> ApiClient:
    """For endpoints that change data: the key must have read and write access."""
    if not client.can_write:
        raise ApiError(403, "read_only_key", "This API key is read-only.")
    return client
