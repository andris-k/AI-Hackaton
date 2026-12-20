"""/auth: users sign in from a phone app with their own account, and sign out.

Signing in gives the app a key that acts as the user: what they count carries
their name, and the key stops working when they sign out, an administrator
revokes it on the API keys page, or their account is deactivated.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

from fastapi import APIRouter, Depends, Request, Response

from app.api.auth import api_client
from app.api.errors import ApiError
from app.api.schemas import SignInIn, SignInResult
from app.logging_config import set_request_user
from app.services import api_keys_service
from app.services.api_keys_service import ApiClient

router = APIRouter(prefix="/auth", tags=["Sign-in"])

# Failed sign-ins per email: after MAX_FAILURES within WINDOW seconds, wait.
MAX_FAILURES = 10
WINDOW = 15 * 60
_failures: dict[str, deque[float]] = defaultdict(deque)
_lock = threading.Lock()


def _recent_failures(email: str, now: float) -> deque[float]:
    times = _failures[email]
    while times and times[0] <= now - WINDOW:
        times.popleft()
    return times


def reset_failures() -> None:
    """Forget failed sign-ins (for tests)."""
    with _lock:
        _failures.clear()


@router.post("/sign-in", response_model=SignInResult, status_code=201, summary="Sign in from a phone app")
def sign_in(body: SignInIn, request: Request) -> SignInResult:
    """Sign in with the user's own email and password, as on the login page. Returns a
    key with read and write access that acts as the user. No other key is needed.
    After 10 failed attempts for an email within 15 minutes, wait (`429`)."""
    email = body.email.strip().lower()
    now = time.monotonic()
    with _lock:
        failures = _recent_failures(email, now)
        if len(failures) >= MAX_FAILURES:
            retry_after = int(failures[0] + WINDOW - now) + 1
            raise ApiError(429, "too_many_attempts", "Too many failed sign-ins. Try again later.",
                           headers={"Retry-After": str(retry_after)})
    client, key, error = api_keys_service.sign_in_device(body.email, body.password, body.device_name)
    if client is None or key is None:
        with _lock:
            _recent_failures(email, now).append(now)
        raise ApiError(401, "sign_in_failed", error or "Invalid email or password.")
    with _lock:
        _failures.pop(email, None)
    set_request_user(client.user_id, client.actor)
    return SignInResult(key=key, user_email=client.user_email or "", organization=client.tenant.name,
                        access="write")


@router.post("/sign-out", status_code=204, summary="Sign out this device")
def sign_out(client: ApiClient = Depends(api_client)) -> Response:
    """Revoke the key of this device sign-in. Keys made by administrators can't sign out:
    they are revoked on the API keys page."""
    if client.user_id is None:
        raise ApiError(409, "not_a_sign_in", "This is an API key, not a device sign-in. Revoke it on the API keys page.")
    api_keys_service.revoke_key(client.key_id)
    return Response(status_code=204)
