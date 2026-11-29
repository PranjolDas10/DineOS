"""Adapter for Firebase Cloud Messaging HTTP v1. The only module that talks to Google: tests swap
`_client` for an httpx.MockTransport (or replace `send`), so CI never calls FCM.

Contract, from firebase.google.com/docs/cloud-messaging (send/v1-api, auth-server,
reference/fcm/rest/v1/ErrorCode, manage-tokens) and developers.google.com/identity/protocols/
oauth2/service-account ("HTTP/REST", no client library):
- Send: POST https://fcm.googleapis.com/v1/projects/{project_id}/messages:send with
  {"message": {...}} and a Bearer token. `data` values must be strings.
- Token: sign a JWT with the service account's private key (RS256; iss = client_email,
  scope = firebase.messaging, aud = the token URL, exp at most 1 hour after iat) and POST it as
  grant_type=urn:ietf:params:oauth:grant-type:jwt-bearer. The answer has access_token, expires_in.
- 404 UNREGISTERED: the token is dead, delete it. 400 may be a bad token or a bad payload, so it
  is not proof the token is dead. 429 / 5xx: retry with backoff (the job queue does that).
"""

import base64
import binascii
import functools
import json
import logging
import time
from typing import Any, Literal

import httpx
import jwt

from app.config import settings

SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
TOKEN_URL = "https://oauth2.googleapis.com/token"
SEND_URL = "https://fcm.googleapis.com/v1/projects/{project}/messages:send"
TIMEOUT = httpx.Timeout(10.0)
Outcome = Literal["sent", "unregistered", "rejected"]

_token: tuple[str, float] | None = None  # (access token, monotonic expiry)
log = logging.getLogger(__name__)


def enabled() -> bool:
    """Push is off until a service-account key is configured."""
    return bool(settings.fcm_service_account_json)


@functools.cache
def _account() -> dict[str, Any]:
    """FCM_SERVICE_ACCOUNT_JSON holds the key file's JSON, raw or base64 (base64 fits in a
    one-line .env). Parsed once per process."""
    raw = (settings.fcm_service_account_json or "").strip()
    if not raw.startswith("{"):
        try:
            raw = base64.b64decode(raw, validate=True).decode()
        except (binascii.Error, UnicodeDecodeError) as exc:
            raise RuntimeError("FCM_SERVICE_ACCOUNT_JSON is neither JSON nor base64") from exc
    account: dict[str, Any] = json.loads(raw)
    return account


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=TIMEOUT)


async def _access_token(client: httpx.AsyncClient) -> str:
    """OAuth2 access token, cached until a minute before it expires. ponytail: per process;
    N workers make N token requests an hour, far inside Google's limits."""
    global _token
    if _token and time.monotonic() < _token[1]:
        return _token[0]
    account = _account()
    now = int(time.time())
    assertion = jwt.encode(
        {
            "iss": account["client_email"],
            "scope": SCOPE,
            "aud": TOKEN_URL,
            "iat": now,
            "exp": now + 3600,
        },
        account["private_key"],
        algorithm="RS256",
    )
    resp = await client.post(
        TOKEN_URL,
        data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion},
    )
    resp.raise_for_status()
    body = resp.json()
    _token = (body["access_token"], time.monotonic() + int(body["expires_in"]) - 60)
    return _token[0]


async def send(message: dict[str, Any]) -> Outcome:
    """Send one message (it names its target token). Transient failures raise so the job retries;
    a permanent rejection returns "rejected" so one bad message can't retry forever."""
    global _token
    async with _client() as client:
        token = await _access_token(client)
        resp = await client.post(
            SEND_URL.format(project=_account()["project_id"]),
            json={"message": message},
            headers={"Authorization": f"Bearer {token}"},
        )
    # A 404 is a dead token only when FCM says UNREGISTERED: a wrong project id is also a 404,
    # and treating that as dead would delete every device on the first alert.
    if resp.status_code == 404 and "UNREGISTERED" in resp.text:
        return "unregistered"
    if resp.status_code == 401:  # token revoked early: drop it, the retry gets a new one
        _token = None
    if resp.status_code in (400, 403, 404):  # bad payload, wrong project, SENDER_ID_MISMATCH
        log.error("fcm rejected a message: %s %s", resp.status_code, resp.text[:500])
        return "rejected"
    resp.raise_for_status()
    return "sent"
