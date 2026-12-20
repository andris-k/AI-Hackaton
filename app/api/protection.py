"""Middleware of the API: HTTPS in production, and Idempotency-Key for safe retries.

A phone that loses its connection can't tell whether a request arrived, so it
sends it again. With the same ``Idempotency-Key`` header the retry gets the
first answer back instead of counting an asset twice.
"""

from __future__ import annotations

import hashlib

from fastapi import Request
from fastapi.concurrency import run_in_threadpool
from starlette.responses import Response

from app import config, tenancy
from app.api.errors import error_response
from app.repositories import api_keys_repository as repo
from app.services import api_keys_service

HEADER = "idempotency-key"
MAX_KEY_LENGTH = 255
_WRITES = {"POST", "PUT", "PATCH", "DELETE"}
_LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}


def https_required(request: Request) -> bool:
    """In production, refuse plain HTTP: the key would travel in clear text.
    Behind a proxy the scheme comes from X-Forwarded-Proto (uvicorn --proxy-headers).
    Requests from the machine itself, such as health checks, may use HTTP."""
    if not config.is_production() or config.api_allow_http():
        return False
    host = request.client.host if request.client else ""
    return request.url.scheme != "https" and host not in _LOCAL_HOSTS


def _fingerprint(request: Request, body: bytes) -> str:
    digest = hashlib.sha256()
    for part in (request.method, request.url.path, request.url.query):
        digest.update(part.encode() + b"\0")
    digest.update(body)
    return digest.hexdigest()


def _bearer_key(request: Request) -> str | None:
    scheme, _, value = request.headers.get("authorization", "").partition(" ")
    return value.strip() if scheme.lower() == "bearer" and value.strip() else None


def _claim(client: api_keys_service.ApiClient, idempotency_key: str, fingerprint: str):
    with tenancy.use(client.tenant):
        return repo.claim_idempotency_key(client.key_id, idempotency_key, fingerprint)


def _finish(client: api_keys_service.ApiClient, idempotency_key: str, status: int, content_type: str,
            body: bytes) -> None:
    with tenancy.use(client.tenant):
        if status >= 500:
            repo.release_idempotency_key(client.key_id, idempotency_key)
        else:
            repo.save_idempotent_answer(client.key_id, idempotency_key, status, content_type, body)


async def protect(request: Request, call_next):
    if https_required(request):
        return error_response(403, "https_required", "Use HTTPS: the API key must not travel in clear text.")

    idempotency_key = request.headers.get(HEADER, "").strip()
    if request.method not in _WRITES or not idempotency_key:
        return await call_next(request)
    if len(idempotency_key) > MAX_KEY_LENGTH:
        return error_response(422, "invalid_request", f"Idempotency-Key may have at most {MAX_KEY_LENGTH} characters.")
    full_key = _bearer_key(request)
    client = await run_in_threadpool(api_keys_service.authenticate, full_key) if full_key else None
    if client is None:
        # Not signed in: the endpoint answers 401 (or signs in, which is safe to repeat).
        return await call_next(request)

    body = await request.body()
    state, stored = await run_in_threadpool(_claim, client, idempotency_key, _fingerprint(request, body))
    if state == "mismatch":
        return error_response(422, "idempotency_key_reused",
                              "This Idempotency-Key was already used for a different request.")
    if state == "running":
        return error_response(409, "request_in_progress",
                              "A request with this Idempotency-Key is still running. Retry in a moment.")
    if state == "replay":
        headers = {"Idempotent-Replayed": "true"}
        return Response(content=stored["body"] or b"", status_code=stored["status"],
                        media_type=stored["content_type"] or None, headers=headers)

    try:
        response = await call_next(request)
    except Exception:
        await run_in_threadpool(_finish, client, idempotency_key, 500, "", b"")
        raise
    content = b"".join([chunk async for chunk in response.body_iterator])
    content_type = response.headers.get("content-type", "")
    await run_in_threadpool(_finish, client, idempotency_key, response.status_code, content_type, content)
    headers = {k: v for k, v in response.headers.items() if k.lower() != "content-length"}
    return Response(content=content, status_code=response.status_code, headers=headers)
